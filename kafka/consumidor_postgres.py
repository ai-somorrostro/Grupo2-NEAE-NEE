"""
consumidor_postgres.py · Consumidor de Kafka → PostgreSQL del pipeline NEAE
---------------------------------------------------------------------------
Lee los eventos del topic neae.eventos (los publica kafka/productor_eventos.py), procesa cada
documento y lo guarda en PostgreSQL (tablas de postgres/init/01_esquema.sql).

Por cada evento:
  1. lee y valida el mensaje                 {"evento": "nuevo", "doc_id": "...", ...}
  2. nuevo / modificado: busca el documento en data/clean/chunks_limpios.json y lo PROCESA
     con Polars (texto completo en orden, nº de chunks, palabras, páginas, etiquetas, y sus
     etapas y licencia de config/catalogo_documentos.csv): ver kafka/documentos.py
     borrado: no hay nada que procesar
  3. lo guarda en PostgreSQL en UNA transacción (o se guarda todo o nada):
     documento (upsert por doc_id) + fuente + licencia + dificultades + etapas + ejecucion
     si cambia el contenido, cierra la versión vigente y abre otra en documento_version
     borrado = borrado lógico: estado = 'borrado' (la fila se conserva) y su versión se cierra
  4. SOLO DESPUÉS confirma el mensaje a Kafka (commit del offset)

Gestión de errores:
  - el problema es del mensaje (JSON inválido, documento que no está en data/clean, versión
    distinta de la anunciada, dato que PostgreSQL rechaza) -> se manda a neae.errores con el
    motivo, se confirma y se sigue con el siguiente (no bloquea la cola). Cuando se corrija la
    causa, kafka/reprocesar_errores.py los vuelve a intentar
  - el problema es de la instalación (falta data/clean o las tablas no existen) -> el programa
    termina SIN confirmar: mandar todos los eventos a errores no arreglaría nada
  - PostgreSQL caído -> NO se confirma: se reintenta el mismo mensaje cada vez más espaciado
    hasta que vuelva (los mensajes esperan en Kafka, no se pierde nada)
  - el mismo mensaje procesado dos veces (p. ej. tras una caída) -> upsert: no se duplica nada

Uso:
  python kafka/consumidor_postgres.py                 se queda escuchando (Ctrl+C para salir)
  python kafka/consumidor_postgres.py --hasta-vaciar  procesa lo pendiente y termina
Configuración: archivo .env de la raíz del repo (ver .env.example).
"""
from datetime import datetime, timezone
from pathlib import Path
import argparse
import json
import os
import signal
import sys
import time

import psycopg
from confluent_kafka import Consumer, KafkaError, Producer
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))

from documentos import CATALOGO, LIMPIOS, cargar_documentos  # noqa: E402

RAIZ = Path(__file__).resolve().parent.parent
load_dotenv(RAIZ / ".env")

BOOTSTRAP = os.environ.get("KAFKA_BOOTSTRAP", "localhost:9092")
TOPIC = "neae.eventos"
TOPIC_ERRORES = "neae.errores"
GRUPO = "neae-postgres"
EVENTOS = {"nuevo", "modificado", "borrado"}


def conninfo():
    return (f"host={os.environ.get('POSTGRES_HOST', 'localhost')} "
            f"port={os.environ.get('POSTGRES_PORT', '5432')} "
            f"dbname={os.environ.get('POSTGRES_DB', 'neae')} "
            f"user={os.environ.get('POSTGRES_USER', 'neae')} "
            f"password={os.environ.get('POSTGRES_PASSWORD', '')}")


class MensajeInvalido(Exception):
    """El mensaje no se puede procesar tal como está: va a neae.errores."""


# =================================================================== 2. procesamiento (Polars)
class Dataset:
    """
    Documentos del dataset limpio, ya agregados con Polars: un registro por doc_id con su texto
    completo y sus estadísticas. Se vuelve a cargar solo si cambia el dataset o el catálogo.
    """
    def __init__(self, ruta=LIMPIOS, catalogo=CATALOGO):
        self.ruta, self.catalogo, self.mtime, self.docs = ruta, catalogo, None, {}

    def documento(self, doc_id):
        for ruta in (self.ruta, self.catalogo):
            if not ruta.exists():
                raise FileNotFoundError(f"No existe {ruta}: ¿está montada la carpeta "
                                        f"{ruta.parent.name}?")
        mtime = (self.ruta.stat().st_mtime, self.catalogo.stat().st_mtime)
        if mtime != self.mtime:
            self.docs, self.mtime = self._cargar(), mtime
        if doc_id not in self.docs:
            raise MensajeInvalido(f"el documento {doc_id} no está en {self.ruta.name}")
        return self.docs[doc_id]

    def _cargar(self):
        docs = cargar_documentos(self.ruta, self.catalogo)
        print(f"Dataset cargado: {len(docs)} documentos de {self.ruta.name}")
        return docs


