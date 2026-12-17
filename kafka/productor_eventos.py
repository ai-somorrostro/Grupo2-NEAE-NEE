"""
productor_eventos.py · Productor de Kafka del pipeline NEAE
-----------------------------------------------------------
Avisa por Kafka de qué documentos del dataset limpio son nuevos, han cambiado o se han
borrado, para que un consumidor los procese y los guarde en PostgreSQL.
Lo llama la task "05 publicar en Kafka" del flow de Prefect; también se puede lanzar solo.

Los mensajes NO llevan contenido, solo identificadores (Kafka guarda los mensajes en disco
varios días): el consumidor lee el documento de data/clean/chunks_limpios.json.

Topic:  neae.eventos          (clave de cada mensaje = doc_id)
Valor:  {"version": 1, "evento": "nuevo" | "modificado" | "borrado", "doc_id": "...",
         "checksum": "<sha256 del texto limpio>" | null, "ejecucion": "...", "fecha": "..."}

Cómo decide cada evento: compara cada documento del dataset con lo último que se publicó
correctamente (data/reports/estado_kafka.json, doc_id -> checksum):
  nuevo       está ahora y no estaba
  modificado  estaba, pero su texto limpio ha cambiado (otro checksum)
  borrado     estaba y ya no está
Si Kafka falla, el estado no se actualiza y la siguiente ejecución vuelve a publicar.

Uso:
  python kafka/productor_eventos.py            publica los cambios
  python kafka/productor_eventos.py --todo     publica todos los documentos como "nuevo"
  KAFKA_BOOTSTRAP=host:9092 python kafka/productor_eventos.py
"""
from datetime import datetime
from pathlib import Path
import argparse
import hashlib
import json
import os

from confluent_kafka import KafkaException, Producer
from confluent_kafka.admin import AdminClient, NewTopic

RAIZ = Path(__file__).resolve().parent.parent
LIMPIOS = RAIZ / "data" / "clean" / "chunks_limpios.json"
ESTADO_KAFKA = RAIZ / "data" / "reports" / "estado_kafka.json"

BOOTSTRAP = os.environ.get("KAFKA_BOOTSTRAP", "localhost:9092")
TOPIC = "neae.eventos"
PARTICIONES = 3
VERSION_FORMATO = 1


# =================================================================== conexión
def comprobar_kafka(bootstrap=BOOTSTRAP, timeout=10):
    """Comprueba que Kafka responde y que existe el topic (con docker compose lo crea
    kafka-init; si no existe, por ejemplo con un Kafka sin Docker, se crea aquí)."""
    # log_level 2: la librería no escribe un aviso por cada intento de conexión fallido
    admin = AdminClient({"bootstrap.servers": bootstrap, "log_level": 2})
    try:
        topics = admin.list_topics(timeout=timeout).topics
    except KafkaException as e:
        raise ConnectionError(f"No se puede conectar con Kafka en {bootstrap}: {e}") from e
    if TOPIC not in topics:
        for futuro in admin.create_topics([NewTopic(TOPIC, num_partitions=PARTICIONES,
                                                    replication_factor=1)]).values():
            futuro.result()
        print(f"Topic creado: {TOPIC} ({PARTICIONES} particiones)")


def crear_productor(bootstrap=BOOTSTRAP):
    return Producer({
        "bootstrap.servers": bootstrap,
        "acks": "all",                # cuenta como enviado cuando Kafka lo ha guardado
        "enable.idempotence": True,   # si se reintenta un envío, Kafka no lo duplica
        "log_level": 2,
    })


# =================================================================== qué ha cambiado
def checksums_dataset(ruta=LIMPIOS):
    """{doc_id: sha256 del documento: título, url y texto limpio de sus chunks en orden}.
    El título y la url entran para que un cambio solo de título (config/titulos.csv) también
    llegue a PostgreSQL. Tiene que coincidir con el que calcula consumidor_postgres.py."""
    with open(ruta, encoding="utf-8") as f:
        chunks = json.load(f)
    textos = {}
    for c in chunks:
        textos.setdefault(c["doc_id"], []).append(
            c["chunk_id"] + "\n" + (c.get("titulo_documento") or "") + "\n"
            + (c.get("url") or "") + "\n" + c["texto"])
    return {d: hashlib.sha256("\n\n".join(t).encode("utf-8")).hexdigest()
            for d, t in textos.items()}


