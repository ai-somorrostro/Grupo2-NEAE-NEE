# Documentación del proyecto

Este directorio reúne la documentación técnica y las evidencias que se pueden
revisar junto al código.

## Documentos

| Documento | Contenido |
| --- | --- |
| [`GUIA_COMPLETA.md`](./GUIA_COMPLETA.md) | Guía funcional de todas las piezas del proyecto, del dato a la respuesta. |
| [`monitorizacion_gpu.md`](./monitorizacion_gpu.md) | Monitorización de la GPU con ELK: recolección, alertas, dashboard y runbook por máquina. |
| [`diseno_postgresql.md`](./diseno_postgresql.md) | Modelo relacional, decisiones de diseño, carga desde Kafka y consultas de seguimiento. |
| [`riesgos_y_ia_responsable.md`](./riesgos_y_ia_responsable.md) | Matriz de riesgos, RGPD, AI Act, seguridad, sesgos y evidencias de cada medida. |
| [`preguntas_sesgo.json`](./preguntas_sesgo.json) | Batería de 10 parejas contrafactuales para evaluar sesgo de género. |
| [`memoria_mia.md`](./memoria_mia.md) | Memoria MIA (5 páginas): problema, diseño, evaluación, riesgos e IA responsable. |
| [`benchmarks.md`](./benchmarks.md) | Benchmarks explicados: qué modelos se probaron, resultados y por qué se eligieron. |
| [`estrategia_inferencia.md`](./estrategia_inferencia.md) | Estrategia de inferencia local en las dos fases: qué modelo corre dónde, precisión, lotes y presupuesto de GPU. |
| [`evidencias_stack-elk/evidencias.md`](./evidencias_stack-elk/evidencias.md) | Capturas del clúster ELK: nodos, prueba de caída de un nodo y API keys. |
| [`../elastic/consultas.md`](../elastic/consultas.md) | Todas las consultas a Elasticsearch del proyecto, listas para Dev Tools. |
| [`defensa_bda.md`](./defensa_bda.md) | Guía de la defensa de BDA: qué enseñar de cada criterio de la rúbrica, con todos los comandos y la prueba de caída de nodos. |
| [`../elastic/config/README.md`](../elastic/config/README.md) | Configuración de los 3 nodos, Kibana y Logstash, y la prueba de caída de nodo. |
| [`../elastic/ilm/README.md`](../elastic/ilm/README.md) | Políticas ILM, index templates, alias, data stream e índices históricos. |
| [`../elastic/logstash/README.md`](../elastic/logstash/README.md) | Los tres pipelines de Logstash: entradas, filtros (grok) y salidas. |
| [`../api/README.md`](../api/README.md) | API FastAPI de recuperación y filtros. |
| [`../scripts/README.md`](../scripts/README.md) | Ingesta: scraping, conversión, imágenes, troceo, limpieza, embeddings y carga, paso a paso. |
| [`../chatbot/README.md`](../chatbot/README.md) | Chatbot RAG agéntico: recorrido de una pregunta, módulos, configuración y pruebas. |
| [`../fronted/README.md`](../fronted/README.md) | Página del chatbot en Streamlit: cómo se arranca y cómo está pensada. |
| [`../kafka/README.md`](../kafka/README.md) | Eventos de documentos en Kafka y el consumidor que los guarda en PostgreSQL. |
| [`../postgres/README.md`](../postgres/README.md) | Cómo se crea y se consulta la base de datos PostgreSQL. |
| [`../benchmark/README.md`](../benchmark/README.md) | Metodología y resultados de los benchmarks. |
| [`../casos_uso/README.md`](../casos_uso/README.md) | Casos de aula en tiempo real: Kafka, Prefect, Logstash y dashboards. |
| [`../pruebas/resultados/evaluacion.md`](../pruebas/resultados/evaluacion.md) | Evaluación final del chatbot. |

## Mapa de evidencias

### BDA · Big Data y analítica

- Pipeline por fases en `scripts/` y `pipeline/flujo_prefect.py`.
- Mensajería Kafka → PostgreSQL en `kafka/`.
- Carga incremental en Elasticsearch con `scripts/06_cargar_elastic.py`.
- Pipelines de Logstash en `elastic/logstash/`.
- Dashboards y alertas en `Dashboards_ELK/` y `elastic/kibana/`.
- ILM, index templates y retención en `elastic/ilm/` y `elastic/index_templates/`.

### MIA · Modelos de IA

- Benchmark de embeddings, reranker, visión y respuestas en `benchmark/`.
- Chatbot RAG en `chatbot/`, con agente de herramientas (`chatbot/agente.py`).
- Memoria del módulo en `docs/memoria_mia.md`.
- Evaluación final en `pruebas/resultados/evaluacion.md`.
- Riesgos, sesgos, RGPD y AI Act en `docs/riesgos_y_ia_responsable.md`.
- Banco de pruebas de sesgo en `docs/preguntas_sesgo.json`.

### SBD · Sistemas de bases de datos

- Esquema PostgreSQL en `postgres/init/01_esquema.sql`.
- Consultas de seguimiento en `postgres/consultas.sql`.
- Diseño y justificación en `docs/diseno_postgresql.md`.
- Consumidor idempotente en `kafka/consumidor_postgres.py`.

### PIA · Proyecto de inteligencia artificial

- API de recuperación en `api/`.
- Frontend Streamlit en `fronted/`.
- Orquestación del asistente en `chatbot/asistente.py`.
- Casos de uso y dashboards en `casos_uso/` y `Dashboards_ELK/`.

### Competencias transversales

- README raíz con arranque y estructura.
- Documentación técnica en `docs/`.
- Pruebas de API en `api/test_api.py`.
- Configuración reproducible con `.env.example` y Docker Compose.
- Histórico de ramas y pull requests en GitHub.
