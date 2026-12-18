# Memoria SBD · Pipeline de datos del asistente para docentes con alumnado NEAE/NEE

**DataMind · Grupo 2** · Módulo Sistemas de Big Data · diciembre 2026

Responde a los comentarios del profesor sobre el pipeline. El detalle de cada punto está en
[`docs/plan_mejoras_sbd.md`](plan_mejoras_sbd.md), y las pruebas, con las salidas reales del
servidor, en [`docs/evidencias_sbd/evidencias.md`](evidencias_sbd/evidencias.md).

## 1. Problema y análisis de decisiones

**Problema.** El chatbot responde solo con lo que dicen 128 guías oficiales (Gobierno Vasco,
Inklusiogunea, asociaciones). Esas guías llegan en PDF, Word, imágenes y páginas web, algunas en
euskera, y la web cambia. El pipeline tiene que convertirlas en fragmentos limpios y buscables, y
mantenerlos al día **sin perder la historia** ni dejar en el índice una versión obsoleta. Además,
todo tiene que recuperarse solo de los fallos, porque se ejecuta cada noche sin nadie delante.

**Datos reales** (18/12/2026):

| Característica | Dato | Decisión |
|---|---|---|
| Volumen | 160 archivos, 131 incluidos, 128 con texto · 3.191 chunks troceados, **2.871** tras limpiar | Conversión y vectores incrementales; troceo y limpieza completos en cada ejecución |
| Formato | 69 PDF, 58 páginas web, 24 imágenes, 8 Word | Docling, con OCR o modelo de visión cuando hace falta |
| Frecuencia de cambio | La web cambia poco | Scraping cada 7 días y pipeline cada noche |
| Idioma | Castellano, con documentos y formularios en euskera | Traducción local, revisada por una persona |
| Sensibilidad | Salud mental, desprotección, menores | Todo en local y campo `sensible` |

| Decisión | Alternativa descartada | Motivo |
|---|---|---|
| Histórico en PostgreSQL y solo lo vigente en Elasticsearch | Versiones en el índice con un filtro | El RAG no puede recuperar una versión obsoleta porque no está en el índice: no depende de acordarse de un filtro |
| Kafka entre el pipeline y PostgreSQL | Escribir directamente desde el flow | Si PostgreSQL cae, los eventos esperan en Kafka; el flow no se bloquea ni pierde nada |
| Prefect con reintentos por tarea | Un script con cron | Cada paso externo (web, GPU, Elasticsearch, Kafka) tiene sus reintentos, y la ejecución siguiente sigue donde se quedó |
| Polars | pandas | Más rápido y con tipos estrictos, que detectan los errores de datos al cargar |
| Identidad estable = ruta de origen | Cambiar el `doc_id` | El `doc_id` (hash del archivo) lo usan los `chunk_id`, el índice y los benchmarks |

## 2. Diseño del pipeline

```
data/raw ─► 00 scraping (cada 7 días) ─► 01 inventario ─► 02 conversión (Docling / visión)
  ─► 03 troceo ─► 04 limpieza (Polars) ─► 05 vectores ─► 06 Elasticsearch (solo lo vigente)
  ─► 07 Kafka neae.eventos (3 particiones, clave doc_id)
        ─► consumidores neae-postgres ─► PostgreSQL (documento + versiones + catálogos)
        └─► neae.errores (cola de errores) ─► reprocesar_errores.py
```

**Versionado.** Cada cambio de un documento abre una versión en `documento_version` y cierra la
anterior (`vigente_hasta`). La base de datos garantiza que solo hay una vigente por documento, con un
índice único parcial. Las etiquetas (necesidad, sensible, etapas, licencia) entran en el `checksum`:
corregirlas también genera un evento.

**Recuperación.**

| Qué falla | Qué hace el sistema |
|---|---|
| La web, la GPU, Elasticsearch o Kafka | Prefect reintenta (de 1 a 3 veces, según la tarea); si no se recupera, el flow queda en `Failed` y la ejecución siguiente sigue donde se quedó |
| PostgreSQL | El consumidor no confirma el mensaje y lo repite hasta que vuelve |
| Un evento que no se puede guardar | Va a `neae.errores` con su motivo y el consumidor sigue con el siguiente |
| PostgreSQL y el dataset no coinciden | `verificar_postgres.py` lo detecta y `--reparar` publica lo que falta |
| Kafka se recrea | Los mensajes sobreviven en un volumen; los servicios se reinician solos |

**Extensibilidad.** Una fuente nueva es una carpeta en `data/raw` y una fila en
`config/etiquetas.csv`: los pasos 01-07 no cambian. Los formatos están en un solo sitio. La guía,
con ejemplos de fuente, formato y campo, está en [`scripts/README.md`](../scripts/README.md).

## 3. Procesamiento con Polars

**Descartes justificados.** Se descartan 320 de 3.191 chunks (**10,03 %**), cada uno con su motivo
y su `doc_id` en `data/reports/chunks_descartados.json`:

| Motivo | Chunks | Por qué |
|---|---|---|
| Vacío | 81 | No tiene texto |
| Duplicado | 77 | Ya está en otro chunk |
| Bibliografía | 73 | Se parece a muchas preguntas y no responde ninguna |
| Índice | 49 | Títulos y números de página |
| Imagen ya en el texto | 16 | Repite lo que dice el documento |
| Créditos | 11 | ISBN y depósito legal |
| Ya en castellano | 7 | Formulario en euskera con su versión en castellano al lado |
| Muy corto | 6 | Restos sin palabras |

