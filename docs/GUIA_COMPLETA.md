# Guía funcional del proyecto DataMind

Esta guía explica, de forma sencilla, qué hace cada pieza del proyecto y cómo se
usa en conjunto. Está pensada para que cualquier persona pueda entender el sistema
sin tener que leer todo el código.

## 1. Qué es DataMind

DataMind es un asistente de consulta documental para profesorado y equipos de
orientación educativa. Responde preguntas sobre Necesidades Específicas de Apoyo
Educativo (NEAE) y Necesidades Educativas Especiales (NEE) usando únicamente
documentos del corpus del proyecto.

No inventa diagnósticos ni recomendaciones médicas. Busca fragmentos en las guías,
los ordena por relevancia y redacta una respuesta citando las fuentes. Si no hay
suficiente evidencia, se abstiene.

## 2. Arquitectura general

```text
Documentos y web
      │
      ▼
Preparación de datos
(scraping, conversión, traducción, troceo, limpieza)
      │
      ├── Kafka ──▶ PostgreSQL
      │              (trazabilidad y consultas SQL)
      │
      └── Embeddings ──▶ Elasticsearch
                           (neae-chunks-v2)

Pregunta del docente
      │
      ▼
Frontend Streamlit
      │
      ▼
API FastAPI
      │
      ├── Embedding de la pregunta
      ├── búsqueda kNN en Elasticsearch
      ├── reranker
      └── LLM local vía Ollama
      │
      ▼
Respuesta con fuentes citadas
```

## 3. Flujo de preparación de datos

El flujo se orquesta con Prefect en `pipeline/flujo_prefect.py`. Cada fase tiene
una tarea y se puede ejecutar por separado.

| Fase | Script | Qué hace |
| --- | --- | --- |
| 00 | `scripts/00_scraping_inklusiogunea.py` | Descarga contenido público de Inklusiogunea respetando `robots.txt`. |
| 01 | `scripts/01_inventario.py` | Clasifica los archivos de `data/raw`, detecta duplicados y decide qué entra. |
| 02 | `scripts/02_convertir.py` | Convierte PDFs y documentos a Markdown con Docling, OCR y VLM local. |
| 02b | `scripts/02b_clasificar_imagenes.py` | Decide qué imágenes merece la pena extraer. |
| 02c | `scripts/02c_extraer_imagenes.py` | Extrae texto de imágenes con `qwen3.5` local. |
| 02d | `scripts/02d_traducir_euskera.py` | Traduce documentos en euskera y aplica correcciones manuales. |
| 03 | `scripts/03_trocear.py` | Divide los documentos en chunks con sentido usando HybridChunker. |
| 04 | `scripts/04_limpiar.py` | Limpia y deduplica; traduce los chunks sueltos en euskera (o los quita si ya están en castellano) y escribe el informe de calidad. |
| 05 | `scripts/05_embeddings.py` | Genera vectores de 1024 dimensiones con `pplx-embed-context-v1-0.6b`. |
| 06 | `scripts/06_cargar_elastic.py` | Carga los chunks y sus vectores en el índice `neae-chunks-v2`. |
| 07 | `kafka/productor_eventos.py` | Publica eventos de documentos nuevos, modificados o borrados. |

### Qué genera cada fase

- `data/raw/`: documentos originales.
- `data/interim/`: Markdown y JSON intermedios.
- `data/chunks/chunks.json`: chunks antes de limpiar.
- `data/clean/chunks_limpios.json`: dataset limpio.
- `data/vectors/chunks_vectores.jsonl`: chunks con sus embeddings.
- `data/reports/`: inventario, conversión, limpieza, ejecuciones y resúmenes.
- `data/casos/casos_simulados.json`: casos de aula generados o recibidos.

### Ejecución

Una ejecución completa:

```bash
python pipeline/flujo_prefect.py
```

Ejemplos útiles:

```bash
python pipeline/flujo_prefect.py --desde trocear
python pipeline/flujo_prefect.py --doc 47576d905d1c
python pipeline/flujo_prefect.py --servir
python pipeline/flujo_prefect.py --sin-kafka
python pipeline/flujo_prefect.py --sin-elastic
```

Prefect vuelve a lanzar las tareas que fallan y deja un registro en
`data/reports/ejecuciones_pipeline.csv`.

## 4. PostgreSQL y Kafka

### PostgreSQL

