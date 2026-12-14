"""
consumidor_prueba.py · Consumidor de prueba del topic neae.eventos
------------------------------------------------------------------
Solo para comprobar que el productor funciona: lee los eventos y los muestra por pantalla.
NO guarda nada (el consumidor que guarda en PostgreSQL es otro).

Uso:
  python kafka/consumidor_prueba.py            lee desde el principio del topic
  python kafka/consumidor_prueba.py --nuevos   solo los eventos que lleguen a partir de ahora
Ctrl+C para salir.
"""
import argparse
import json
import os
import uuid
from collections import Counter

from confluent_kafka import Consumer, KafkaError, KafkaException

BOOTSTRAP = os.environ.get("KAFKA_BOOTSTRAP", "localhost:9092")
TOPIC = "neae.eventos"

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--nuevos", action="store_true")
    a = parser.parse_args()

    caido = {"si": False}

    def avisar_error(err):
        """Un solo aviso cuando se pierde la conexión (en vez de una línea cada 2 segundos)."""
        if err.code() in (KafkaError._ALL_BROKERS_DOWN, KafkaError._TRANSPORT) and not caido["si"]:
            caido["si"] = True
            print("\n[!] Kafka no responde: sigo esperando y me reconectaré cuando vuelva...")

    consumidor = Consumer({
        "bootstrap.servers": BOOTSTRAP,
        # grupo nuevo en cada ejecución: así siempre se puede volver a leer desde el principio
        "group.id": f"neae-prueba-{uuid.uuid4().hex[:6]}",
        "auto.offset.reset": "latest" if a.nuevos else "earliest",
        "enable.auto.commit": False,
        "log_level": 0,       # los avisos de conexión los da avisar_error, una sola vez
        "error_cb": avisar_error,
    })
    consumidor.subscribe([TOPIC])
    cuenta = Counter()
    print(f"Escuchando {TOPIC} en {BOOTSTRAP}... (Ctrl+C para salir)\n")
    try:
        while True:
            msg = consumidor.poll(1.0)
            if msg is None:
                continue
            if caido["si"]:
                caido["si"] = False
                print("[ok] Kafka ha vuelto: sigo leyendo\n")
            if msg.error():
                raise KafkaException(msg.error())
            m = json.loads(msg.value())
            cuenta[m["evento"]] += 1
            suma = (m.get("checksum") or "")[:10]
            print(f"[partición {msg.partition()} · offset {msg.offset():>3}] "
                  f"{m['evento']:<10} {m['doc_id']}  {suma:<10}  ejecución={m.get('ejecucion')}")
    except KeyboardInterrupt:
        pass
    finally:
        print(f"\nRecibidos: {dict(cuenta)}")
        try:
            consumidor.close()        # si Kafka está caído puede tardar unos segundos
        except KeyboardInterrupt:
            pass