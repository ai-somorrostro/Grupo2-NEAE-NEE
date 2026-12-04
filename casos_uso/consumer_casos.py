"""
CONSUMER: lee los casos de uso del topic "casos_uso" de Kafka
y los guarda uno a uno en data/casos/casos_simulados.json.

Antes de guardar cada caso comprueba que tiene todos los campos, que está en castellano
y que no se parece demasiado a otro caso ya guardado.

Uso:
    python consumer_casos.py
"""
from confluent_kafka import Consumer

import importlib.util
import json
from pathlib import Path


# Configuración

BOOTSTRAP_SERVERS = "localhost:9092"

TOPIC = "casos_uso"

GROUP_ID = "guardar_casos"

# Cargamos scripts/05_generar_casos.py (ahí están las funciones para comprobar y guardar)
RUTA_05 = Path(__file__).resolve().parents[1] / "scripts" / "05_generar_casos.py"
spec = importlib.util.spec_from_file_location("generador", RUTA_05)
generador = importlib.util.module_from_spec(spec)
spec.loader.exec_module(generador)


# Consumer

consumer = Consumer({

    "bootstrap.servers":
        BOOTSTRAP_SERVERS,

    "group.id":
        GROUP_ID,

    # Si el grupo es nuevo, empieza por el primer mensaje del topic
    "auto.offset.reset":
        "earliest",

    # Confirmamos el offset NOSOTROS, solo después de guardar el caso.
    # Si el consumer se cae entre medias, Kafka nos lo vuelve a dar.
    "enable.auto.commit":
        False
})

consumer.subscribe([TOPIC])

# Casos que ya estaban guardados (para no repetir)
casos = generador.leer_casos()

print("Consumer iniciado.")
print(f"Topic: {TOPIC}")
print(f"Casos ya guardados: {len(casos)}")
print("Esperando casos...\n")

# Recibir mensajes

try:

    while True:

        msg = consumer.poll(1)

        if msg is None:
            continue

        if msg.error():
            print(f"Error Kafka: {msg.error()}")
            continue

        try:
            caso = json.loads(msg.value().decode("utf-8"))
            motivo = generador.guardar_caso(caso, casos)   # None si el caso es bueno
        except (ValueError, TypeError, AttributeError):
            motivo = "el mensaje no es un caso de uso"

        if motivo:
            print(f"Caso descartado: {motivo}")
        else:
            generador.escribir_casos(casos)
            print("=" * 50)
            print("Nuevo caso guardado")
            print(f"Id: {casos[-1]['chunk_id']}")
            print(f"Necesidad: {casos[-1]['nombre_necesidad']}")
            print(f"Curso: {casos[-1]['curso']}")
            print(f"Título: {casos[-1]['titulo']}")
            print("=" * 50)

        # Ya está guardado (o descartado): avisamos a Kafka
        consumer.commit(message=msg)

except KeyboardInterrupt:

    print("Finalizando consumer...")

finally:

    consumer.close()
