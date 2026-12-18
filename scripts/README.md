# Ingesta de datos: de los documentos al índice

Los scripts de esta carpeta convierten las guías NEAE/NEE (PDF, Word, imágenes y páginas
web) en fragmentos limpios con su vector, listos para buscar en Elasticsearch. Cada script
es un paso: lee lo que dejó el anterior y escribe su resultado en `data/`.

En el día a día no se lanzan a mano: los orquesta **Prefect** con
[`pipeline/flujo_prefect.py`](../pipeline/flujo_prefect.py), que llama a sus funciones, solo
procesa lo nuevo y registra cada ejecución. Los scripts sueltos sirven para probar un paso o
rehacer un documento concreto.

Cómo se ejecuta cada modelo de IA de este pipeline (GPU, precisión, lotes) está en
[`docs/estrategia_inferencia.md`](../docs/estrategia_inferencia.md).

## El recorrido

```
Inklusiogunea (web) ─┐
                     ├─► data/raw/ ─► 01 inventario ─► 02 convertir ─┬─► 03 trocear ─► 04 limpiar ─► 05 embeddings ─► 06 Elasticsearch
Carpetas de guías ───┘                                ├─ 02b/02c imágenes ─┘                                 └─► Kafka ─► PostgreSQL
                                                      └─ 02d euskera
```

| Paso | Script | Qué hace | Entrada | Salida |
|---|---|---|---|---|
| 00 | `00_scraping_inklusiogunea.py` | Descarga las fichas NEAE de Inklusiogunea (Gobierno Vasco) en castellano. Respeta `robots.txt` y espera entre páginas. Escribe además un log por página (URL, estado, PDFs, inicio y fin) | La web | `data/raw/web/inklusiogunea/*.md`, `_indice.csv` y `data/logs/scraping.log` (ruta configurable con `SCRAPING_LOG`) |
| 01 | `01_inventario.py` | Una fila por archivo: qué es, si entra o no (y por qué), cómo se convertirá y sus etiquetas (necesidad, tipo, organismo, público) | `data/raw/`, `config/etiquetas.csv` | `data/reports/inventario.csv` |
| 02 | `02_convertir.py` | Convierte cada archivo por su ruta: `normal` (Docling, documentos con texto), `ocr` (EasyOCR) o `vlm` (modelo de visión `qwen3.5:9b` para escaneados) | Inventario, `config/forzar_ruta.csv` | `data/interim/*.json` y `*.md`, `data/reports/conversion.csv` |
| 02b | `02b_clasificar_imagenes.py` | Recorta las imágenes de los PDF y decide con Clef-flash si son útiles o decoración | JSON de Docling, PDF originales | `data/interim/imagenes_pdf/*.png`, `data/reports/imagenes.csv` |
| 02c | `02c_extraer_imagenes.py` | Las imágenes útiles pasan por `qwen3.5:9b`: transcripción si tienen texto, descripción si son esquemas | `imagenes.csv`, `config/decision_imagenes.csv` | `data/interim/imagenes_pdf/*.md`, `data/reports/imagenes_extraidas.csv` |
| 02d | `02d_traducir_euskera.py` | Traduce al castellano los documentos en euskera (con correcciones revisadas a mano) | `data/interim/*.md`, `config/correcciones_traduccion.csv` | El `.md` traducido (el original queda como `.eu.md`) |
| 03 | `03_trocear.py` | Trocea con el `HybridChunker` de Docling respetando las secciones (máx. 512 tokens) y añade la ruta de títulos | `data/interim/`, `config/titulos.csv` | `data/chunks/chunks.json`, `data/reports/chunks_resumen.csv` |
| 04 | `04_limpiar.py` | Limpieza con **Polars** en 5 fases: carga, exploración, transformación, integración y dataset final | `chunks.json`, inventario, `config/diccionario_necesidades.csv`, `config/euskera_chunks.csv` | `data/clean/chunks_limpios.json`, `data/reports/chunks_descartados.json`, `limpieza_resumen.csv`, `calidad_dataset.json/.md` |
| 05 | `05_embeddings.py` | Vectores de 1.024 dimensiones con `pplx-embed-context-v1-0.6b` (por documento, incremental) | `chunks_limpios.json` | `data/vectors/chunks_vectores.jsonl`, `data/reports/embeddings_resumen.json` |
| 06 | `06_cargar_elastic.py` | Sube los fragmentos con su vector al índice `neae-chunks-v2`. Incremental: indexa lo nuevo o cambiado y borra lo que ya no está | `chunks_vectores.jsonl`, `.env` | Índice `neae-chunks-v2`, `data/reports/elastic_resumen.json` |
| 07 | `kafka/productor_eventos.py` | Publica un evento por documento nuevo, modificado o borrado; el consumidor lo guarda en PostgreSQL | Estado del pipeline | Topic `neae.eventos` → PostgreSQL |

