# Imagen del frontend del chatbot (Streamlit).
# Se construye desde la raíz del repo (lo hace el docker-compose.yml de la raíz).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY fronted/requirements.txt fronted/requirements.txt
RUN pip install --no-cache-dir -r fronted/requirements.txt

# La página llama al chatbot (chatbot/) y usa el 05 para comprobar los casos del profesorado
COPY chatbot/*.py chatbot/
COPY scripts/05_generar_casos.py scripts/05_generar_casos.py
COPY config/diccionario_necesidades.csv config/diccionario_necesidades.csv
COPY fronted/ fronted/

# Sin root dentro del contenedor (mismo UID que el usuario g2, para escribir en data/,
# que se monta como volumen desde docker-compose.yml)
ARG UID=1001
RUN useradd --uid ${UID} --create-home web
USER web

# Se arranca desde fronted/ para que Streamlit lea fronted/.streamlit/config.toml (el tema)
WORKDIR /app/fronted
EXPOSE 8501
CMD ["streamlit", "run", "app.py", "--server.address", "0.0.0.0", "--server.port", "8501"]