def validar(valor):
    try:
        m = json.loads(valor)
    except (TypeError, ValueError) as e:
        raise MensajeInvalido(f"no es JSON válido: {e}")
    if not isinstance(m, dict) or m.get("evento") not in EVENTOS:
        raise MensajeInvalido(f"evento desconocido: {m.get('evento') if isinstance(m, dict) else m!r}")
    if not isinstance(m.get("doc_id"), str) or len(m["doc_id"]) != 12:
        raise MensajeInvalido(f"doc_id inválido: {m.get('doc_id')!r}")
    return m


def a_booleano(valor):
    if isinstance(valor, str):
        return valor.strip().lower() in ("true", "1", "si", "sí", "yes")
    return bool(valor)


# =================================================================== 3. guardar en PostgreSQL
# Varios consumidores trabajan a la vez (uno por partición). Una fila que modifican todos (la
# ejecución, la fuente gobierno_vasco...) queda bloqueada hasta el final de cada transacción y los
# pone en fila. Por eso las filas compartidas se LEEN, se crean solo si faltan y se modifican solo
# si de verdad cambian; y los contadores de la ejecución se suman al final, justo antes de
# confirmar, para que el bloqueo dure lo mínimo.
def buscar_o_crear(cur, tabla, clave, valor, extra=None):
    """id de la fila de `tabla` con `clave` = valor. La crea si no existe, sin bloquear las que
    ya existen. `extra` son columnas que se ponen al crearla."""
    extra = extra or {}
    cur.execute(f"SELECT id FROM {tabla} WHERE {clave} = %s", (valor,))
    fila = cur.fetchone()
    if fila is None:
        columnas = [clave, *extra]
        cur.execute(f"INSERT INTO {tabla} ({', '.join(columnas)}) "
                    f"VALUES ({', '.join(['%s'] * len(columnas))}) "
                    f"ON CONFLICT ({clave}) DO NOTHING RETURNING id", (valor, *extra.values()))
        fila = cur.fetchone()
        if fila is None:                      # la ha creado otro consumidor justo a la vez
            cur.execute(f"SELECT id FROM {tabla} WHERE {clave} = %s", (valor,))
            fila = cur.fetchone()
    return fila[0]


def registrar_ejecucion(cur, evento):
    nombre = evento.get("ejecucion") or "manual"
    fecha = evento.get("fecha") or datetime.now(timezone.utc).isoformat()
    return buscar_o_crear(cur, "ejecucion", "prefect_flow_run", nombre, {"inicio": fecha})


def contar(cur, ejecucion_id, columna, detalle=None):
    """Suma 1 a un contador de la ejecución. Bloquea su fila: tiene que ser lo último."""
    cur.execute(f"UPDATE ejecucion SET {columna} = {columna} + 1, fin = now(), "
                "detalle_error = COALESCE(detalle_error, %s), "
                "estado = CASE WHEN %s = 'errores' THEN 'parcial' ELSE estado END "
                "WHERE id = %s", (detalle, columna, ejecucion_id))