PostgreSQL guarda una copia estructurada de cada documento: texto completo,
título, URL, etiquetas, estado y la ejecución que lo procesó. No guarda los
vectores; esos viven en Elasticsearch.

Tablas principales:

- `documento`: documento del corpus.
- `fuente`: origen del documento.
- `licencia`: licencia de uso.
- `etapa_educativa`: etapa educativa.
- `dificultad`: necesidad educativa.
- `documento_dificultad`: relación N:M entre documentos y necesidades.
- `ejecucion`: cada pasada del pipeline.

El esquema está en `postgres/init/01_esquema.sql` y las consultas de seguimiento
en `postgres/consultas.sql`.

### Kafka

Kafka desacopla el pipeline de PostgreSQL:

1. Prefect publica un evento por documento en `neae.eventos`.
2. Cada evento lleva `doc_id`, `checksum`, ejecución y fecha.
3. `kafka/consumidor_postgres.py` lee el evento, actualiza PostgreSQL y confirma
   el offset solo cuando termina.
4. Los errores irrecuperables van a `neae.errores`.

La escritura es idempotente: procesar dos veces el mismo evento no duplica datos.
El diseño completo está en `docs/diseno_postgresql.md`.

## 5. Elasticsearch

### Índice principal: `neae-chunks-v2`

Cada documento del corpus se divide en chunks. Cada chunk se guarda con:

- texto y texto de contexto;
- título, URL, organismo y tipo de documento;
- necesidad educativa y si es sensible;
- número de páginas y secciones;
- modelo, dimensiones, huella y vector de embedding.

El mapping está en `elastic/indice_neae_chunks.json`. El vector usa 1024
dimensiones y similitud coseno.

### Carga incremental

`scripts/06_cargar_elastic.py` compara la huella de cada chunk con la que ya está
en Elasticsearch:

- si el chunk es nuevo, lo indexa;
- si cambió, lo actualiza;
- si desapareció, lo borra del índice.

Así se puede ejecutar el pipeline sin recalcular ni reindexar todo.

### Casos y consultas

- Los casos de aula se envían por Kafka y Logstash al índice `neae-casos-g2`.
- Las consultas del chatbot se envían a Logstash y terminan en el data stream
  `neae-consultas-activo`.
- Los logs de scraping se envían a `scraping-neae-*`.

## 6. ILM, templates y retención

Las políticas ILM están versionadas en `elastic/ilm/` y los templates en
`elastic/index_templates/`.

| Elemento | Nombre | Estado |
| --- | --- | --- |
| Política de consultas | `politica-consultas-chatbot-g2` | Aplicada al data stream `neae-consultas-activo`. |
| Política de scraping | `politica-scraping-neae-g2` | Aplicada al alias `scraping-neae`. |
| Template de consultas | `plantilla-consultas-chatbot-g2` | Vinculado al data stream. |
| Template de scraping | `plantilla-scraping-neae-g2` | Vinculado a `scraping-neae-*`. |
| Template de casos | `plantilla-casos-neae-g2` | Vinculado a `neae-casos-g2`; versionado en `elastic/index_templates/plantilla-casos-neae-g2.json`. Cómo aplicar las plantillas: `elastic/index_templates/README.md`. |

Ambas políticas hacen:

- rollover: consultas a los 7 días o 10 GB y scraping cada día (`max_age: 1d`);
- warm a los 7 días con force merge y solo lectura;
- cold a los 30 días;
- borrado a los 90 días.

### Índices históricos

Antes de crear la política, Logstash escribía índices diarios sin ILM ni alias:

- `scraping-neae-2026.12.04`
- `scraping-neae-2026.12.07`
- `scraping-neae-2026.12.08`
- `scraping-neae-2026.12.09`
- `scraping-neae-2026.12.10`
- `scraping-neae-2026.12.11`
- `scraping-neae-2026.12.13` y `scraping-neae-2026.12.15` (0 documentos: Elasticsearch rechazó
  los eventos porque Logstash aún tenía el filtro antiguo; explicación en `elastic/ilm/README.md`)
- `scraping-neae-2026.12.17` (histórico de la prueba anterior)

Se conservan como histórico. No están gestionados por la política nueva y no se
borraron. El data view `scraping-neae-*` los sigue mostrando.

