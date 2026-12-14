# Imagen de los programas que leen y escriben en Kafka:
#   kafka/consumidor_postgres.py   neae.eventos -> PostgreSQL
#   casos_uso/producer_continuo.py qwen -> casos_uso
#   casos_uso/consumer_casos.py    casos_uso -> data/casos/casos_simulados.json + Logstash
# El mismo docker-compose.yml de la raíz dice qué programa arranca cada contenedor.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY kafka/requirements.txt kafka/requirements.txt
RUN pip install --no-cache-dir -r kafka/requirements.txt

COPY kafka/*.py kafka/
COPY casos_uso/*.py casos_uso/
COPY scripts/05_generar_casos.py scripts/05_generar_casos.py
COPY config/diccionario_necesidades.csv config/diccionario_necesidades.csv
# data/ no va en la imagen: se monta como volumen (chunks limpios, casos y reportes)

# Sin root dentro del contenedor (mismo UID que el usuario g2, para escribir en data/)
ARG UID=1001
RUN useradd --uid ${UID} --create-home kafka
USER kafka
