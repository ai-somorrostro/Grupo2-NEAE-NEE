# Planteamiento: mejoras de SBD

Qué falta para responder a cada comentario del profesor, comprobado sobre el código y los datos del repositorio (rama `develop`, 17/12/2026). Actualizado el 18/12/2026 con lo hecho.

**Estado a 18/12/2026:** las 6 fases están hechas y en `develop` (pull request #99). Las pruebas se han hecho en el servidor con los servicios reales, y las evidencias están en [`docs/evidencias_sbd/evidencias.md`](evidencias_sbd/evidencias.md), con los logs en `docs/evidencias_sbd/logs/`.

| Criterio | Hecho | Evidencia | Queda |
|---|---|---|---|
| 1. Diseño | Versiones de cada documento en PostgreSQL, reproceso de `neae.errores`, verificación y reparación (`verificar_postgres.py --reparar`); fallos 1, 2, 3, 6, 7, 8 y 9 corregidos con pruebas | `logs/04_postgres_reparar.txt`, `logs/05_postgres_versiones.txt`, `pruebas/test_kafka_postgres.py` | El registro de fuentes con interfaz común no se programa (1.3, explicado) |
| 2. Polars | Idioma por chunk, euskera traducido o descartado con revisión humana, informe de calidad con avisos, descartes con `doc_id` | `logs/01_euskera_revision.txt`, `data/reports/calidad_dataset.md` | Guía de dislexia (fallo 5): falta el PDF original |
| 3. Prefect | Reintentos, recuperación sin repetir trabajo y «nada que hacer» con fallos reales: Elasticsearch, archivos perdidos (58 páginas reconvertidas) y GPU sin memoria | `logs/02`, `03`, `06` y `07` | Pruebas provocadas de Kafka caído durante la publicación y de PDF roto |
| 4. Kafka | 4 consumidores con 3 particiones (el cuarto en reserva), rebalanceo en ~8 s al parar uno, `LAG 0`; fallo de `SIGTERM` encontrado y corregido | `logs/08_kafka_varios_consumidores.txt`, `pruebas/resultados/consumidores_paralelo.md` | — |
| 5. PostgreSQL | Etapas N:M, licencias, versiones; 100.000 documentos medidos con y sin índices | `pruebas/resultados/postgres_volumen.md` | Revisar a mano las etapas y licencias del catálogo |
| 6. Documentación | Resolución de problemas (15 casos reales) y comprobación de una instalación en el README; cómo añadir fuente, formato o campo; versiones fijadas | `README.md`, `scripts/README.md`, `requirements-servidor.txt` | — |

El resto del documento es el planteamiento del 17/12; cada apartado indica lo hecho.

## Resumen

| Criterio | Qué tenemos ya | Qué falta | Tipo de trabajo |
|---|---|---|---|
| 1. Diseño | Hash por archivo, borrado lógico, Elasticsearch sin versiones antiguas, topic de errores | Unir las versiones de un mismo documento, reprocesar errores, explicar cómo se añade una fuente | Código + documento |
| 2. Polars | 8 reglas de descarte con su motivo, informe por ejecución, validación final | Justificar cada regla y dejar de perder texto en las páginas bilingües | Código + documento |
| 3. Prefect | Reintentos en los pasos externos, recuperación de lo pendiente, registro de ejecuciones | Evidencias | Pruebas y capturas |
| 4. Kafka | 3 particiones, clave `doc_id`, confirmación manual | Poder lanzar varios consumidores y demostrarlo | Código + pruebas |
| 5. PostgreSQL | Esquema, 7 índices propios, escritura idempotente | Alimentar licencias y etapas, medir con volumen | Código + pruebas |
| 6. Documentación | Tabla de problemas en `docs/GUIA_COMPLETA.md`, apartado 17 | Que se encuentre desde el README, ampliarla y fijar versiones | Documento |
| 7. Validación | Es un examen posterior | Nada por ahora | — |

## Fallos encontrados al revisar

Conviene arreglarlos aunque el profesor no los haya mencionado. Salen de leer el código; antes de corregir cada uno hay que reproducirlo con una prueba.

1. **Un dato que PostgreSQL rechace puede bloquear una partición.** `consumidor_postgres.py` solo captura `MensajeInvalido` y `OperationalError`. Con otro error (por ejemplo, un texto con un carácter nulo) el consumidor termina sin confirmar el mensaje, Docker lo reinicia y vuelve a fallar con el mismo.
2. **Un documento que acaba en `neae.errores` no se vuelve a intentar solo.** El productor ya lo apuntó como publicado en `estado_kafka.json`, así que no lo repite hasta que cambie o se lance `--todo`.
3. **El consumidor no compara el `checksum` del evento con el del dataset.** Si el archivo cambia entre medias, guarda la versión nueva sin avisar.
4. **Varios consumidores casi no irían en paralelo.** Cada transacción empieza actualizando la misma fila de `ejecucion`, y esa fila queda bloqueada hasta el final. Los demás consumidores esperan.
5. **Falta en el dataset la guía de dislexia traducida del euskera.** `DISLEXIA.pdf` (`b1349654583a`, 2.320 palabras) está convertida, traducida y corregida a mano en `data/interim`, pero el PDF original no está en `data/raw`. Por eso no aparece en el inventario y no llega al chatbot. De dislexia solo hay 10 chunks, de 2 documentos.
6. **Un error podía perderse.** Si Kafka no guardaba el aviso en `neae.errores`, el mensaje original se confirmaba igualmente.
7. **Sin `data/clean`, todos los eventos iban a errores**, aunque el problema fuera de la instalación y no de cada mensaje.
8. **Kafka perdía sus mensajes al hacer `docker compose down`**, porque no tenía volumen. Pasó en el servidor después del 13/12: el topic empezaba de cero.
9. **Corregir una etiqueta no llegaba a PostgreSQL.** El `checksum` solo cubría título, URL y texto: cambiar la necesidad o marcar un documento como sensible no generaba ningún evento.

Los fallos 1, 3, 6 y 7 se han reproducido con pruebas contra PostgreSQL 16 antes de corregirlos (`pruebas/test_kafka_postgres.py`).

---

## 1. Diseño del pipeline

### 1.1 Versionado

**Cómo funciona hoy**

- `doc_id` son los 12 primeros caracteres del hash del archivo. Si el archivo cambia, cambia el `doc_id`.
- En **Elasticsearch**, el paso 06 borra los chunks que ya no están en el dataset y comprueba que el total cuadra. La versión anterior desaparece.
- En **PostgreSQL**, la versión anterior queda como `borrado` y la nueva entra como un documento distinto. Nada indica que son el mismo.
- Si solo cambia el texto limpio (mismo archivo, otra limpieza), la fila se sobrescribe y el texto anterior se pierde.

**Propuesta**

No cambiar el `doc_id`: lo usan los `chunk_id`, el índice, la configuración y los benchmarks. La identidad estable es la **ruta de origen**, que ya se guardaba y no se repite en ningún documento. Se añade la tabla `documento_version`, con una fila por versión (esquema completo en `postgres/init/02_versiones_y_catalogos.sql`):

```sql
CREATE TABLE documento_version (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ruta_origen    text        NOT NULL,
    version        integer     NOT NULL,
    documento_id   bigint      NOT NULL REFERENCES documento (id),
    titulo         text        NOT NULL,
    url            text,
    texto          text        NOT NULL,
    ejecucion_id   bigint      REFERENCES ejecucion (id),
    vigente_desde  timestamptz NOT NULL DEFAULT now(),
    vigente_hasta  timestamptz,                 -- NULL = versión vigente
    UNIQUE (ruta_origen, version)
);
-- la base garantiza que solo hay una versión vigente por documento
CREATE UNIQUE INDEX uq_version_vigente ON documento_version (ruta_origen)
    WHERE vigente_hasta IS NULL;
```

**Respuesta para el profesor:** el histórico vive en PostgreSQL y Elasticsearch solo tiene lo vigente. El RAG no puede recuperar una versión obsoleta porque no está en el índice, así que no depende de acordarse de poner un filtro.

Hay una excepción que hay que contar: si falla el paso 06, el índice conserva la versión anterior hasta la siguiente ejecución. El flow queda en `Failed` y la siguiente ejecución lo corrige.

**Limitación:** si alguien renombra un archivo, su historia empieza de nuevo en la ruta nueva.

**Cómo se demuestra:** cambiar un documento de prueba, ejecutar el pipeline y enseñar las dos versiones en PostgreSQL y solo la nueva en Elasticsearch.

> `postgres/init/` solo se ejecuta con el volumen vacío. En el servidor hay que lanzar a mano el `02`, que conserva los datos. No usar `down -v`: borra los datos.

### 1.2 Recuperación ante fallos

| Qué falla | Qué pasa hoy | Qué falta |
|---|---|---|
| La conversión de un documento | Queda como `error` en `conversion.csv`, el resto sigue y se reintenta en la próxima ejecución | Explicarlo y enseñarlo |
| Kafka no responde | 3 reintentos; el estado no se actualiza y se publica en la próxima ejecución | Evidencia |
| PostgreSQL está caído | No se confirma el mensaje y se reintenta hasta que vuelve | Evidencia |
| Un evento no se puede guardar | Va a `neae.errores` y se sigue con el siguiente | Evidencia |
| Reprocesar un lote | `--doc`, `--desde` y `--todo` en el flow, y `kafka/reprocesar_errores.py` para los errores | Evidencia |

La propuesta de otra tabla `ingestion_status` la dejaría fuera: repetiría lo que ya guardan `conversion.csv`, `ejecucion` y `neae.errores`, y habría que mantenerlos iguales.

### 1.3 Extensibilidad

Hoy el scraping de Inklusiogunea está escrito dentro del flow, y los formatos admitidos se definen por separado en `01_inventario.py` y `02_convertir.py`.

**Propuesta:**

- Un registro de fuentes (`pipeline/fuentes.py`) con una función común, `descargar()`, que deja archivos en `data/raw`. Inklusiogunea sería la primera.
- Un único sitio para los formatos, que usen el 01 y el 02.
- Un apartado «Cómo añadir una fuente, un formato o un campo», con un ejemplo de cada uno.

### 1.4 Relación entre los datos y las decisiones

| Característica | Dato real | Decisión |
|---|---|---|
| Volumen | 131 documentos incluidos (128 con texto en el dataset), 3.191 chunks troceados y 2.871 tras limpiar (18/12) | Troceo y limpieza completos en cada ejecución; conversión y vectores, incrementales |
| Frecuencia de cambio | La web cambia poco | Scraping cada 7 días y pipeline cada noche |
| Formato | 69 PDF, 58 páginas web, 24 imágenes, 8 Word | Docling, con OCR o modelo de visión cuando hace falta |
| Idioma | Castellano, con documentos y formularios en euskera | Traducción local de documentos enteros |
| Sensibilidad | Salud mental, desprotección | Todo en local y campo `sensible` |

Los formatos cuentan los 160 archivos del inventario; falta un `.csv`, que no se procesa.

---

## 2. Adquisición y procesamiento con Polars

### 2.1 Impacto real de los descartes

Se descartan **329 de 3.452 chunks** (9,5 %):

| Regla | Chunks | Documentos | % de las palabras | Justificación |
|---|---|---|---|---|
| Vacío | 81 | 3 | 0,00 % | No tiene texto |
| Duplicado | 77 | 12 | 1,88 % | Ya está en otro chunk |
| Bibliografía | 73 | 10 | 2,33 % | Listas de referencias: se parecen a muchas preguntas y no responden ninguna |
| Índice | 49 | 12 | 0,92 % | Títulos y números de página |
| Euskera | 16 | 5 | 0,28 % | **A corregir** |
| Imagen ya en texto | 16 | 4 | 0,51 % | Repite lo que dice el documento |
| Créditos | 11 | 11 | 0,27 % | ISBN y depósito legal; **sirven para las licencias** (punto 5) |
| Muy corto | 6 | 3 | 0,00 % | Restos sin palabras |

De los 131 documentos, **3 se quedan sin ningún chunk**. Son páginas web cuyo contenido completo ya está en otras, así que no se pierde información.

Los chunks descartados ya se guardan con su motivo en `data/reports/chunks_descartados.json`. Falta añadirles el `doc_id`.

### 2.2 El euskera

El profesor tiene razón en el fondo, aunque el efecto es pequeño:

- Los **documentos enteros** en euskera no se descartan: se traducen con qwen en local (`02d_traducir_euskera.py`). Esto no le ha quedado claro y hay que explicarlo. Son dos: el de TDAH está en el dataset (25 chunks), pero **el de dislexia se ha quedado fuera** (fallo 5). Recuperarlo aporta más que los 16 chunks siguientes.
- La traducción se lanza a mano: no es una tarea del flow de Prefect. Un documento nuevo en euskera no se traduciría solo.
- Los **16 chunks** descartados están en 5 documentos que siguen en el dataset. Casi todos son formularios y cartas bilingües.
- **La regla se equivoca con los textos mezclados.** Si hay más euskera que castellano, descarta el chunk entero, también la parte en castellano. Por ejemplo, se pierde «Describe algunos aspectos relevantes de su estilo de aprendizaje: persistencia, esfuer…».

**Hecho (fase 4):** cada chunk lleva `idioma` (`es`, `eu`, `mixto`), sin contar las direcciones web. De los 16:

| Qué eran | Chunks | Qué pasará (previsto al revisarlos a mano) |
|---|---|---|
| Mezcla de euskera y castellano, o una web de `euskadi.eus` | 7 | Se quedan como están (`mixto` o `es`) |
| Carta o formulario en euskera con la versión en castellano al lado (revisado a mano: c0105↔c0107, c0112↔c0113, c0040↔c0041, c0092↔c0093) | 4 | Se quitan como `ya_en_castellano` |
| Solo en euskera (contexto familiar, social y escolar del PAP; cabecera del anexo VII; lista de recursos) | 5 | Se traducen con qwen y se marcan `traducido` |

Lo decide `config/euskera_chunks.csv`, que prepara `scripts/revisar_euskera.py --traducir`, y el flow lo hace solo si Ollama responde. Con todo sin traducir todavía, el dataset pasa de 2.863 a 2.869 chunks (los 7 mixtos) y no cambia el texto de ningún otro. Falta lanzar la traducción en el servidor, revisarla y rehacer vectores, índice y evaluación. El informe de calidad (2.3) también está hecho: `data/reports/calidad_dataset.md`.

**Propuesta inicial:**

1. Recuperar la guía de dislexia y añadir el 02d al flow, con detección automática del idioma.
2. Añadir una columna `idioma` (`es`, `eu`, `mixto`) en lugar de usar el euskera como motivo de descarte.
3. `mixto`: conservarlo.
4. `eu`: traducirlo con la misma función del 02d y marcarlo como traducido.
5. Descartar solo si su contenido ya está en castellano en el mismo documento, comprobándolo con los vectores.
6. Revisar los 16 a mano. Son pocos, y la tabla de antes y después es la mejor evidencia.

Esto cambia el dataset: hay que recalcular los vectores nuevos, cargar el índice y repetir la evaluación del chatbot para confirmar que no empeora.

### 2.3 Calidad del dataset

`validar()` ya detiene el flow si hay `chunk_id` repetidos, textos vacíos, chunks sin necesidad o de más de 512 tokens. Añadiría un informe por ejecución con la distribución de longitudes, la cobertura por necesidad y fuente, los documentos sin chunks y el porcentaje descartado, con aviso si este sube de golpe.

---

## 3. Orquestación con Prefect

El comportamiento ya está programado; faltan las pruebas. En `data/reports/ejecuciones_pipeline.csv` hay 8 ejecuciones: 5 `Completed`, 2 `Failed` y 1 `Crashed`. Las dos fallidas del 2/12 son un caso real de error, corrección y recuperación, y sirven como primera evidencia.

| Prueba | Cómo se provoca | Qué hay que enseñar |
|---|---|---|
| Reintentos | Parar Kafka y lanzar el flow | `Retrying` 3 veces, `Failed`, y el evento pendiente |
| Recuperación | Arrancar Kafka y relanzar sin cambiar nada | «Hay una publicación en Kafka pendiente» y `Completed` |
| Éxito tras un reintento | Arrancar Kafka antes del último intento | La misma tarea, de `Retrying` a `Completed` |
| Documento corrupto | Añadir un PDF roto de prueba | `error` en ese documento y el resto procesado |
| Elasticsearch caído | `ES_URL` a un puerto cerrado, solo en esa ejecución | Kafka se publica igualmente y el flow termina en `Failed` |
| Nada que hacer | Dos ejecuciones seguidas | La segunda termina con «sin cambios» |

**Hecho (18/12):** las evidencias salieron de fallos reales, que valen más que uno provocado, y están en [`docs/evidencias_sbd/`](evidencias_sbd/evidencias.md). Elasticsearch: `Failed` por el alias `neae-chunks` y recuperación en la ejecución siguiente (logs 02 y 03). Archivos perdidos: el flow fallaba cada noche porque `conversion.csv` daba por convertidos documentos sin archivo; ahora reconvierte las 58 páginas (log 06). GPU sin memoria: un reintento a los 60 s y `Failed` (log 06). Recuperación: la ejecución siguiente no repite la conversión, publica en Kafka lo pendiente y termina en `Completed`; la de después no tiene nada que hacer (log 07). **Queda:** Kafka caído justo durante la publicación (la prueba se paró antes, por la GPU) y el PDF roto.

Las capturas y los logs irían en `docs/evidencias_prefect/`, con un `evidencias.md` como el de ELK. Hay que usar una copia de prueba de los datos, no los del servidor, y avisar al grupo antes de parar Kafka, porque lo comparten los casos de aula.

---

## 4. Kafka

**Respuesta para el profesor**

- `neae.eventos` ya tiene **3 particiones**. Los consumidores del grupo `neae-postgres` se las reparten.
- En un mismo grupo, cada partición la lee un solo consumidor. Con 3 particiones hay **como mucho 3 trabajando**; un cuarto queda de reserva.
- La clave es el `doc_id`, así que los eventos de un documento van siempre a la misma partición y en orden.
- Se pueden añadir particiones, pero no quitarlas, y al añadirlas cambia el reparto de claves. Conviene hacerlo con la cola vacía.
- Cuántas hacen falta: eventos por segundo esperados entre eventos por segundo que procesa un consumidor. Ese dato saldrá de la medición.
- `casos_uso` tiene 1 partición a propósito: su consumidor escribe en un único archivo JSON.
- Con un solo broker y réplica 1, las particiones dan paralelismo, no tolerancia a fallos.

**Hecho:** sin `container_name` (ya se puede usar `--scale`), el log dice qué particiones recibe cada consumidor y el fallo 4 está corregido. No solo bloqueaba la fila de `ejecucion`: también las de `fuente`, `licencia` y `dificultad`, que comparten muchos documentos.

| Consumidores | Antes | Ahora |
|---|---|---|
| 1 | 0,82 s | 0,85 s |
| 2 | 0,89 s | 0,54 s |
| 3 | 0,93 s | 0,43 s |

Tiempo en guardar los 128 documentos en PostgreSQL 16, mediana de 5 (`pruebas/medir_consumidores.py`).

**Hecho en el servidor (18/12):** con `--scale consumidor-postgres=4`, las particiones 0, 1 y 2 van a tres consumidores y el cuarto queda en reserva. Al parar uno, su partición tardaba 45 s en pasar a otro porque el consumidor no atendía `SIGTERM` ni hacía `close()`. Corregido: ahora pasa en ~8 s, con `LAG 0`. Ver [`logs/08_kafka_varios_consumidores.txt`](evidencias_sbd/logs/08_kafka_varios_consumidores.txt).

---

## 5. PostgreSQL

### 5.1 Etapas y licencias

**Etapas.** El esquema permite una sola etapa por documento, pero muchos tratan varias: al buscar sus nombres en el texto, 35 de 128 mencionan dos o más y 74 no mencionan ninguna. Propuesta:

- Cambiar `documento.etapa_id` por una tabla `documento_etapa` (N:M), como la de dificultades.
- Rellenarlas a mano en `config/catalogo_documentos.csv`, que ya tiene una fila por documento con las etapas que nombra el texto. No la deduciría del texto: mencionar Primaria no significa que el documento sea para Primaria.
- Dejar «sin determinar» donde no se sepa.

**Licencias.** No se pueden inventar. Ningún documento menciona Creative Commons; 10 llevan un aviso de copyright (©) y uno de ellos, la guía de UNICEF sobre acoso, dice «Todos los derechos reservados». Propuesta:

- La licencia, su URL y quién la comprobó, en el mismo `config/catalogo_documentos.csv`.
- «Sin determinar» para el resto, y una consulta que diga cuántos quedan.

El consumidor rellenaría ambos catálogos en la misma transacción que el documento.

### 5.2 Rendimiento con volumen

Con 128 documentos PostgreSQL suele leer la tabla entera, porque es más rápido que usar un índice. Por eso no se puede demostrar nada con los datos reales.

- Base aparte, `neae_bench`, para no tocar la real.
- Datos sintéticos con la misma distribución: 1.000, 10.000 y 100.000 documentos, con textos más cortos que los reales para no llenar el disco. Hay que decirlo en el documento.
- Las 8 consultas de `postgres/consultas.sql` con `EXPLAIN (ANALYZE, BUFFERS)`, con y sin índices, repitiendo cada una y quedándose con la mediana.
- Medir también cuánto frenan los índices la inserción.
- Si algún índice no lo usa ninguna consulta, quitarlo y explicarlo.

**Hecho:** `pruebas/medir_postgres_volumen.py` y [`pruebas/resultados/postgres_volumen.md`](../pruebas/resultados/postgres_volumen.md). Con 100.000 documentos, la versión vigente de un documento pasa de 95 ms a 0,03 ms y la búsqueda de texto completo de 5,9 s a 0,46 s; los informes que agrupan todo el corpus no mejoran, y los índices cuestan 0,25 ms por documento guardado. Conclusiones en [`docs/evidencias_sbd/evidencias.md`](evidencias_sbd/evidencias.md).

---

## 6. Documentación y reproducibilidad

La tabla de problemas existe, pero está en el apartado 17 de una guía de 473 líneas y el README no la menciona.

- Crear «Resolución de problemas» **en el README**, con síntoma, causa, cómo comprobarlo y solución.
- Incluir los que nos han pasado de verdad: Logstash parado y panel vacío, túnel SSH cerrado (`ERR_CONNECTION_REFUSED`), el clon del servidor que no veía una rama y el error de tipos de Polars del 2/12.
- **Fijar versiones.** `requirements.txt` usa `>=`, y `kafka-ui` y `adminer` usan `latest`: dentro de unos meses puede instalarse algo distinto. Guardar las versiones exactas que funcionan en el servidor.
- Lista de comprobación: clonar en limpio, `.env`, `docker compose up`, lanzar el flow y comparar los totales (128 documentos, 2.863 chunks; cambiarán si se cambia la regla del euskera). Que la siga alguien que no haya montado el proyecto.

**Hecho (fase 6):** «Comprobar una instalación nueva» (con los totales de hoy: 2.871 chunks) y «Resolución de problemas» con 14 casos reales, en el [README](../README.md); «Cómo añadir una fuente, un formato o un campo» en [`scripts/README.md`](../scripts/README.md). El registro de fuentes con una interfaz común no se programa: con una sola fuente descargada no compensa, y queda explicado. Versiones fijadas: `requirements-servidor.txt` (el `pip freeze` del servidor), `api/requirements.txt` con `==`, y `kafka-ui` y `adminer` por su huella (`@sha256:`) en `docker-compose.yml`.

---

## Orden propuesto

| Fase | Qué | Por qué en este orden |
|---|---|---|
| 1 | Fallos 1, 2, 3, 6 y 7, guía de dislexia y reproceso de errores | Las evidencias de después dependen de esto |
| 2 | Esquema: versiones, etapas, licencias y migración | Un solo cambio de base de datos en vez de tres |
| 3 | Fallo 4 y varios consumidores (hecho) | Necesita el esquema definitivo |
| 4 | Euskera e informe de calidad (hecho) | Obliga a rehacer vectores e índice y a evaluar |
| 5 | Evidencias de Prefect, Kafka y PostgreSQL | Con el código terminado, para no repetir capturas |
| 6 | README, documento de diseño y extensibilidad | Se escribe con los resultados reales |

Si falta tiempo, lo último que dejaría es el registro de fuentes (1.3): se puede explicar sin programarlo. Lo primero que aseguraría son las evidencias de Prefect, la prueba de Kafka, las mediciones de PostgreSQL y el README.

Ningún archivo de `kafka/`, `postgres/` o `pipeline/` se toca en `feature/agente-casos`, así que se puede empezar desde `develop` sin esperar a ese pull request.

## Decisiones pendientes

1. ~~**Fecha límite** para entregar las mejoras.~~ Entregadas el 18/12 (pull request #99).
2. ~~**Euskera**~~: se traducen o descartan con revisión humana (`config/euskera_chunks.csv`).
3. **Etapas y licencias**: ¿quién las revisa a mano?
4. **Guía de dislexia**: ¿quién tiene el PDF original?
5. ~~**Servidor**~~: pruebas hechas el 18/12.
