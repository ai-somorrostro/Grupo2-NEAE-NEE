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
      │                (trazabilidad)                       (neae-chunks-v2)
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
| `pruebas/` | Evaluación del chatbot, pruebas de seguridad y sesgo, y sus resultados. |
| `Dashboards_ELK/` | Dashboards de Kibana exportados (NDJSON) para importarlos. |
| `docs/` | Documentación técnica y funcional. |

## Lanzar todo con Docker (servidor GPU)

Todo lo nuestro (API, chatbot, Kafka, PostgreSQL y el generador de casos) se levanta con
un solo comando en el servidor GPU. Elasticsearch, Logstash y Kibana **no** van en el
compose: están en las VMs del clúster ELK y los contenedores se conectan a ellos con el `.env`.

### 1. Entrar al servidor con los túneles

Hay que estar en la red de clase o con WireGuard. Desde el PC:

```bash
ssh -p 2202 -L 8501:localhost:8501 -L 8080:localhost:8080 g2@192.168.136.227
```

Los túneles sirven para abrir en el navegador del PC el chatbot (`http://localhost:8501`)
y Kafka UI (`http://localhost:8080`). Si también se quiere ver la API o Adminer, se añaden
`-L 8000:localhost:8000` y `-L 8081:localhost:8081`.

### 2. Preparar la carpeta (solo la primera vez)

En el servidor el repositorio está clonado en la carpeta `~/docker`:

```bash
cd ~/docker
cp .env.example .env                                # y rellenarlo (claves de Elastic, API_CLAVE, PostgreSQL...)
mkdir -p certs && cp ~/certs/http_ca.crt certs/     # certificado de Elasticsearch
```

Ni `.env` ni `certs/` se suben a git.

### 3. Arrancar, ver el estado y parar

Siempre desde `~/docker` y con el mismo nombre de proyecto (`-p`), para que los
contenedores no se mezclen con los de otras carpetas:

```bash
docker compose -p grupo2-neae-nee up -d --build     # levantar (la primera vez construye las imágenes)
docker compose -p grupo2-neae-nee ps                # ver el estado de cada servicio
docker compose -p grupo2-neae-nee logs -f api       # ver lo que pasa (api, frontend, producer-casos...)
docker compose -p grupo2-neae-nee down              # parar (los datos de PostgreSQL se conservan)
```

`kafka-init` aparece como `Exited (0)`: es normal, crea los topics y termina. La API tarda
unos 2 minutos en cargar los modelos y el frontend no arranca hasta que la API está lista.

### 4. Comprobar que funciona

- API: `http://localhost:8000/docs` (la documentación interactiva). El endpoint de salud es
  `/salud`; `/health` no existe y da 404.
- Chatbot: `http://localhost:8501` (por el túnel).
- Kafka UI: `http://localhost:8080` (por el túnel). Adminer (PostgreSQL): `:8081`.
- Casos nuevos en Kibana: dashboard de casos, en la VM de Kibana.

| Servicio | Qué hace | Puerto |
|---|---|---|
| `api` | API de búsqueda y agente (FastAPI, GPU). | `8000` |
| `frontend` | Página del chatbot (Streamlit). | `8501` |
| `kafka`, `zookeeper`, `kafka-init` | Kafka y sus topics (`neae.eventos`, `neae.errores`, `casos_uso`). | `9092` |
| `postgres` | Base de datos de documentos. | `5432` |
| `consumidor-postgres` | `neae.eventos` → PostgreSQL. | |
| `producer-casos` | qwen inventa casos de aula sin parar → `casos_uso`. | |
| `consumer-casos` | `casos_uso` → `data/casos/casos_simulados.json` + Logstash (Kibana). | |
| `kafka-ui`, `adminer` | Interfaces web de Kafka y PostgreSQL. | `8080`, `8081` |

Fuera del compose quedan Elasticsearch (3 nodos), Logstash y Kibana, en las VMs del clúster
(variables `ES_URL`, `ES_API_KEY_API`, `LOGSTASH_URL`, `LOGSTASH_CASOS_URL` del `.env`);
Ollama, que ya corre en el servidor; y Prefect, que lanza el pipeline desde el venv. La API,
el frontend y el productor de casos usan la red del servidor (`network_mode: host`) porque
Ollama solo escucha en `127.0.0.1:11434`.

