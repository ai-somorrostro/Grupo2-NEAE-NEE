# Evidencias de SBD (Prefect, Kafka y PostgreSQL)

Salidas reales del servidor `g2-gpu`, copiadas tal cual en [`logs/`](logs/). Cada fila dice qué
comentario del profesor responde. El planteamiento está en [`docs/plan_mejoras_sbd.md`](../plan_mejoras_sbd.md).

## 18/12/2026 · Cambio del euskera de principio a fin

Un cambio real en el dataset (fase 4) recorre todo el sistema: revisión, limpieza, vectores,
Elasticsearch, Kafka y PostgreSQL.

| Criterio | Evidencia | Archivo |
|---|---|---|
| Polars: el euskera ya no se tira entero | De 16 chunks descartados antes, 7 mixtos se quedan, 7 ya estaban en castellano en el mismo documento y 2 se traducen con qwen en local. La decisión queda revisada a mano en `config/euskera_chunks.csv` | [01_euskera_revision.txt](logs/01_euskera_revision.txt) |
| Polars: informe de calidad por ejecución | 2.871 chunks de 128 documentos, 10,03 % descartado, 2 traducidos, sin avisos | [`data/reports/calidad_dataset.md`](../../data/reports/calidad_dataset.md) |
| Prefect: solo se recalcula lo que cambia | Vectores: 123 documentos reutilizados, 5 calculados (575 chunks, 46 s) | [02_flow_elasticsearch_falla.txt](logs/02_flow_elasticsearch_falla.txt) |
| Prefect: un fallo externo no se pierde | Elasticsearch falla (node-1 caído y el índice convertido en alias): 2 reintentos, `Failed` y los vectores guardados | [02_flow_elasticsearch_falla.txt](logs/02_flow_elasticsearch_falla.txt) |
| Prefect: recuperación | Tras corregir el script, la siguiente ejecución sube los vectores guardados sin recalcular ninguno y termina en `Completed`, con node-1 todavía caído | [03_flow_recuperacion.txt](logs/03_flow_recuperacion.txt) |
| Kafka y PostgreSQL: el consumidor no se queda atrás | `verificar_postgres.py` detecta los 5 documentos anticuados, `--reparar` los publica, cada uno llega a la partición de su `doc_id` y quedan 0 diferencias | [04_postgres_reparar.txt](logs/04_postgres_reparar.txt) |
| PostgreSQL: versiones del documento | Los 5 documentos tienen la versión 1 cerrada a las 10:37 y la versión 2 vigente | [05_postgres_versiones.txt](logs/05_postgres_versiones.txt) |
| Chatbot después del cambio | 48 preguntas: decisión correcta 94 % (ayer 98 %), hechos clave 85 %, documento correcto 93 %, citas 100 %. Los 3 fallos son preguntas que debía dejar sin responder (tricotilomanía, acondroplasia…), con notas del reranker de 0,99. Ninguno de los 9 chunks nuevos o cambiados trata esos temas: es la variación del agente en las preguntas límite, y la evaluación ya incluye los cambios del chatbot que trajo `develop` | [`pruebas/resultados/evaluacion_agente.md`](../../pruebas/resultados/evaluacion_agente.md) (en el servidor) |

## 18/12/2026 · Fallos reales del flow y recuperación

| Criterio | Evidencia | Archivo |
|---|---|---|
| Prefect: un fallo que se repetía cada noche, corregido | El flow fallaba en `03 trocear` porque `conversion.csv` daba por convertidos documentos cuyo archivo no existía. Ahora los detecta y los reconvierte: eran 58 páginas web | [06_flow_archivos_perdidos_y_gpu.txt](logs/06_flow_archivos_perdidos_y_gpu.txt) |
| Prefect: reintento ante un fallo de recursos | La GPU sin memoria libre (chatbot, API y Ollama en marcha): un reintento a los 60 s y `Failed` | [06_flow_archivos_perdidos_y_gpu.txt](logs/06_flow_archivos_perdidos_y_gpu.txt) |
| Prefect y Kafka: recuperación sin repetir trabajo | La ejecución siguiente no vuelve a convertir, publica en Kafka lo pendiente y termina en `Completed`; la de después no tiene nada que hacer | [07_flow_recuperacion_kafka.txt](logs/07_flow_recuperacion_kafka.txt) |

## 18/12/2026 · Kafka con varios consumidores en el servidor

| Criterio | Evidencia | Archivo |
|---|---|---|
| Kafka: escalar consumidores | `--scale consumidor-postgres=4`: las particiones 0, 1 y 2 van a tres consumidores distintos y el cuarto queda en espera | [08_kafka_varios_consumidores.txt](logs/08_kafka_varios_consumidores.txt) |
| Kafka: sin pérdidas | `LAG 0` en las tres particiones antes, durante y después | [08_kafka_varios_consumidores.txt](logs/08_kafka_varios_consumidores.txt) |
| Kafka: fallo encontrado y corregido | Al parar un consumidor su partición tardaba 45 s en pasar a otro: no atendía `SIGTERM` y no hacía `close()`. Corregido: ahora pasa a otro en ~8 s, con `LAG 0` | [08_kafka_varios_consumidores.txt](logs/08_kafka_varios_consumidores.txt) |

## PostgreSQL con volumen

Con 128 documentos PostgreSQL lee las tablas enteras y los índices no se notan. Con datos
sintéticos (la distribución de los 128 reales, texto recortado a 1.500 caracteres) se ve para qué
sirve cada uno. Detalle completo en [`pruebas/resultados/postgres_volumen.md`](../../pruebas/resultados/postgres_volumen.md).

| Consulta | 10.000 sin / con índice | 100.000 sin / con índice |
|---|---|---|
| Versión vigente de un documento (el consumidor, en cada evento) | 2,71 / 0,03 ms | 95,33 / 0,03 ms |
| Documento por checksum | 2,62 / 0,02 ms | 50,66 / 0,02 ms |
| Búsqueda de texto completo (índice GIN) | 819 / 46 ms | 5.936 / 456 ms |
| Documentos borrados | 2,88 / 0,33 ms | 54,02 / 4,96 ms |
| Cuánto material hay de cada dificultad (recorre todo) | 8,20 / 7,42 ms | 108,76 / 87,61 ms |
| Guardar un documento, fila a fila como el consumidor | 0,76 / 1,03 ms | 0,81 / 1,06 ms |

- **Las búsquedas de un documento** (lo que hace el consumidor) pasan de crecer con la tabla a
  tardar lo mismo con 100 o con 100.000 documentos. Sin el índice de versiones, cada evento
  tardaría 95 ms con 100.000 documentos.
- **Los informes que agrupan todo el corpus** (consultas 1, 2, 3, 6, 7, 10 y 11) no mejoran: tienen
  que leer todas las filas y un índice no lo evita. Si crecieran mucho, la solución sería una vista
  materializada, no otro índice.
- **Los índices cuestan unos 0,25 ms por documento guardado** (1,06 frente a 0,81 ms): con un corpus
  que cambia unos pocos documentos por noche es despreciable.
- **Tres índices no los usa ninguna consulta**: `idx_documento_fuente_estado`, `idx_documento_licencia`
  e `idx_doc_etapa_etapa`. Se quedan porque son las claves ajenas hacia `fuente`, `licencia` y
  `etapa_educativa`: sin ellos, borrar o cambiar una fila de esas tablas obliga a recorrer `documento`
  entero para comprobar que nadie la usa. Y sirven a las consultas por fuente, licencia o etapa
  que hará el panel cuando el catálogo esté revisado.