def actualizar_version(cur, documento_id, doc, ejecucion_id):
    """
    Cierra la versión vigente y abre la siguiente si ha cambiado el contenido. Una corrección de
    etiquetas, etapas o licencia no crea versión: el documento es el mismo.
    El "borrado" del archivo antiguo y el "nuevo" del actual tienen distinto doc_id y pueden
    llegar en cualquier orden (son de distinta partición): el resultado es el mismo.
    """
    ruta = doc["documento"] or doc["doc_id"]
    # dos consumidores no pueden tocar a la vez las versiones de la misma ruta
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (ruta,))
    cur.execute("""
        SELECT documento_id, ruta_origen, titulo, url, texto FROM documento_version
        WHERE vigente_hasta IS NULL AND (ruta_origen = %s OR documento_id = %s)""",
                (ruta, documento_id))
    titulo = doc["titulo_documento"] or ruta
    if cur.fetchall() == [(documento_id, ruta, titulo, doc["url"], doc["texto"])]:
        return
    cur.execute("""
        UPDATE documento_version SET vigente_hasta = clock_timestamp()
        WHERE vigente_hasta IS NULL AND (ruta_origen = %s OR documento_id = %s)""",
                (ruta, documento_id))
    cur.execute("""
        INSERT INTO documento_version (ruta_origen, version, documento_id, ejecucion_id, titulo,
                                       url, texto, vigente_desde)
        SELECT %(ruta)s, COALESCE(max(version), 0) + 1, %(id)s, %(ejecucion)s, %(titulo)s,
               %(url)s, %(texto)s, clock_timestamp()
        FROM documento_version WHERE ruta_origen = %(ruta)s""", {
            "ruta": ruta, "id": documento_id, "ejecucion": ejecucion_id, "titulo": titulo,
            "url": doc["url"], "texto": doc["texto"]})


def guardar(conn, dataset, evento):
    """
    Procesa y guarda un evento en una sola transacción.
    Devuelve 'insertado', 'actualizado', 'borrado' o 'sin_cambios' (ya estaba así).
    """
    doc = None
    if evento["evento"] != "borrado":
        doc = dataset.documento(evento["doc_id"])
        # el dataset ha cambiado desde que se publicó el evento, o este equipo tiene uno antiguo
        if evento.get("checksum") and evento["checksum"] != doc["checksum"]:
            raise MensajeInvalido(f"el dataset tiene otra versión de {evento['doc_id']}: se anunció "
                                  f"{evento['checksum'][:12]} y hay {doc['checksum'][:12]}")
    with conn.transaction(), conn.cursor() as cur:
        ejecucion_id = registrar_ejecucion(cur, evento)

        if evento["evento"] == "borrado":
            cur.execute("""
                UPDATE documento SET estado = 'borrado', actualizado_en = now(), ejecucion_id = %s
                WHERE doc_id = %s AND estado <> 'borrado' RETURNING id""",
                        (ejecucion_id, evento["doc_id"]))
            fila = cur.fetchone()
            if fila is None:
                return "sin_cambios"
            cur.execute("UPDATE documento_version SET vigente_hasta = clock_timestamp() "
                        "WHERE documento_id = %s AND vigente_hasta IS NULL", fila)
            contar(cur, ejecucion_id, "docs_borrados")
            return "borrado"

        fuente_id = buscar_o_crear(cur, "fuente", "nombre", doc.get("organismo") or "sin_determinar")
        licencia_id = buscar_o_crear(cur, "licencia", "nombre", doc["licencia"],
                                     {"url": doc["licencia_url"]})
        if doc["licencia_url"]:
            cur.execute("UPDATE licencia SET url = %s WHERE id = %s AND url IS DISTINCT FROM %s",
                        (doc["licencia_url"], licencia_id, doc["licencia_url"]))

        # upsert del documento. El WHERE evita reescribirlo si llega dos veces igual
        cur.execute("""
            INSERT INTO documento (doc_id, fuente_id, licencia_id, ejecucion_id, ruta_origen, titulo, url,
                                   tipo_documento, publico, sensible, texto, n_chunks, n_palabras,
                                   pagina_max, checksum, estado, procesado_en)
            VALUES (%(doc_id)s, %(fuente_id)s, %(licencia_id)s, %(ejecucion_id)s, %(ruta)s,
                    %(titulo)s, %(url)s,
                    %(tipo_documento)s, %(publico)s, %(sensible)s, %(texto)s, %(n_chunks)s,
                    %(n_palabras)s, %(pagina_max)s, %(checksum)s, 'procesado', now())
            ON CONFLICT (doc_id) DO UPDATE SET
                fuente_id = EXCLUDED.fuente_id, licencia_id = EXCLUDED.licencia_id,
                ejecucion_id = EXCLUDED.ejecucion_id,
                ruta_origen = EXCLUDED.ruta_origen, titulo = EXCLUDED.titulo, url = EXCLUDED.url,
                tipo_documento = EXCLUDED.tipo_documento, publico = EXCLUDED.publico,
                sensible = EXCLUDED.sensible, texto = EXCLUDED.texto,
                n_chunks = EXCLUDED.n_chunks, n_palabras = EXCLUDED.n_palabras,
                pagina_max = EXCLUDED.pagina_max, checksum = EXCLUDED.checksum,
                estado = 'procesado', procesado_en = now(), actualizado_en = now()
            WHERE documento.checksum IS DISTINCT FROM EXCLUDED.checksum
               OR documento.estado <> 'procesado'
            RETURNING id, (xmax = 0) AS insertado""", {
                "doc_id": doc["doc_id"], "fuente_id": fuente_id, "licencia_id": licencia_id,
                "ejecucion_id": ejecucion_id,
                "ruta": doc.get("documento") or doc["doc_id"],
                "titulo": doc.get("titulo_documento") or doc.get("documento") or doc["doc_id"],
                "url": doc.get("url"),
                "tipo_documento": doc.get("tipo_documento"), "publico": doc.get("publico"),
                "sensible": a_booleano(doc.get("sensible")), "texto": doc["texto"],
                "n_chunks": doc["n_chunks"], "n_palabras": doc["n_palabras"],
                "pagina_max": doc["pagina_max"], "checksum": doc["checksum"]})
        fila = cur.fetchone()
        if fila is None:
            return "sin_cambios"
        documento_id, insertado = fila

        # dificultad (se crea si es nueva) y relación N:M, que se rehace entera
        cur.execute("DELETE FROM documento_dificultad WHERE documento_id = %s", (documento_id,))
        if doc.get("tipo_necesidad"):
            nombre = doc.get("nombre_necesidad") or doc["tipo_necesidad"]
            dificultad_id = buscar_o_crear(cur, "dificultad", "codigo", doc["tipo_necesidad"],
                                           {"nombre": nombre})
            cur.execute("UPDATE dificultad SET nombre = %s WHERE id = %s AND nombre IS DISTINCT FROM %s",
                        (nombre, dificultad_id, nombre))
            cur.execute("INSERT INTO documento_dificultad (documento_id, dificultad_id) VALUES (%s, %s)",
                        (documento_id, dificultad_id))

        # etapas (N:M): el catálogo ya ha comprobado que los nombres son de los que existen
        cur.execute("DELETE FROM documento_etapa WHERE documento_id = %s", (documento_id,))
        cur.execute("INSERT INTO documento_etapa (documento_id, etapa_id) "
                    "SELECT %s, id FROM etapa_educativa WHERE nombre = ANY(%s)",
                    (documento_id, doc["etapas"]))

        actualizar_version(cur, documento_id, doc, ejecucion_id)
        contar(cur, ejecucion_id, "docs_nuevos" if insertado else "docs_actualizados")
        return "insertado" if insertado else "actualizado"