## Arranque sin Docker (en un PC)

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
python -m pytest pruebas/test_agente.py pruebas/test_sin_fugas.py -q
```

`pruebas/test_sin_fugas.py` comprueba que ningún dato sale del perímetro (red local y
servidor): configuración, código, centinela de red, registro en ELK sin datos personales
y errores de la API. La parte que pregunta al modelo real es
`python -m pruebas.pruebas_fugas_modelo` (en el servidor, con la API en marcha). Más
detalle en la Prueba S4 de
[`docs/riesgos_y_ia_responsable.md`](docs/riesgos_y_ia_responsable.md).

La evaluación del chatbot está en
[`pruebas/resultados/evaluacion.md`](pruebas/resultados/evaluacion.md).

## Comprobar una instalación nueva

Para quien no ha montado el proyecto. Si todo sale como aquí, la instalación es correcta.

| Paso | Comando | Tiene que salir |
|---|---|---|
| 1. Clonar y configurar | `git clone …` · `cp .env.example .env` y rellenarlo | `.env` con `API_CLAVE`, `ES_*`, `POSTGRES_*` |
| 2. Levantar los servicios | `docker compose up -d` y, al minuto, `docker compose ps` | Todo `Up`; `kafka-init` termina con código 0 |
| 3. Pruebas sin servicios | `python -m pytest pruebas -q` | Todas en verde (las de PostgreSQL se saltan sin `PRUEBAS_POSTGRES`) |
| 4. Pipeline | `python pipeline/flujo_prefect.py --desde limpieza` | `Completed`; `data/reports/calidad_dataset.md` sin avisos |
| 5. Totales del dataset | `head -3 data/reports/calidad_dataset.md` | **2.871 chunks de 128 documentos** (18/12/2026) |
| 6. PostgreSQL al día | `docker compose exec consumidor-postgres python kafka/verificar_postgres.py` | `PostgreSQL: 128 activos · diferencias: 0` |
| 7. Chatbot | `python -m pruebas.evaluar_chatbot agente` | Decisión correcta ≥ 94 %, citas 100 % |

## Resolución de problemas

Los que nos han pasado de verdad, con cómo reconocerlos.

| Síntoma | Causa | Cómo comprobarlo | Solución |
|---|---|---|---|
| El navegador dice `ERR_CONNECTION_REFUSED` en `localhost:8501` | El túnel SSH se ha cerrado | En tu PC, `ss -ltn` no muestra el puerto 8501 | Volver a abrir el túnel (apartado *Entrar al servidor con los túneles*) |
| Un panel de Kibana sale vacío | Logstash parado en `192.168.136.213` | `curl -s localhost:9600` en esa máquina no responde | Arrancar Logstash; ver [`elastic/logstash/README.md`](elastic/logstash/README.md) |
| Kafka termina con código 1 al arrancar y no hay topics | Arranca antes de que Zookeeper esté listo (tarda ~40 s) | `docker compose ps` muestra `kafka` en `Exited (1)` | Ya se reinicia solo (`restart: unless-stopped`); si faltan topics, `docker compose up -d kafka-init` |
| Eventos en `neae.errores` | Mensaje ilegible, datos no válidos o dataset de otra versión | `docker compose exec consumidor-postgres python kafka/reprocesar_errores.py --ver` | Arreglar la causa y lanzarlo sin `--ver` ([`kafka/README.md`](kafka/README.md)) |
| PostgreSQL no coincide con el dataset | Un evento no se publicó (por ejemplo, flow con `--sin-kafka`) | `verificar_postgres.py` da `diferencias: N` | `verificar_postgres.py --reparar` |
| El consumidor manda eventos a `neae.errores` con «el dataset tiene otra versión» | El contenedor lee otra copia del dataset (`~/docker/data/clean`) que la que generó el flow | `git log -1` en las dos copias | `git pull` en `~/docker` y reprocesar los errores |
| `psql: role "neae" does not exist` | El usuario de PostgreSQL es otro en el `.env` | `grep POSTGRES_USER .env` | `docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'` |
| La carga en Elasticsearch da `Connection refused` en un nodo | Ese nodo está caído | `curl` a cada nodo de `ES_URL` | Nada si los demás responden: el cliente los usa. Arrancar el nodo ([`docs/evidencias_stack-elk/demo_caida_nodo.md`](docs/evidencias_stack-elk/demo_caida_nodo.md)) |
| La carga en Elasticsearch falla con `KeyError('neae-chunks')` | `neae-chunks` es un alias y una versión antigua del 06 no lo esperaba | `GET _cat/aliases` muestra `neae-chunks → neae-chunks-v2` | Usar la versión actual de `scripts/06_cargar_elastic.py` |
| Aviso «chunks en euskera sin traducir» | Chunks en euskera sin decisión en `config/euskera_chunks.csv` | `data/reports/calidad_dataset.md` | `python scripts/revisar_euskera.py --traducir`, revisar y relanzar el flow ([`scripts/README.md`](scripts/README.md)) |
| La limpieza falla con un error de tipos de Polars | Polars deduce el tipo de una columna mirando solo las primeras filas | El error nombra la columna (el 2/12 fue `imagen`) | Corregido en `04_limpiar.cargar()` con `infer_schema_length=None`; hacer lo mismo en código nuevo |
| El flow falla cada noche en `03 trocear` con `FileNotFoundError: data/interim/…json` | `conversion.csv` (en git) dice que el documento está convertido, pero su `.json` no se subió | `ls data/interim/*<doc_id>*` no devuelve nada | Ya corregido: el flow avisa «convertidos sin su archivo» y los vuelve a convertir |
| El clon del servidor no ve una rama nueva | No se ha hecho `fetch` desde que se creó | `git branch -r` no la muestra | `git fetch` y `git checkout <rama>` |
| El pipeline se ejecuta dos veces cada noche | Hay dos `flujo_prefect.py --servir` en marcha | `ps -o pid,lstart,args -C python` y buscar `--servir` | Parar uno con `kill <pid>` |
| Una evaluación del chatbot tarda el doble | Otra evaluación o un juez LLM usa la GPU a la vez | `nvidia-smi` y `ps` buscando `evaluar` | Parar la que sobra |

