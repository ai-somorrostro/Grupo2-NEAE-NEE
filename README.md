# DataMind · Grupo 2 NEAE/NEE

Asistente RAG para consultar guías educativas sobre Necesidades Específicas de
Apoyo Educativo (NEAE) y Necesidades Educativas Especiales (NEE). El sistema
procesa documentos, los indexa en Elasticsearch, recupera fragmentos relevantes y
genera respuestas con un modelo local, mostrando siempre las fuentes.

## Arquitectura

```text
Scraping / PDFs
      │
      ▼
Inventario → conversión → traducción → troceo → limpieza → embeddings
      │                                              │
      ├── Kafka ──▶ PostgreSQL                        └──▶ Elasticsearch
      │                (trazabilidad)                       (neae-chunks)
      │
      └── Logstash ──▶ Elasticsearch / Kibana
                         (casos, consultas y logs de scraping)

Pregunta del docente
      │
      ▼
Frontend Streamlit ──▶ API FastAPI ──▶ pplx-embed-context + kNN
                                           │
                                           ▼
                                  Qwen3-Reranker + umbral
                                           │
                                           ▼
                                   LLM local vía Ollama
```

## Módulos principales

| Ruta | Función |
| --- | --- |
| `scripts/` | Scraping, conversión, traducción, troceo, limpieza, embeddings y carga en Elasticsearch. |
| `pipeline/` | Flujo de Prefect que orquesta la preparación de datos. |
| `kafka/` | Productor y consumidor de eventos hacia PostgreSQL. |
| `postgres/` | Esquema, consultas y documentación de la base de datos. |
| `elastic/` | Pipelines de Logstash, mappings, ILM, templates y Metricbeat. |
| `api/` | API FastAPI de búsqueda y recuperación. |
| `chatbot/` | Orquestación RAG, generación, contexto y registro de consultas. |
| `fronted/` | Frontend Streamlit activo del asistente. |
| `frontend/` | Versión anterior del frontend; se conserva por compatibilidad. |
| `casos_uso/` | Casos sintéticos, Kafka, Prefect y dashboards de casos. |
| `benchmark/` | Comparativas de embeddings, rerankers, visión y respuestas. |
| `pruebas/` | Evaluación del chatbot y resultados. |
| `docs/` | Documentación técnica y funcional. |

## Lanzar todo con Docker (servidor GPU)

En el servidor GPU (g2-gpu), desde la raíz del repo, un solo comando levanta todo lo nuestro:

```bash
cp .env.example .env            # y rellenarlo (claves de Elastic, API_CLAVE, PostgreSQL...)
mkdir -p certs && cp ~/certs/http_ca.crt certs/   # certificado de Elasticsearch
docker compose up -d --build
docker compose ps
```

| Servicio | Qué hace | Dónde |
|---|---|---|
| `api` | API de búsqueda y agente (FastAPI, GPU). Tarda ~2 min en cargar los modelos. | `:8000/docs` |
| `frontend` | Página del chatbot (Streamlit). Arranca cuando la API está lista. | `:8501` |
| `kafka`, `zookeeper`, `kafka-init` | Kafka y sus topics (`neae.eventos`, `neae.errores`, `casos_uso`). | `:9092` |
| `postgres` | Base de datos de documentos. | `:5432` |
| `consumidor-postgres` | `neae.eventos` → PostgreSQL. | |
| `producer-casos` | qwen inventa casos de aula sin parar → `casos_uso`. | |
| `consumer-casos` | `casos_uso` → `data/casos/casos_simulados.json` + Logstash (Kibana). | |
| `kafka-ui`, `adminer` | Interfaces web de Kafka y PostgreSQL. | `:8080`, `:8081` |

Elasticsearch, Logstash y Kibana **no** van en el compose: están en las VMs del clúster ELK
y los contenedores se conectan a ellos con las variables del `.env` (`ES_URL`, `ES_API_KEY_API`,
`LOGSTASH_URL`, `LOGSTASH_CASOS_URL`). Tampoco Ollama, que ya corre en el servidor, ni Prefect.
La API, el frontend y el productor de casos usan la red del servidor (`network_mode: host`)
porque Ollama solo escucha en `127.0.0.1:11434`.