**Resultado de la última ejecución completa:** 190 documentos convertidos (178 por la ruta
normal y 12 por visión), 555 imágenes clasificadas (17 extraídas), 128 documentos y **2.863
fragmentos** en el índice. La limpieza quitó 329 fragmentos: vacíos (81), duplicados (77),
bibliografía (73), índices (49), restos en euskera (16), imágenes ya incluidas en el texto
(16), créditos (11) y demasiado cortos (6).

## Configuración (`config/`)

Lo que se decide a mano está en CSV, no en el código. Si cambian, Prefect lo detecta y rehace
lo necesario.

| Fichero | Para qué |
|---|---|
| `etiquetas.csv` | Carpeta o archivo → necesidad, subtipo, tipo de documento, organismo, público y si es sensible. Un archivo sin etiqueta no se procesa |
| `diccionario_necesidades.csv` | Código de cada necesidad, su nombre completo y sus sinónimos (también lo usa el chatbot) |
| `forzar_ruta.csv` | Documentos que deben convertirse por otra ruta (por ejemplo, `vlm` si Docling saca poco texto) |
| `decision_imagenes.csv` | Correcciones manuales a la decisión de Clef-flash (extraer o descartar) |
| `correcciones_traduccion.csv` | Errores de la traducción del euskera revisados a mano |
| `euskera_chunks.csv` | Qué se hace con cada chunk suelto en euskera: traducir, descartar o conservar |
| `titulos.csv` | Título legible y URL de cada documento (lo que se cita en las respuestas) |

Las credenciales (Elasticsearch, PostgreSQL, Kafka) van en el `.env` de la raíz, nunca en el
código. Plantilla: [`.env.example`](../.env.example).

Las etapas y la licencia de cada documento se revisan a mano en `config/catalogo_documentos.csv`.
`python scripts/preparar_catalogo.py` añade los documentos nuevos con pistas (etapas que se nombran,
frase sobre la licencia) y conserva lo revisado.

### Euskera e informe de calidad

El 04 pone a cada chunk `idioma` = `es`, `eu` o `mixto` (por la proporción de palabras frecuentes
de cada idioma, sin contar las direcciones web). Los **mixtos** (formularios y cartas bilingües)
se quedan como están. Los que están **en euskera** los decide `config/euskera_chunks.csv`:

```bash
python scripts/revisar_euskera.py --traducir   # traduce con qwen3.5 los que falten y propone
```

Si la traducción coincide en un 50 % de sus palabras con un chunk en castellano del mismo
documento, propone `descartar` (la carta ya está en castellano justo al lado); si no, `traducir`,
y el 04 usa la traducción (`traducido = true`; el original queda en `texto_original`). Si qwen
devuelve el texto en euskera, no propone nada y hay que decidirlo a mano. Revisa
las propuestas, corrige la traducción si hace falta y pon tu nombre en `revisado_por`: esas filas
ya no se tocan. El flow hace lo mismo sin ayuda en la tarea `04.1b euskera` cuando Ollama responde.
Un chunk en euskera sin fila en el CSV se descarta (`euskera_sin_traducir`) y sale como aviso.

