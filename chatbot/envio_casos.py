"""
envio_casos.py · Envía los casos del profesorado a Kafka y deja constancia de cada traspaso
===========================================================================================
    caso      -> Kafka (casos_uso) -> consumer_casos.py -> Logstash -> neae-casos-g2
    traspaso  -> data/casos/traspasos.jsonl  y  Logstash -> neae-casos-g2

El traspaso (sin datos de quién lo manda) va directo a Logstash, sin pasar por Kafka, para que
también queden registrados los casos que no se han podido enviar.
"""
import json
import logging
from pathlib import Path

import requests

from chatbot import config

log = logging.getLogger(__name__)
TRASPASOS = Path(__file__).resolve().parents[1] / "data" / "casos" / "traspasos.jsonl"


def enviar_a_kafka(caso):
    """Manda el caso al topic casos_uso. Devuelve None si Kafka lo ha recibido, o el error."""
    try:
        from confluent_kafka import Producer
    except ImportError:
        return "falta la librería confluent-kafka"
    errores = []
    try:
        productor = Producer({"bootstrap.servers": config.KAFKA_BOOTSTRAP, "message.timeout.ms": 5000})
        productor.produce(config.TOPIC_CASOS,
                          value=json.dumps(caso, ensure_ascii=False).encode("utf-8"),
                          callback=lambda err, _msg: err and errores.append(str(err)))
        pendientes = productor.flush(6)
    except Exception as error:
        return str(error)
    if errores or pendientes:
        return errores[0] if errores else "Kafka no ha confirmado el envío"
    return None


def registrar_traspaso(traspaso):
    """Guarda el traspaso en el JSONL y lo manda a Logstash. Nunca lanza un error: si Logstash
    no responde, se puede reenviar con casos_uso/reenviar_casos_logstash.py --traspasos."""
    try:
        TRASPASOS.parent.mkdir(parents=True, exist_ok=True)
        with open(TRASPASOS, "a", encoding="utf-8") as f:
            f.write(json.dumps(traspaso, ensure_ascii=False) + "\n")
    except OSError as e:
        log.warning("No se pudo guardar el traspaso en %s: %s", TRASPASOS, e)
    try:
        requests.post(config.LOGSTASH_CASOS_URL, json=traspaso,
                      timeout=config.REGISTRO_TIMEOUT).raise_for_status()
    except requests.RequestException as e:
        log.warning("No se pudo registrar el traspaso en ELK: %s", e)
