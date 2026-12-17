"""
reprocesar_errores.py · Vuelve a intentar los eventos que acabaron en neae.errores
----------------------------------------------------------------------------------
Se lanza a mano cuando ya se ha corregido la causa del error. Lee los mensajes de neae.errores
que no se han reprocesado todavía y, por cada documento, publica UN evento nuevo en neae.eventos
con la versión que hay ahora en data/clean (no la que falló, que puede estar anticuada):

  el documento está en el dataset            -> "modificado" con su checksum actual
  no está, y el evento era un borrado        -> "borrado"
  no está, y el evento era nuevo/modificado  -> nada: el documento ya se ha retirado
  mensaje ilegible (sin doc_id válido)       -> nada: no se sabe de qué documento era

No duplica nada: si el documento ya estaba bien guardado, el consumidor responde "sin_cambios".
Los errores se dan por atendidos (commit) solo cuando Kafka confirma los eventos nuevos. Si un
documento vuelve a fallar, vuelve a neae.errores y aparecerá la próxima vez.

Uso:
  python kafka/reprocesar_errores.py --ver    enseña qué haría, sin publicar ni confirmar
  python kafka/reprocesar_errores.py          publica los eventos
Configuración: KAFKA_BOOTSTRAP en el .env (ver .env.example).
"""
from datetime import datetime
from pathlib import Path
import argparse
import json
import os
import sys
import time

from confluent_kafka import Consumer, KafkaError
from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
load_dotenv(RAIZ / ".env")                       # antes de importar el productor, que lo lee
sys.path.insert(0, str(Path(__file__).resolve().parent))

import productor_eventos as produccion  # noqa: E402

TOPIC_ERRORES = "neae.errores"
GRUPO = "neae-reproceso"          # Kafka recuerda qué errores ya se han reprocesado
ESPERA = 30                       # segundos máximos para llegar al final del topic


def leer_errores(consumidor, espera=ESPERA):
    """Los errores pendientes, hasta el final del topic (que tiene una sola partición)."""
    errores, limite = [], time.monotonic() + espera
    while time.monotonic() < limite:
        msg = consumidor.poll(1.0)
        if msg is None:
            continue
        if msg.error():
            if msg.error().code() == KafkaError._PARTITION_EOF:
                return errores
            continue                              # la librería reintenta la conexión sola
        errores.append(json.loads(msg.value()))
    raise ConnectionError(f"No se ha podido leer {TOPIC_ERRORES} entero en {espera} s "
                          f"(Kafka: {produccion.BOOTSTRAP})")


def evento_original(error):
    """El evento que falló, o None si no se puede saber de qué documento era."""
    try:
        evento = json.loads(error.get("mensaje_original") or "")
    except ValueError:
        return None
    if not isinstance(evento, dict) or not isinstance(evento.get("doc_id"), str) \
            or len(evento["doc_id"]) != 12:
        return None
    return evento


def decidir(errores, actuales):
    """
    Qué hacer con cada documento. `actuales` es {doc_id: checksum} del dataset de ahora.
    Devuelve (eventos, sin_accion): [(doc_id, evento, checksum, motivo)] y [(doc_id, explicación)].
    """
    ultimo, sin_accion = {}, []
    for error in errores:
        original = evento_original(error)
        if original is None:
            sin_accion.append(("?", f"mensaje ilegible: {error.get('motivo')}"))
        else:
            ultimo[original["doc_id"]] = (original, error.get("motivo"))
    eventos = []
    for doc_id, (original, motivo) in sorted(ultimo.items()):
        if doc_id in actuales:
            eventos.append((doc_id, "modificado", actuales[doc_id], motivo))
        elif original.get("evento") == "borrado":
            eventos.append((doc_id, "borrado", None, motivo))
        else:
            sin_accion.append((doc_id, "ya no está en el dataset"))
    return eventos, sin_accion


def reprocesar(consumidor, productor=None, ver=False, espera=ESPERA):
    errores = leer_errores(consumidor, espera)
    eventos, sin_accion = decidir(errores, produccion.checksums_dataset(produccion.LIMPIOS))
    print(f"{len(errores)} errores pendientes · {len(eventos)} documentos a reprocesar · "
          f"{len(sin_accion)} sin nada que hacer")
    for doc_id, evento, _, motivo in eventos:
        print(f"  {doc_id}  {evento:<10}  falló por: {motivo}")
    for doc_id, explicacion in sin_accion:
        print(f"  {doc_id:<12}  -           {explicacion}")
    if ver or not errores:
        return eventos

    if eventos:
        ejecucion = f"reproceso-{datetime.now():%Y%m%d-%H%M%S}"
        produccion.enviar_eventos(productor or produccion.crear_productor(),
                                  [e[:3] for e in eventos], ejecucion)
        print(f"Publicados en {produccion.TOPIC} con la ejecución {ejecucion}")
    consumidor.commit(asynchronous=False)        # ya están atendidos: no volver a leerlos
    return eventos


def crear_consumidor():
    consumidor = Consumer({
        "bootstrap.servers": produccion.BOOTSTRAP, "group.id": GRUPO,
        "auto.offset.reset": "earliest", "enable.auto.commit": False,
        "enable.partition.eof": True, "log_level": 2,
    })
    consumidor.subscribe([TOPIC_ERRORES])
    return consumidor


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--ver", action="store_true", help="enseñar qué haría, sin publicar nada")
    a = parser.parse_args()
    consumidor = crear_consumidor()
    try:
        reprocesar(consumidor, ver=a.ver)
    except (ConnectionError, RuntimeError, FileNotFoundError) as e:
        print(f"ERROR: {e}")
        raise SystemExit(1)
    finally:
        consumidor.close()