Los **documentos enteros** en euskera se siguen traduciendo con el `02d` antes de trocear. El
informe de calidad avisa si un documento tiene más de la mitad de sus chunks en euskera.

Cada ejecución del 04 escribe `data/reports/calidad_dataset.json` y `.md` (también como artefacto
`calidad-dataset` en Prefect): tamaño de los chunks, chunks por necesidad, fuente e idioma,
descartes por motivo y documentos sin chunks. Lo compara con la ejecución anterior y avisa si
el porcentaje descartado sube más de 3 puntos, si hay un 10 % menos de chunks, o si una necesidad
o un documento se queda sin chunks.

## Cómo se ejecuta

En el servidor con GPU, desde la raíz del repo y con el `.venv` activado. Los pasos 02, 02c y
02d necesitan **Ollama** con `qwen3.5:9b`; el 02b, una GPU con unos 20 GB libres.

```bash
# Todo el pipeline, solo lo nuevo (lo normal)
python pipeline/flujo_prefect.py

# Variantes útiles
python pipeline/flujo_prefect.py --desde trocear       # sin reconvertir (tras cambiar umbrales)
python pipeline/flujo_prefect.py --desde embeddings    # solo vectores + Elasticsearch
python pipeline/flujo_prefect.py --doc 47576d905d1c    # reprocesar un documento
python pipeline/flujo_prefect.py --sin-kafka           # si Kafka no está arrancado
python pipeline/flujo_prefect.py --servir              # programado, cada noche

# Un paso suelto
python scripts/02_convertir.py --doc 7d7b58567294
python scripts/06_cargar_elastic.py --probar "¿qué adaptaciones hay para un alumno con TDAH?"
```

El índice `neae-chunks-v2` se crea **antes**, en Kibana, con
[`elastic/indice_neae_chunks.json`](../elastic/indice_neae_chunks.json): así la API key del
paso 06 no necesita permisos para crear ni borrar índices.

## Errores y registro

- **Reintentos:** en Prefect, los pasos que dependen de algo externo (web, Ollama, GPU,
  Elasticsearch, Kafka) se reintentan solos.
- **Fallos aislados:** si falla Elasticsearch, Kafka se publica igualmente y el flow termina
  como fallido al final; los vectores ya están guardados y la próxima ejecución los sube. Si la
  web no responde, se sigue con lo descargado.
- **Validación:** el dataset final se comprueba antes de seguir (sin `chunk_id` repetidos,
  sin fragmentos vacíos, todos con necesidad y ninguno por encima de 512 tokens); si no pasa,
  el flow falla y no se generan vectores ni se sube nada a medias.
- **Registro:** cada ejecución queda en `data/reports/ejecuciones_pipeline.csv` (fecha,
  nombre, parámetros, estado y mensaje de error) y en la interfaz de Prefect. Cada paso deja su
  informe en `data/reports/` con lo que hizo por documento. El scraper escribe su propio log
  en `data/logs/scraping.log` (o en la ruta de `SCRAPING_LOG`) y manda cada línea por HTTP al
  pipeline `scraping_logs` de Logstash (`LOGSTASH_SCRAPING_URL`, por defecto
  `http://192.168.136.213:8082`), que la guarda en `scraping-neae-*`. Se manda por HTTP porque
  el scraping corre en el servidor GPU y Logstash en otra máquina.

## Herramientas que no forman parte del flujo

| Script | Para qué |
|---|---|
| `comparar_ocr_vlm.py` | Convierte los mismos escaneados por OCR y por visión, lado a lado, para elegir la ruta |
| `revisar_titulos.py` | Marca los títulos sospechosos (capturas, códigos, copias) y propone uno para `config/titulos.csv` |
| `05_generar_casos.py` | Genera casos de aula simulados a partir de fragmentos reales (los usa el flujo de Kafka de `casos_uso/`) |
| `gpu_estado.py` | Servidor JSON con los procesos que usan la GPU (PID, usuario, VRAM y tiempo activo); lo recoge Metricbeat en `g2-gpu` (ver [`docs/monitorizacion_gpu.md`](../docs/monitorizacion_gpu.md)) |

