"""
PRODUCER: genera casos de uso con qwen y los envía al topic "casos_uso" de Kafka.

Para cada necesidad (TDAH, TEA, discalculia...) le pide a qwen casos inventados pero
realistas, basados en los documentos limpios (data/clean/chunks_limpios.json).
Lo de hablar con qwen está en scripts/05_generar_casos.py.

Uso:
    python producer_casos.py              # todas las necesidades (unos 150 casos, ~80 min)
    python producer_casos.py tdah 2       # solo 2 casos de TDAH
"""
from confluent_kafka import Producer

import importlib.util
import json
import os
import random
import sys
from pathlib import Path


# Configuración

BOOTSTRAP_SERVERS = os.getenv("KAFKA_BOOTSTRAP", "localhost:9092")   # en Docker: kafka:29092
TOPIC = "casos_uso"

# Cargamos scripts/05_generar_casos.py
# (su nombre empieza por un número y por eso no se puede hacer "import")
RUTA_05 = Path(__file__).resolve().parents[1] / "scripts" / "05_generar_casos.py"
spec = importlib.util.spec_from_file_location("generador", RUTA_05)
generador = importlib.util.module_from_spec(spec)
spec.loader.exec_module(generador)


# Producer

producer = Producer({
    "bootstrap.servers": BOOTSTRAP_SERVERS
})


def delivery_report(err, msg):
    """Kafka llama a esta función cuando confirma (o falla) el envío."""

    if err is not None:
        print(f"Error enviando mensaje: {err}")


def enviar_casos(necesidad, cuantos=None):
    """Genera los casos de una necesidad y los envía a Kafka. Devuelve cuántos ha enviado."""

    datos = generador.cargar_datos()

    # Si no nos dicen cuántos, más casos para las necesidades con poca información
    if cuantos is None:
        chunks = len(datos["por_necesidad"].get(necesidad, []))
        cuantos = generador.casos_objetivo(chunks)

    etapas = list(generador.ETAPAS)   # infantil, primaria, eso, bachillerato, fp
    inicio = random.randrange(len(etapas))   # empezamos por una etapa al azar
    enviados = 0

    for i in range(cuantos):

        etapa = etapas[(inicio + i) % len(etapas)]   # cada caso en una etapa distinta

        caso, motivo = generador.generar_caso(necesidad, etapa, datos)

        if caso is None:
            print(f"qwen ha dado un caso que no vale: {motivo}")
            continue

        producer.produce(
            topic=TOPIC,
            value=json.dumps(caso, ensure_ascii=False).encode("utf-8"),
            callback=delivery_report
        )

        producer.poll(0)

        enviados += 1
        print(f"Caso enviado ({necesidad}, {etapa}): {caso['titulo']}")

    # Esperamos a que Kafka confirme todos los mensajes
    producer.flush()

    return enviados


if __name__ == "__main__":

    datos = generador.cargar_datos()

    if len(sys.argv) > 1:
        # comprueba que la necesidad existe en config/diccionario_necesidades.csv
        necesidades = generador.necesidades_a_generar(datos, [sys.argv[1]])
    else:
        necesidades = generador.necesidades_a_generar(datos)   # todas menos "general"

    cuantos = int(sys.argv[2]) if len(sys.argv) > 2 else None

    print("Generando casos de uso...\n")

    total = 0
    for necesidad in necesidades:
        total += enviar_casos(necesidad, cuantos)

    print(f"\nTotal: {total} casos enviados a Kafka")