Más problemas de cada parte en [`docs/GUIA_COMPLETA.md`](docs/GUIA_COMPLETA.md) (apartado 17).

## Documentación

Cada carpeta tiene su README con la explicación de lo que hay dentro:

| Tema | README |
|---|---|
| Ingesta de datos, paso a paso | [`scripts/README.md`](scripts/README.md) |
| Kafka y el consumidor de PostgreSQL | [`kafka/README.md`](kafka/README.md) |
| Base de datos PostgreSQL | [`postgres/README.md`](postgres/README.md) |
| API de búsqueda | [`api/README.md`](api/README.md) |
| Chatbot RAG agéntico | [`chatbot/README.md`](chatbot/README.md) |
| Página del chatbot (Streamlit) | [`fronted/README.md`](fronted/README.md) |
| Casos de uso en tiempo real y dashboards | [`casos_uso/README.md`](casos_uso/README.md) |
| Benchmarks de modelos | [`benchmark/README.md`](benchmark/README.md) |
| Clúster de Elasticsearch, Kibana y Logstash | [`elastic/config/README.md`](elastic/config/README.md) |
| Pipelines de Logstash | [`elastic/logstash/README.md`](elastic/logstash/README.md) |
| ILM, plantillas y retención | [`elastic/ilm/README.md`](elastic/ilm/README.md) |

Y en [`docs/`](docs/README.md), los documentos generales:

- [`docs/GUIA_COMPLETA.md`](docs/GUIA_COMPLETA.md): guía funcional de todo el proyecto.
- [`docs/monitorizacion_gpu.md`](docs/monitorizacion_gpu.md): monitorización de la GPU
  con ELK (nvidia-smi + Metricbeat + alertas + dashboard) y runbook por máquina.
- [`docs/diseno_postgresql.md`](docs/diseno_postgresql.md): diseño de PostgreSQL.
- [`docs/riesgos_y_ia_responsable.md`](docs/riesgos_y_ia_responsable.md): riesgos,
  privacidad, seguridad, sesgos y AI Act. Los resultados de las pruebas están en
  [`pruebas/resultados/seguridad_sesgo.md`](pruebas/resultados/seguridad_sesgo.md).
- [`docs/benchmarks.md`](docs/benchmarks.md): los benchmarks explicados para quien no los ha seguido.
- [`docs/estrategia_inferencia.md`](docs/estrategia_inferencia.md): qué modelo corre dónde y cómo.
- [`docs/memoria_mia.md`](docs/memoria_mia.md): memoria del módulo de Modelos de IA.