El notebook [`notebooks/04_limpieza.ipynb`](../notebooks/04_limpieza.ipynb) enseña paso a paso
las 5 fases de la limpieza con las mismas funciones del `04_limpiar.py`.

## Cómo añadir una fuente, un formato o un campo

El pipeline no sabe de dónde viene cada archivo: trabaja con lo que hay en `data/raw` y con las
etiquetas de `config/`. Por eso una fuente nueva no obliga a tocar el código de los pasos 01-07.

### Una fuente nueva

Ejemplo: las guías de otra comunidad autónoma.

1. **Traer los archivos a `data/raw/<carpeta>/`**, a mano o con un script `scripts/00x_<fuente>.py`
   que siga el modelo de `00_scraping_inklusiogunea.py`: respeta `robots.txt`, guarda la URL y la
   fecha de cada página, y no reescribe lo que no ha cambiado.
2. **Etiquetar la carpeta** con una fila en `config/etiquetas.csv`
   (`patron,tipo_necesidad,subtipo,tipo_documento,organismo,publico,sensible`). El `organismo` es
   la fuente que verá PostgreSQL (tabla `fuente`). Un archivo sin etiqueta no se procesa y el flow
   lo avisa.
3. **Título y URL para citar**, en `config/titulos.csv`.
4. **Etapas y licencia**: `python scripts/preparar_catalogo.py` añade los documentos nuevos a
   `config/catalogo_documentos.csv`; se revisan a mano.
5. **Lanzar el flow**. Los archivos nuevos tienen un `doc_id` nuevo (el hash del contenido): se
   convierten, trocean, limpian, vectorizan y publican solos. En PostgreSQL la fuente se crea con
   el primer documento.
6. **Si es una web que hay que volver a descargar**, añadir su scraping a la tarea `scraping` de
   `pipeline/flujo_prefect.py`, con su propia frecuencia como `SCRAPING_CADA`.

Lo que **no** se hace hoy: un registro de fuentes con una interfaz común (`descargar()`), que
estaba en el planteamiento. Con una sola fuente descargada no compensa; sería el paso siguiente
si llegara la segunda web.

### Un formato nuevo

Los formatos admitidos están en un solo sitio, `FORMATOS_DOC` y `FORMATOS_IMAGEN` de
`scripts/01_inventario.py`; un archivo de otro formato sale en el inventario como no tratado.
Para añadir uno (por ejemplo `.pptx`):

1. Añadir la extensión a `FORMATOS_DOC`.
2. En `convertir()` de `scripts/02_convertir.py`, decir cómo se convierte. Docling ya lee
   `pptx`, `html` y `xlsx`: suele bastar con dejarlo pasar por la ruta `docling`, como `docx`.
3. Probar con un archivo y `python pipeline/flujo_prefect.py --doc <doc_id>`.

### Un campo nuevo

Ejemplo: la fecha de publicación de cada documento.

| Dónde tiene que llegar | Qué tocar |
|---|---|
| Dataset (`chunks_limpios.json`) | Una columna en el inventario o en un CSV de `config/`, unida en `integrar()` del 04, y añadirla a `columnas` de `finalizar()` |
| Elasticsearch | `CAMPOS` en `scripts/06_cargar_elastic.py` y el mapping en `elastic/indice_neae_chunks.json` (con un índice nuevo y alias si cambia un tipo) |
| PostgreSQL | Columna nueva en una migración `postgres/init/0N_*.sql` (idempotente, como la 02), el `INSERT` de `guardar()` en `kafka/consumidor_postgres.py` y, si debe contar como cambio, `META` en `kafka/documentos.py` |

Si el campo entra en `META`, cambia el checksum de todos los documentos: la siguiente ejecución
los publica todos como `modificado` y PostgreSQL crea una versión nueva de cada uno solo si cambian
su título, URL o texto.