Los logs nuevos van al alias `scraping-neae`. Su índice inicial se crea con date math
(`<scraping-neae-{now/d}-000001>`), así que cada rollover diario lleva la fecha del día:
`scraping-neae-2026.12.18-000001`, `scraping-neae-2026.12.19-000002`... Los antiguos
`scraping-neae-000001` a `-000003` y `scraping-neae-2026.12.17-000001` quedan en el alias como
histórico de solo lectura.

La explicación completa está en `elastic/ilm/README.md`.

## 7. API de búsqueda

La API está en `api/` y se arranca con:

```bash
uvicorn main:crear_app --factory --app-dir api --host 0.0.0.0 --port 8000
```

### Endpoints

| Método | Ruta | Clave | Función |
| --- | --- | --- | --- |
| GET | `/salud` | No | Estado, índice y número de chunks. |
| POST | `/buscar` | `X-API-Key` | Busca fragmentos para una pregunta. |
| GET | `/necesidades` | `X-API-Key` | Lista necesidades disponibles y número de chunks. |
| GET | `/docs` | No | Documentación interactiva de FastAPI. |

La búsqueda hace:

1. embedding de la pregunta con `pplx-embed-context-v1-0.6b`;
2. kNN en Elasticsearch para obtener candidatos;
3. reranking con `Qwen3-Reranker-0.6B`;
4. devolución de los mejores fragmentos y `hay_respuesta` según el umbral 0.988.

Los detalles están en `api/README.md`.

## 8. Chatbot

`chatbot/asistente.py` une todas las piezas:

1. recibe la pregunta;
2. si hay historial, la reformula para entender seguimientos;
3. llama a la API;
4. si la API falla y el fallback local está activo, busca en el JSON local;
5. si no hay respuesta suficiente, se abstiene;
6. si hay respuesta, genera el texto con el LLM local;
7. devuelve respuesta, fuentes, tiempos y si hubo abstención.

### Modelos actuales

| Pieza | Modelo |
| --- | --- |
| Embedding | `perplexity-ai/pplx-embed-context-v1-0.6b` |
| Reranker | `Qwen/Qwen3-Reranker-0.6B` |
| LLM | `qwen3.5:9b` vía Ollama |
| Visión | `qwen3.5` y `Cloudflare/clef-flash` |

### Registro en ELK

`chatbot/registro_elastic.py` envía la consulta a Logstash en segundo plano. Si
Logstash no está disponible, el chat sigue funcionando. El registro se activa con
`REGISTRO_ELASTIC=1`.

## 9. Frontend

El frontend activo está en `fronted/` y se ejecuta con:

```bash
cd fronted
streamlit run app.py
```

Permite:

- escribir preguntas y ver respuestas con citas;
- filtrar por necesidad educativa;
- guardar y recuperar conversaciones;
- descargar conversaciones en Markdown;
- cambiar entre modo claro y oscuro;
- enviar un caso de aula al topic `casos_uso`;
- ver el estado de la API y del índice.

La versión antigua está en `frontend/` y se conserva por compatibilidad.

## 10. Dashboards

El fichero `Dashboards_ELK/neae-casos-consultas.ndjson` contiene una exportación
real de Kibana con:

- data views `neae-casos-g2` y `neae-consultas-activo`;
- búsquedas `Casos simulados` y `Casos reales`;
- dashboards `NEAE · Casos` y `NEAE - Consultas`.

Para importarlo:

1. Kibana → Stack Management → Saved Objects → Import.
2. Seleccionar el NDJSON.
3. Abrir el dashboard y ajustar el rango de fechas.

`Dashboards_ELK/dashboards_g2.ndjson` contiene los dashboards de infraestructura,
scraping y monitorización.

Para cubrir el apartado de Kibana del reto, a esos dashboards se les añadieron
paneles debajo de los que ya había (los originales no cambian):

| Dashboard | Paneles añadidos |
|---|---|
| `NEAE · Casos` | Casos por necesidad (simulados y de docentes), cobertura necesidad × etapa, casos nuevos por día y casos por etapa. |
| `NEAE - Consultas` | Preguntas más frecuentes, a qué hora se usa el chatbot, tiempo de respuesta por día (media y percentil 95), en qué se va el tiempo, nota del reranker, guías más citadas y herramientas del agente. |
| `Monitorizacion Infraestructura G2` | Tráfico de red saliente por nodo (junto al entrante, es el ancho de banda) y tabla con el estado de cada nodo. |
| `Actividad Scraping Inklusiogunea G2` | Lo que acaba en el índice del chatbot (`neae-chunks-v2`): fragmentos, documentos por necesidad, tipo, organismo y público, y tamaño de los fragmentos. |