def leer_estado():
    if not ESTADO_KAFKA.exists():
        return {}
    return json.loads(ESTADO_KAFKA.read_text(encoding="utf-8"))["documentos"]


def guardar_estado(checksums, bootstrap):
    ESTADO_KAFKA.parent.mkdir(parents=True, exist_ok=True)
    ESTADO_KAFKA.write_text(json.dumps({
        "fecha": datetime.now().astimezone().isoformat(timespec="seconds"),
        "bootstrap": bootstrap, "topic": TOPIC,
        "documentos": dict(sorted(checksums.items())),
    }, ensure_ascii=False, indent=1), encoding="utf-8")


def calcular_eventos(todo=False):
    """Lista de (doc_id, evento, checksum) en el orden en que se publican."""
    actuales = checksums_dataset()
    anteriores = {} if todo else leer_estado()
    eventos = [(d, "borrado", None) for d in sorted(set(anteriores) - set(actuales))]
    for d, suma in sorted(actuales.items()):
        if d not in anteriores:
            eventos.append((d, "nuevo", suma))
        elif anteriores[d] != suma:
            eventos.append((d, "modificado", suma))
    return eventos, actuales


def hay_pendiente():
    """True si hay cambios sin publicar (p. ej. porque la última publicación falló)."""
    return LIMPIOS.exists() and bool(calcular_eventos()[0])


# =================================================================== publicar
def enviar_eventos(productor, eventos, ejecucion):
    """Envía [(doc_id, evento, checksum)] y espera a que Kafka los confirme todos. Si falta
    alguno lanza RuntimeError. Lo usa también reprocesar_errores.py."""
    errores = []

    def informe_entrega(err, msg):
        if err is not None:
            errores.append(f"{msg.key().decode()}: {err}")

    ahora = datetime.now().astimezone().isoformat(timespec="seconds")
    for doc_id, evento, suma in eventos:
        mensaje = {"version": VERSION_FORMATO, "evento": evento, "doc_id": doc_id,
                   "checksum": suma, "ejecucion": ejecucion, "fecha": ahora}
        productor.produce(TOPIC, key=doc_id.encode("utf-8"),
                          value=json.dumps(mensaje).encode("utf-8"), callback=informe_entrega)
        productor.poll(0)

    pendientes = productor.flush(30)          # esperar a que Kafka confirme TODOS los mensajes
    if pendientes or errores:
        raise RuntimeError(f"Kafka no ha confirmado {pendientes} mensajes y {len(errores)} "
                           f"han fallado. Primeros errores: {errores[:3]}")


def publicar(todo=False, ejecucion=None, bootstrap=BOOTSTRAP, productor=None):
    """
    Publica un evento por cada documento nuevo, modificado o borrado. Devuelve un resumen.
    Lanza una excepción si Kafka no responde o no confirma algún mensaje: la task de Prefect
    falla y se reintenta, y el estado no se actualiza.
    """
    if not LIMPIOS.exists():
        raise FileNotFoundError(f"No existe {LIMPIOS}: ejecuta antes la limpieza")
    eventos, actuales = calcular_eventos(todo)
    cuenta = {"nuevo": 0, "modificado": 0, "borrado": 0}
    for _, evento, _ in eventos:
        cuenta[evento] += 1
    if not eventos:
        print("No hay documentos nuevos, modificados ni borrados: no se publica nada.")
        return {"publicado": False, **cuenta}

    if productor is None:
        comprobar_kafka(bootstrap)
        productor = crear_productor(bootstrap)

    enviar_eventos(productor, eventos, ejecucion)
    guardar_estado(actuales, bootstrap)
    print(f"Publicados en {TOPIC}: {cuenta['nuevo']} nuevos, {cuenta['modificado']} "
          f"modificados, {cuenta['borrado']} borrados")
    return {"publicado": True, **cuenta, "topic": TOPIC}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--todo", action="store_true",
                        help='publicar todos los documentos como "nuevo"')
    parser.add_argument("--bootstrap", default=BOOTSTRAP)
    a = parser.parse_args()
    try:
        publicar(todo=a.todo, ejecucion="manual", bootstrap=a.bootstrap)
    except (ConnectionError, RuntimeError, FileNotFoundError) as e:
        # a mano basta con el mensaje; dentro de Prefect la excepción hace que se reintente
        print(f"ERROR: {e}")
        raise SystemExit(1)