def mandar_a_errores(productor, msg, motivo):
    """Guarda el mensaje en neae.errores. Si Kafka no lo confirma lanza RuntimeError: así no se
    confirma el original y no se pierde."""
    fallos = []
    productor.produce(TOPIC_ERRORES, key=msg.key(), value=json.dumps({
        "motivo": motivo, "topic": msg.topic(), "particion": msg.partition(),
        "offset": msg.offset(), "fecha": datetime.now(timezone.utc).isoformat(),
        "mensaje_original": (msg.value() or b"").decode("utf-8", "replace"),
    }, ensure_ascii=False).encode("utf-8"),
        callback=lambda err, _: fallos.append(err) if err else None)
    if productor.flush(10) or fallos:
        raise RuntimeError(f"No se ha podido guardar el error en {TOPIC_ERRORES}: {fallos}")


def registrar_error(conn, evento_crudo, motivo):
    """Cuenta el error en su ejecución (si el mensaje la trae). Nunca debe romper el consumidor."""
    try:
        m = json.loads(evento_crudo)
        if not isinstance(m, dict) or not m.get("ejecucion"):
            return
        with conn.transaction(), conn.cursor() as cur:
            contar(cur, registrar_ejecucion(cur, m), "errores", motivo[:500])
    except Exception:
        pass


# =================================================================== bucle principal
def conectar_postgres(espera_max=30):
    """Conecta con PostgreSQL; si no responde, reintenta cada vez más espaciado."""
    espera, avisado = 2, False
    while True:
        try:
            conn = psycopg.connect(conninfo(), autocommit=True)
            if avisado:
                print("[ok] PostgreSQL ha vuelto")
            return conn
        except psycopg.OperationalError as e:
            if not avisado:
                print(f"[!] PostgreSQL no responde ({str(e).strip().splitlines()[0]}): "
                      "reintento hasta que vuelva...")
                avisado = True
            time.sleep(espera)
            espera = min(espera * 2, espera_max)