La data view de `neae-consultas-activo` usa el subcampo `pregunta.keyword` para agrupar
las preguntas más frecuentes; `pregunta` es de tipo `text` y no se puede agrupar
directamente. No depende de un campo calculado en Kibana. Hay una data view nueva para
`neae-chunks-v2` que oculta el campo `embedding`. Se importan los dos NDJSON con
**Overwrite** marcado.

`Dashboards_ELK/monitorizacion-gpu.ndjson` contiene el dashboard **«Monitorización GPU ·
g2-gpu (A800)»** de la [monitorización de la GPU](monitorizacion_gpu.md): 4 objetos —
copias de `metricbeat-*` y `neae-consultas-activo`, la data view nueva `alertas-reto1`
(sin *time field*, con runtime fields que unen los campos en inglés de las reglas
antiguas y los españoles de las nuevas) y el dashboard con uso, VRAM (semáforo con
umbral al 90 %), temperatura, consumo, procesos de la GPU, peticiones del chatbot y una
tabla de alertas recientes. Se importa igual que los demás: si `metricbeat-*` o
`neae-consultas-activo` ya existen, marcar **Overwrite**.

### Alertas

En Kibana ya estaban las reglas de RAM y CPU por encima del 85 %. Las demás se crean con
`elastic/kibana/crear_alertas.py`, que pide el usuario y la contraseña de Kibana:

```bash
python elastic/kibana/crear_alertas.py
```

| Regla | Qué vigila |
|---|---|
| `Alerta disco > 85%` | Disco más lleno de cada nodo (`system.filesystem.used.pct`). |
| `Metricbeat sin datos (5 min)` | Que no llegue nada a `metricbeat-*`: se ha caído una VM o el beat. |
| `Muchas consultas sin respuesta` | Más de 5 abstenciones del chatbot en la última hora. |
| `Alerta VRAM > 90%` | VRAM de la A800 por encima de 36864 MiB (`http.gpu_metricas.vram_usada_mb`). |
| `Alerta GPU > 85°C` | Temperatura de la A800 (`http.gpu_metricas.temperatura_c`). |

La monitorización de la GPU (recolección en `g2-gpu`, por qué va hacia ELK y runbook por
máquina) está explicada en [`monitorizacion_gpu.md`](monitorizacion_gpu.md).

Con la licencia Basic se avisa por dos conectores gratuitos: **Index** (`alertas-reto1`,
guarda un documento por alerta en el índice `alertas-reto1`) y **Server log**
(`log-servidor-reto1`, escribe la alerta en el log de Kibana). El script se puede
lanzar más de una vez: si la regla ya existe, la actualiza.

### Metricbeat e instalación del stack

Metricbeat recoge CPU, memoria, disco (`diskio`) y sistemas de ficheros (`filesystem`) de
cada máquina y los envía a `metricbeat-*`; las reglas de RAM, CPU y disco dependen de esos
datos. La configuración de ejemplo y los pasos de instalación/verificación están en
[`elastic/metricbeat/README.md`](../elastic/metricbeat/README.md) y
[`elastic/config/README.md`](../elastic/config/README.md).

## 11. Casos de uso

El flujo de casos está en `casos_uso/`:

```text
producer_casos.py → Kafka (casos_uso) → consumer_casos.py
        → data/casos/casos_simulados.json → Logstash → neae-casos-g2
```

Los casos se generan con `qwen` a partir de los documentos limpios y se validan
antes de guardarlos. También se pueden enviar casos reales desde el frontend,
marcados como `simulado: false`.

La guía completa está en `casos_uso/README.md`.

## 12. Benchmarks y evaluación

Los benchmarks están en `benchmark/` y comparan:

- embeddings;
- rerankers;
- modelos de visión;
- modelos de respuesta.

Resultados principales:

- Embedding ganador: `pplx-context-0.6b`, con `nDCG@10 = 0.68`.
- Reranker ganador: `qwen3-reranker-0.6b`, con umbral `0.988`.
- LLM operativo: `qwen3.5:9b`, con buen equilibrio entre calidad, citas y tiempo.

La evaluación final del chatbot está en `pruebas/resultados/evaluacion.md`:

