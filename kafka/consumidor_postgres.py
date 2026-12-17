"""
consumidor_postgres.py · Consumidor de Kafka → PostgreSQL del pipeline NEAE
---------------------------------------------------------------------------
Lee los eventos del topic neae.eventos (los publica kafka/productor_eventos.py), procesa cada
documento y lo guarda en PostgreSQL (tablas de postgres/init/01_esquema.sql).

Por cada evento:
  1. lee y valida el mensaje                 {"evento": "nuevo", "doc_id": "...", ...}
  2. nuevo / modificado: busca el documento en data/clean/chunks_limpios.json y lo PROCESA
     con Polars (texto completo en orden, nº de chunks, palabras, páginas, etiquetas)
     borrado: no hay nada que procesar
  3. lo guarda en PostgreSQL en UNA transacción (o se guarda todo o nada):
     documento (upsert por doc_id) + fuente + dificultad + documento_dificultad + ejecucion
     borrado = borrado lógico: estado = 'borrado' (la fila se conserva)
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
import hashlib
import json
import os
import time

import polars as pl
import psycopg
from confluent_kafka import Consumer, KafkaError, Producer
from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
load_dotenv(RAIZ / ".env")

LIMPIOS = RAIZ / "data" / "clean" / "chunks_limpios.json"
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
    completo y sus estadísticas. Se vuelve a cargar solo si el archivo cambia.
    """
    def __init__(self, ruta=LIMPIOS):
        self.ruta, self.mtime, self.docs = ruta, None, {}

    def documento(self, doc_id):
        if not self.ruta.exists():
            raise FileNotFoundError(f"No existe {self.ruta}: ¿está montada la carpeta data/clean?")
        if self.ruta.stat().st_mtime != self.mtime:
            self.docs = self._cargar()
            self.mtime = self.ruta.stat().st_mtime
        if doc_id not in self.docs:
            raise MensajeInvalido(f"el documento {doc_id} no está en {self.ruta.name}")
        return self.docs[doc_id]

    def _cargar(self):
        with open(self.ruta, encoding="utf-8") as f:
            chunks = pl.DataFrame(json.load(f), infer_schema_length=None)
        for col in ("titulo_documento", "url"):          # datasets de antes de config/titulos.csv
            if col not in chunks.columns:
                chunks = chunks.with_columns(pl.lit(None, dtype=pl.String).alias(col))
        chunks = chunks.with_row_index("_orden").with_columns(
            pl.col("texto").str.count_matches(r"\w+").alias("_palabras"),
            pl.col("paginas").list.max().alias("_pagina_max"),
            (pl.col("chunk_id") + "\n" + pl.col("titulo_documento").cast(pl.String).fill_null("")
             + "\n" + pl.col("url").cast(pl.String).fill_null("") + "\n" + pl.col("texto"))
            .alias("_para_checksum"),
        )
        meta = [c for c in ("documento", "titulo_documento", "url", "tipo_necesidad", "nombre_necesidad",
                            "tipo_documento", "organismo", "publico", "sensible")
                if c in chunks.columns]
        docs = (chunks.sort("_orden")
                .group_by("doc_id", maintain_order=True)
                .agg(pl.col("texto").str.join("\n\n").alias("texto"),
                     pl.len().alias("n_chunks"),
                     pl.col("_palabras").sum().alias("n_palabras"),
                     pl.col("_pagina_max").max().alias("pagina_max"),
                     pl.col("_para_checksum").str.join("\n\n").alias("_para_checksum"),
                     *[pl.col(c).first() for c in meta]))
        resultado = {}
        for d in docs.to_dicts():
            # el mismo checksum que calcula el productor: detecta si el evento es de otra versión
            d["checksum"] = hashlib.sha256(d.pop("_para_checksum").encode("utf-8")).hexdigest()
            resultado[d["doc_id"]] = d
        print(f"Dataset cargado: {len(resultado)} documentos de {self.ruta.name}")
        return resultado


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
def registrar_ejecucion(cur, evento):
    nombre = evento.get("ejecucion") or "manual"
    fecha = evento.get("fecha") or datetime.now(timezone.utc).isoformat()
    cur.execute("""
        INSERT INTO ejecucion (prefect_flow_run, inicio, fin) VALUES (%s, %s, now())
        ON CONFLICT (prefect_flow_run) DO UPDATE SET fin = now()
        RETURNING id""", (nombre, fecha))
    return cur.fetchone()[0]