**Euskera.** Antes se descartaba cualquier chunk con más euskera que castellano, incluida la parte
en castellano. Ahora cada chunk lleva `idioma` (`es`, `eu`, `mixto`). De los 16 que se perdían,
**7 mixtos se quedan**, 7 se quitan porque su contenido ya está en castellano en el mismo documento,
y **2 se traducen con qwen en local**. Una persona revisa la decisión en
`config/euskera_chunks.csv`, y el flow avisa si queda alguno sin decidir.

**Informe de calidad.** Cada ejecución escribe `data/reports/calidad_dataset.md`: totales, descartes
por motivo, idiomas y avisos si algo cambia más de lo normal (más de un 10 % menos de chunks, o un
motivo de descarte que se triplica). También aparece como artefacto en Prefect.

## 4. Resultados

Todas las pruebas son del 18/12/2026, en el servidor y con los servicios reales.

**Prefect.** Las evidencias salieron de fallos reales:

| Fallo | Qué pasó | Log |
|---|---|---|
| Elasticsearch: índice convertido en alias y un nodo caído | 2 reintentos y `Failed`, con los vectores guardados; la ejecución siguiente los sube sin recalcular y termina en `Completed` | 02 y 03 |
| Archivos perdidos: el flow fallaba **cada noche** | `conversion.csv` daba por convertidos documentos sin su archivo. Corregido: ahora los detecta y reconvierte las 58 páginas | 06 |
| GPU sin memoria (chatbot y Ollama cargados) | Un reintento a los 60 s y `Failed` | 06 |
| Recuperación | La ejecución siguiente no repite la conversión, publica en Kafka lo pendiente y termina en `Completed`; la de después no tiene nada que hacer | 07 |

**Kafka.** Con 4 consumidores y 3 particiones, cada partición va a un consumidor y el cuarto queda
en reserva. Al parar uno, su partición tardaba 45 s en pasar a otro, porque el consumidor no atendía
`SIGTERM`. Corregido: ahora tarda **~8 s**, con `LAG 0` (log 08). Guardar el corpus completo con
1, 2 y 3 consumidores tarda **0,85, 0,54 y 0,43 s**; antes de corregir un bloqueo compartido, tardaba
más con más consumidores (0,82, 0,89 y 0,93 s).

**PostgreSQL con volumen** (datos sintéticos con la distribución de los 128 reales):

| Consulta | 100.000 documentos, sin / con índice |
|---|---|
| Versión vigente de un documento (el consumidor, en cada evento) | 95,33 / **0,03 ms** |
| Documento por checksum | 50,66 / **0,02 ms** |
| Búsqueda de texto completo (GIN) | 5.936 / **456 ms** |
| Guardar un documento | 0,81 / 1,06 ms |

Los índices hacen que las búsquedas de un documento tarden lo mismo con 100 que con 100.000
documentos, a cambio de unos 0,25 ms por documento guardado. Los informes que recorren todo el
corpus no mejoran; si crecieran mucho, la solución sería una vista materializada, no otro índice.

**Cambio de principio a fin.** El cambio del euskera recorrió todo el sistema:
- revisión humana y limpieza;
- vectores, con 5 documentos recalculados y 123 reutilizados;
- Elasticsearch;
- Kafka y PostgreSQL, que crearon la versión 2 de 5 documentos, con 0 diferencias.

Después se repitió la evaluación del chatbot. La decisión de responder o abstenerse acertó en el
94 % de las preguntas (98 % antes) y las citas, en el 100 %. Los fallos son preguntas límite que no
tienen que ver con los chunks cambiados.

## 5. Riesgos y limitaciones

| Riesgo | Situación |
|---|---|
| La GPU la comparten el chatbot y el pipeline | Si llega un PDF con imágenes mientras el chatbot está cargado, el paso de imágenes puede fallar por memoria. Se reintenta y, si no, lo hace la noche siguiente |
| Un solo broker de Kafka, con réplica 1 | Las particiones dan paralelismo, no tolerancia a fallos. Si cae el broker, el flow reintenta y publica lo pendiente cuando vuelve |
| Si falla la carga en Elasticsearch | El índice conserva la versión anterior hasta la siguiente ejecución; el flow queda en `Failed` y se ve |
| Renombrar un archivo | Su historia de versiones empieza de nuevo en la ruta nueva |
| Licencias y etapas | Están en el esquema y en `config/catalogo_documentos.csv`, pero las 128 licencias siguen «sin determinar»: no se pueden inventar y falta revisarlas a mano |
| Guía de dislexia | Está traducida, pero falta el PDF original para que entre en el dataset |

**Pendiente:**
- la prueba provocada de Kafka caído justo durante la publicación (la de hoy se paró antes, por la
  GPU);
- la prueba de un PDF roto;
- un registro de fuentes con interfaz común, que no compensa con una sola fuente descargada.

## 6. Reproducibilidad

- **Versiones fijadas:** `requirements-servidor.txt` (el `pip freeze` del servidor), contenedores
  con `==`, y `kafka-ui` y `adminer` por su huella `@sha256`.
- **El README** tiene «Comprobar una instalación nueva» (7 pasos con lo que tiene que salir en cada
  uno) y «Resolución de problemas» (15 casos que nos han pasado de verdad, con síntoma, causa, cómo
  comprobarlo y solución).
- **Las pruebas automáticas** (`pytest pruebas`) cubren Kafka y PostgreSQL contra un PostgreSQL 16
  real, la limpieza y el euskera.