def ejecutar(consumidor, productor_errores, hasta_vaciar=False, espera_vacio=10):
    dataset = Dataset()
    conn = conectar_postgres()
    cuenta, vacio_desde = {}, time.monotonic()
    print(f"Escuchando {TOPIC} (grupo {GRUPO})... Ctrl+C para salir\n")
    try:
        while True:
            msg = consumidor.poll(1.0)
            if msg is None:
                if hasta_vaciar and time.monotonic() - vacio_desde > espera_vacio:
                    break
                continue
            if msg.error():
                print(f"[!] Error de Kafka: {msg.error()}")
                continue
            vacio_desde = time.monotonic()
            donde = f"[p{msg.partition()} o{msg.offset():>3}]"

            while True:                              # reintentar el MISMO mensaje si cae PostgreSQL
                try:
                    evento = validar(msg.value())
                    resultado = guardar(conn, dataset, evento)
                    print(f"{donde} {evento['evento']:<10} {evento['doc_id']} -> {resultado}")
                    break
                except (MensajeInvalido, psycopg.DataError, psycopg.IntegrityError) as e:
                    # DataError e IntegrityError: PostgreSQL rechaza el contenido del documento
                    resultado = "error"
                    print(f"{donde} ERROR -> {TOPIC_ERRORES}: {e}")
                    mandar_a_errores(productor_errores, msg, str(e))
                    registrar_error(conn, msg.value(), str(e))
                    break
                except psycopg.OperationalError:
                    try:
                        conn.close()
                    except Exception:
                        pass
                    time.sleep(1)                    # p. ej. disco lleno: conecta, pero no guarda
                    conn = conectar_postgres()       # espera a que vuelva y repite este mensaje

            consumidor.commit(message=msg, asynchronous=False)   # 4. confirmar DESPUÉS de guardar
            cuenta[resultado] = cuenta.get(resultado, 0) + 1
    except KeyboardInterrupt:
        pass
    finally:
        conn.close()
        print(f"\nResumen: {cuenta}")
    return cuenta


def crear_consumidor():
    caido = {"si": False}

    def avisar(err):
        if err.code() in (KafkaError._ALL_BROKERS_DOWN, KafkaError._TRANSPORT) and not caido["si"]:
            caido["si"] = True
            print("[!] Kafka no responde: sigo esperando...")

    consumidor = Consumer({
        "bootstrap.servers": BOOTSTRAP,
        "group.id": GRUPO,                # Kafka recuerda hasta dónde ha confirmado este grupo
        "auto.offset.reset": "earliest",  # la primera vez, desde el principio del topic
        "enable.auto.commit": False,      # confirmamos a mano, después de guardar en PostgreSQL
        "log_level": 0,
        "error_cb": avisar,
    })
    def repartir(_, particiones):
        print(f"Particiones asignadas: {sorted(p.partition for p in particiones) or 'ninguna'}")

    def quitar(_, particiones):
        print(f"Particiones retiradas: {sorted(p.partition for p in particiones)}")

    consumidor.subscribe([TOPIC], on_assign=repartir, on_revoke=quitar)
    return consumidor


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--hasta-vaciar", action="store_true",
                        help="procesar lo pendiente y terminar (si no llega nada en 10 s)")
    a = parser.parse_args()

    def parar(*_):
        raise KeyboardInterrupt

    # docker stop manda SIGTERM. Sin esto el proceso (PID 1 en el contenedor) no lo atiende: Docker lo
    # mata a los 10 s sin close() y Kafka tarda 45 s (session.timeout) en dar su partición a otro.
    # Con close() el consumidor deja el grupo al momento y el rebalanceo es inmediato.
    signal.signal(signal.SIGTERM, parar)
    consumidor = crear_consumidor()
    try:
        ejecutar(consumidor, Producer({"bootstrap.servers": BOOTSTRAP, "acks": "all",
                                       "log_level": 0}), hasta_vaciar=a.hasta_vaciar)
    finally:
        try:
            consumidor.close()
        except KeyboardInterrupt:
            pass