Para ver lo que pasa: `docker compose logs -f frontend` (o el servicio que sea).
Para parar: `docker compose down`.

## Arranque rápido

### 1. Preparar el entorno

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

En `.env`, rellena como mínimo `POSTGRES_PASSWORD`, `ES_API_KEY`, `ES_CA_CERT`,
`ES_API_KEY_API` y `API_CLAVE`. No subas `.env` al repositorio.

### 2. Levantar Kafka, PostgreSQL y las interfaces

En un PC sin GPU NVIDIA se levantan solo estos servicios (la API necesita la GPU del servidor):

```bash
docker compose up -d kafka kafka-init postgres kafka-ui adminer
```

- Kafka UI: `http://localhost:8080`
- Adminer: `http://localhost:8081`

### 3. Preparar los datos

El flujo está documentado en [`casos_uso/README.md`](casos_uso/README.md). Los
pasos principales son:

```bash
python pipeline/flujo_prefect.py
```

También se pueden ejecutar las fases por separado:

```bash
python scripts/00_scraping_inklusiogunea.py
python scripts/01_inventario.py
python scripts/02_convertir.py
python scripts/03_trocear.py
python scripts/04_limpiar.py
python scripts/05_embeddings.py
python scripts/06_cargar_elastic.py
```

### 4. Arrancar la API

```bash
uvicorn main:crear_app --factory --app-dir api --host 0.0.0.0 --port 8000
```

Documentación interactiva: `http://localhost:8000/docs`.

### 5. Arrancar el frontend

```bash
cd fronted
streamlit run app.py
```

Para una demo sin API ni Ollama:

```bash
cd fronted
streamlit run demo.py
```

## Elasticsearch, Kibana e ILM

- Los dashboards de casos y consultas están en `Dashboards_ELK/`.
- Los pipelines de Logstash están en `elastic/logstash/`.
- Las políticas ILM, templates y la explicación de los índices históricos están
  en [`elastic/ilm/README.md`](elastic/ilm/README.md).
- La política de consultas (`politica-consultas-chatbot-g2`) se aplica al data
  stream `neae-consultas-activo`.
- La política de scraping (`politica-scraping-neae-g2`) se aplica al alias
  `scraping-neae`.
- Los índices `scraping-neae-2026.*` son históricos y no están gestionados por la
  política nueva.

## Pruebas

```bash
pytest api/test_api.py -q
```

La evaluación del chatbot está en
[`pruebas/resultados/evaluacion.md`](pruebas/resultados/evaluacion.md).

## Documentación

- [`docs/GUIA_COMPLETA.md`](docs/GUIA_COMPLETA.md): guía funcional de todo el proyecto.
- [`docs/README.md`](docs/README.md): índice de documentación y mapa de evidencias.
- [`docs/diseno_postgresql.md`](docs/diseno_postgresql.md): diseño de PostgreSQL.
- [`docs/riesgos_y_ia_responsable.md`](docs/riesgos_y_ia_responsable.md): riesgos,
  privacidad, seguridad, sesgos y AI Act.
- [`docs/preguntas_sesgo.json`](docs/preguntas_sesgo.json): banco de pruebas de
  sesgo de género.
- [`elastic/ilm/README.md`](elastic/ilm/README.md): ILM, templates y retención.
- [`api/README_api.md`](api/README_api.md): API de búsqueda.
- [`scripts/README.md`](scripts/README.md): ingesta de datos, paso a paso.
- [`chatbot/README.md`](chatbot/README.md): chatbot RAG agéntico.
- [`casos_uso/README.md`](casos_uso/README.md): Kafka, Prefect y dashboards.
- [`benchmark/README.md`](benchmark/README.md): benchmarks de modelos.
- [`docs/estrategia_inferencia.md`](docs/estrategia_inferencia.md): estrategia de
  inferencia local en el procesamiento de documentos y en las respuestas.

## Estado

El proyecto incluye la ingesta documental, la carga en Elasticsearch, el asistente
RAG, la API, el frontend, los dashboards, las políticas ILM y la documentación de
riesgos y bases de datos. Las pruebas S1–S3 de seguridad y la ejecución completa
del banco de sesgos quedan documentadas como evidencias pendientes en el documento
de riesgos.