| Grupo | Preguntas | Decisión correcta |
| --- | --- | --- |
| Herramientas y citas | 10 | 100 % |
| Temas sensibles | 5 | 100 % |
| Abstención | 25 | 96 % |
| Preguntas ambiguas | 8 | 100 % |
| **Total** | **48** | **98 %** |

## 13. Seguridad, privacidad y riesgos

El documento principal es `docs/riesgos_y_ia_responsable.md`. Cubre:

- matriz de riesgos P × I;
- RGPD y LOPDGDD;
- AI Act;
- seguridad de API keys y HTTPS;
- riesgos de sesgo;
- pruebas S1–S3;
- banco de preguntas de sesgo en `docs/preguntas_sesgo.json`.

Puntos importantes:

- `.env` no se sube al repositorio.
- Las API keys van en variables de entorno.
- Elasticsearch se usa por HTTPS con certificado.
- El registro de consultas tiene retención de 90 días mediante ILM.
- Los datos de menores no deben introducirse en el chat.
- Antes de registrar una consulta se quitan los datos personales con
  `chatbot/anonimizar.py`, y la interfaz avisa de que no se escriban datos del alumnado.

## 14. Estructura del repositorio

```text
api/                 API FastAPI
benchmark/           Comparativas de modelos
casos_uso/           Kafka, Prefect y casos de aula
chatbot/             Orquestación RAG
config/              Diccionarios y etiquetas
Dashboards_ELK/      Exportaciones de Kibana
data/                Datos de entrada, intermedios y resultados
docs/                Documentación técnica y funcional
elastic/             Mappings, Logstash, ILM, templates y Metricbeat
fronted/             Frontend Streamlit activo
frontend/            Frontend anterior
kafka/               Productor y consumidor de eventos
notebooks/           Notebook de limpieza
pipeline/            Flujo de Prefect
postgres/            Esquema y consultas SQL
pruebas/             Evaluación del chatbot
scripts/             Fases del pipeline
```

## 15. Arranque rápido

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
docker compose up -d
python pipeline/flujo_prefect.py
uvicorn main:crear_app --factory --app-dir api --host 0.0.0.0 --port 8000
cd fronted
streamlit run app.py
```

## 16. Comprobaciones

```bash
pytest api/test_api.py -q
```

Validar JSON:

```powershell
Get-Content -Raw elastic/ilm/politica-scraping-neae-g2.json | ConvertFrom-Json
```

Comprobar ILM en Kibana:

```json
GET _ilm/policy/politica-scraping-neae-g2
GET _cat/aliases/scraping-neae?v
GET scraping-neae-*/_ilm/explain?only_managed=true
GET _data_stream/neae-consultas-activo
```

## 17. Problemas habituales

| Problema | Causa probable | Solución |
| --- | --- | --- |
| La API no arranca | Falta `API_CLAVE` | Rellenar `.env`. |
| Elasticsearch devuelve error TLS | Falta el certificado | Copiar `http_ca.crt` a `certs/`. |
| El chatbot no responde | Ollama no está disponible | Arrancar Ollama o el túnel SSH. |
| Kafka no conecta | Contenedor parado | `docker compose up -d`. |
| PostgreSQL no arranca | Falta `POSTGRES_PASSWORD` | Rellenar `.env`. |
| Logstash no escribe | Pipeline o alias mal configurado | Revisar `elastic/logstash/` y `elastic/ilm/README.md`. |
| Faltan dashboards | No se importó el NDJSON | Importar `Dashboards_ELK/neae-casos-consultas.ndjson` (y `monitorizacion-gpu.ndjson` para la GPU). |
| No llegan métricas de GPU | gpu-estado o metricbeat-gpu parados en `g2-gpu` | Ver troubleshooting de [`monitorizacion_gpu.md`](monitorizacion_gpu.md). |

## 18. Dónde está cada evidencia

| Área | Evidencia |
| --- | --- |
| BDA | `scripts/`, `pipeline/`, `kafka/`, `elastic/`, `Dashboards_ELK/` |
| MIA | `benchmark/`, `chatbot/`, `docs/riesgos_y_ia_responsable.md`, `docs/preguntas_sesgo.json` |
| SBD | `postgres/`, `docs/diseno_postgresql.md` |
| PIA | `api/`, `fronted/`, `chatbot/`, `casos_uso/` |
| Evaluación | `pruebas/resultados/evaluacion.md` |
| ILM | `elastic/ilm/` y `elastic/index_templates/` |
| Documentación | `README.md`, `docs/README.md` y esta guía |