def contar(cur, ejecucion_id, columna, detalle=None):
    cur.execute(f"UPDATE ejecucion SET {columna} = {columna} + 1, "
                "detalle_error = COALESCE(detalle_error, %s), "
                "estado = CASE WHEN %s = 'errores' THEN 'parcial' ELSE estado END "
                "WHERE id = %s", (detalle, columna, ejecucion_id))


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
            if cur.fetchone() is None:
                return "sin_cambios"
            contar(cur, ejecucion_id, "docs_borrados")
            return "borrado"

        cur.execute("""
            INSERT INTO fuente (nombre) VALUES (%s)
            ON CONFLICT (nombre) DO UPDATE SET nombre = EXCLUDED.nombre RETURNING id""",
                    (doc.get("organismo") or "sin_determinar",))
        fuente_id = cur.fetchone()[0]

        # upsert del documento. El WHERE evita reescribirlo si llega dos veces igual
        cur.execute("""
            INSERT INTO documento (doc_id, fuente_id, ejecucion_id, ruta_origen, titulo, url,
                                   tipo_documento, publico, sensible, texto, n_chunks, n_palabras,
                                   pagina_max, checksum, estado, procesado_en)
            VALUES (%(doc_id)s, %(fuente_id)s, %(ejecucion_id)s, %(ruta)s, %(titulo)s, %(url)s,
                    %(tipo_documento)s, %(publico)s, %(sensible)s, %(texto)s, %(n_chunks)s,
                    %(n_palabras)s, %(pagina_max)s, %(checksum)s, 'procesado', now())
            ON CONFLICT (doc_id) DO UPDATE SET
                fuente_id = EXCLUDED.fuente_id, ejecucion_id = EXCLUDED.ejecucion_id,
                ruta_origen = EXCLUDED.ruta_origen, titulo = EXCLUDED.titulo, url = EXCLUDED.url,
                tipo_documento = EXCLUDED.tipo_documento, publico = EXCLUDED.publico,
                sensible = EXCLUDED.sensible, texto = EXCLUDED.texto,
                n_chunks = EXCLUDED.n_chunks, n_palabras = EXCLUDED.n_palabras,
                pagina_max = EXCLUDED.pagina_max, checksum = EXCLUDED.checksum,
                estado = 'procesado', procesado_en = now(), actualizado_en = now()
            WHERE documento.checksum IS DISTINCT FROM EXCLUDED.checksum
               OR documento.estado <> 'procesado'
            RETURNING id, (xmax = 0) AS insertado""", {
                "doc_id": doc["doc_id"], "fuente_id": fuente_id, "ejecucion_id": ejecucion_id,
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
            cur.execute("""
                INSERT INTO dificultad (codigo, nombre) VALUES (%s, %s)
                ON CONFLICT (codigo) DO UPDATE SET nombre = COALESCE(EXCLUDED.nombre, dificultad.nombre)
                RETURNING id""",
                        (doc["tipo_necesidad"], doc.get("nombre_necesidad") or doc["tipo_necesidad"]))
            cur.execute("INSERT INTO documento_dificultad (documento_id, dificultad_id) VALUES (%s, %s)",
                        (documento_id, cur.fetchone()[0]))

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
    consumidor.subscribe([TOPIC])
    return consumidor


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--hasta-vaciar", action="store_true",
                        help="procesar lo pendiente y terminar (si no llega nada en 10 s)")
    a = parser.parse_args()
    consumidor = crear_consumidor()
    try:
        ejecutar(consumidor, Producer({"bootstrap.servers": BOOTSTRAP, "acks": "all",
                                       "log_level": 0}), hasta_vaciar=a.hasta_vaciar)
    finally:
        try:
            consumidor.close()
        except KeyboardInterrupt:
            pass