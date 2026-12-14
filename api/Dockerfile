# Imagen de la API de búsqueda NEAE.
# Se construye desde la raíz del repo (lo hace docker compose con api/docker-compose.yml).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/hf

WORKDIR /app

# Primero las dependencias: si solo cambia el código, Docker reutiliza esta capa
COPY api/requirements.txt api/requirements.txt
RUN pip install --no-cache-dir -r api/requirements.txt

# La API usa cargar_modelo y codificar_consulta del 05 (mismo embedding que el índice)
COPY scripts/05_embeddings.py scripts/05_embeddings.py
COPY api/*.py api/
# /preguntar reutiliza el agente y el generador del chatbot
COPY chatbot/*.py chatbot/
COPY config/diccionario_necesidades.csv config/diccionario_necesidades.csv

# Sin root dentro del contenedor (mismo UID que el usuario g2, para leer la caché de modelos)
ARG UID=1001
RUN useradd --uid ${UID} --create-home api \
    && mkdir -p /hf && chown api /hf      # caché de modelos (volumen) escribible por el usuario api
USER api

EXPOSE 8000
CMD ["uvicorn", "main:crear_app", "--factory", "--app-dir", "api", "--host", "0.0.0.0", "--port", "8000"]