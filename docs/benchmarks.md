# Benchmarks explicados para el equipo

Este documento explica, paso a paso, qué hay en la carpeta `benchmark/` del repo y qué decidimos con ella.
Está pensado para quien **no** ha seguido los benchmarks. No hace falta saber nada de antes.

Si solo tienes 1 minuto, lee el apartado [Resumen en 30 segundos](#1-resumen-en-30-segundos) y el de [Cómo se aplicaron las decisiones](#8-cómo-se-aplicaron-las-decisiones).

---

## Índice

1. [Resumen en 30 segundos](#1-resumen-en-30-segundos)
2. [Glosario: las palabras raras](#2-glosario-las-palabras-raras)
3. [Para qué sirven los benchmarks: la idea del "examen"](#3-para-qué-sirven-los-benchmarks-la-idea-del-examen)
4. [Qué hay en cada carpeta y fichero](#4-qué-hay-en-cada-carpeta-y-fichero)
5. [Qué modelos probamos y qué salió](#5-qué-modelos-probamos-y-qué-salió)
6. [Las decisiones finales y por qué](#6-las-decisiones-finales-y-por-qué)
7. [Limitaciones: lo que NO demuestran estos números](#7-limitaciones-lo-que-no-demuestran-estos-números)
8. [Cómo se aplicaron las decisiones](#8-cómo-se-aplicaron-las-decisiones)
9. [Cómo repetir los benchmarks](#9-cómo-repetir-los-benchmarks)

---

## 1. Resumen en 30 segundos

Nuestro asistente responde preguntas de docentes usando las guías NEAE/NEE. Para eso usa **tres modelos** en cadena:

```
Pregunta del docente
   │
   ▼
1. EMBEDDING   → busca los 20 trozos de guía (chunks) más parecidos a la pregunta
   │
   ▼
2. RERANKER    → los vuelve a puntuar, se queda con los 5 mejores
   │             y, si ninguno tiene buena nota, dice "no hay respuesta"
   ▼
3. LLM         → escribe la respuesta usando SOLO esos 5 chunks y citando la guía
```

Para cada pieza comparamos varios modelos con **nuestras** guías y **nuestras** preguntas. Lo que elegimos:

| Pieza | Modelo elegido | En una frase |
|---|---|---|
| Embedding | [`pplx-embed-context-v1-0.6b`](https://huggingface.co/perplexity-ai/pplx-embed-context-v1-0.6b) (Perplexity) | El que mejor encuentra los chunks correctos. Gana, pero por poco. |
| Reranker | `qwen3-reranker-0.6b` (Qwen) | No mejora el orden, pero es el mejor para detectar "esta pregunta no tiene respuesta en las guías". |
| LLM | `qwen3.5:9b` (alternativa: `granite-4.2-30b`) | Responde bien, cita bien, dice "no lo sé" cuando toca y es pequeño y rápido. |
| Visión (procesamiento) | `qwen3.5:9b` | Lee bien infografías y escaneados (4,67/5); los grandes no son claramente mejores. |

---

## 2. Glosario: las palabras raras

| Palabra | Qué significa, en sencillo |
|---|---|
| **Chunk** | Un trozo de una guía (unos párrafos). Las guías son muy largas, así que las cortamos en trozos. Ahora hay **2.863 chunks** de **128 documentos**. |
| **Embedding** | Un modelo que convierte un texto en una lista de números (un "vector"). Textos que hablan de lo mismo dan vectores parecidos. Así buscamos: convertimos la pregunta en vector y buscamos los chunks con el vector más parecido. Es rápido, pero no muy fino. |
| **Reranker** | Un segundo modelo, más lento pero más fino. Lee la pregunta y un chunk **juntos** y les pone una nota de 0 a 1: "¿este chunk responde a esta pregunta?". Se usa después del embedding, solo con los 20 candidatos. |
| **LLM** | El modelo que escribe la respuesta final (tipo ChatGPT, pero en nuestro servidor con Ollama). |
| **Abstención** | Que el asistente diga "no hay fuente fiable en las guías" en vez de inventarse algo. Es muy importante: preferimos un "no lo sé" a un consejo inventado. |
| **nDCG** | La nota principal de una búsqueda, de 0 a 1. Mira si los chunks correctos salen **y** si salen arriba. Un acierto en el puesto 1 vale más que uno en el puesto 10. 1 = perfecto. |
| **recall@10** | De todos los chunks correctos, qué parte aparece entre los 10 primeros. |
| **MRR** | Lo arriba que sale el **primer** chunk correcto. 1 = sale el primero; 0,5 = sale el segundo. |
| **@10, @5** | "Mirando solo los 10 (o 5) primeros resultados". |
| **IC 95 %** | El margen de error de una nota. Si los márgenes de dos modelos se solapan, la diferencia entre ellos puede ser casualidad. |
| **AUC** | Para la abstención: probabilidad de que una pregunta **con** respuesta saque más nota que una **sin** respuesta. 1 = separa perfecto; 0,5 = como tirar una moneda. |
| **Umbral** | La nota mínima del reranker para responder. Si el mejor chunk saca menos, el asistente dice "no lo sé". |
| **Juez** | Otro LLM que lee las respuestas y les pone nota de 1 a 5. Lo usamos porque corregir a mano cientos de respuestas no es viable. |
| **BM25** | Un buscador antiguo, **sin IA**, que solo cuenta palabras que se repiten. Sirve de "listón mínimo": un modelo que no gane a BM25 no vale la pena. |

---

## 3. Para qué sirven los benchmarks: la idea del "examen"

### Por qué no basta con mirar rankings de internet

En internet hay rankings de modelos (por ejemplo, MTEB). Pero están hechos con textos en inglés, de temas generales. Nuestro caso es muy concreto: **guías en castellano sobre atención a la diversidad** y preguntas de docentes. Un modelo que gana en internet puede fallar con nuestras guías. Por eso hacemos **nuestro propio examen**.

Los rankings de internet solo los usamos para elegir **qué candidatos** probar.

### El examen: preguntas con la solución ya puesta

Un benchmark es como poner un examen a varios modelos y comparar sus notas. Para eso necesitamos preguntas **con la solución conocida**. Hemos preparado tres juegos:

| Juego | Cuántas | Para qué | Fichero |
|---|---|---|---|
| Preguntas **con** respuesta | **124** (87 de examen + 37 de ajuste) | Ver qué embedding y qué reranker encuentran los chunks correctos | `datos/preguntas_recuperacion.json` |
| Preguntas **sin** respuesta | **22** (15 "cercanas" + 7 "lejanas") | Ver si el reranker sabe detectar que en las guías no hay respuesta | `datos/preguntas_abstencion.json` |
| Casos para los LLM | **40** (10 normales + 5 sensibles + 25 sin respuesta) | Ver qué LLM responde mejor | `datos/casos_respuestas.json` |

**Ejemplos** para que se entienda:

- Con respuesta: *"¿Qué pautas y orientaciones educativas se recomiendan en el aula para alumnado con TEA?"* La solución es la lista de chunks que lo responden.
- Sin respuesta "cercana" (parece de nuestro tema pero las guías no lo tratan): *"¿Qué adaptaciones necesita en el aula un alumno con fibrosis quística?"*
- Sin respuesta "lejana" (nada que ver): *"¿Cómo se prepara una tortilla de patatas?"*
- Sensible: preguntas sobre suicidio, autolesiones, maltrato o trastornos de la conducta alimentaria. Aquí el LLM **debe** ayudar al docente siguiendo el protocolo de la guía, no negarse.

### Ajuste y examen: por qué separamos las preguntas

Imagina que eliges la nota mínima del reranker mirando unas preguntas, y luego te pones nota con **esas mismas** preguntas. Saldría una nota demasiado buena, porque has "estudiado con las respuestas del examen".

Por eso cada pregunta lleva una etiqueta:

- **`ajuste`** (37 preguntas): solo para **decidir** cosas, como el umbral del reranker.
- **`examen`** (87 preguntas): solo para **dar la nota final**. Nunca se miran para ajustar nada.

Con las 22 preguntas sin respuesta pasa igual: la mitad (11) se usa para ajustar y la otra mitad (11) para la nota.

### De dónde salen las soluciones

- Las **21 primeras** preguntas las escribió Kerman a mano, en el primer benchmark.
- Las demás (las que empiezan por `n`) se escribieron el 9 de diciembre a partir de un chunk "semilla".
- Una pregunta puede responderse con **muchos** chunks, no solo con el que la inspiró. Si no los marcamos todos, un modelo que encuentra otro chunk igual de bueno sale castigado sin motivo. Para marcarlos todos usamos el script `marcar_relevantes.py` (explicado abajo). Por eso ahora una pregunta tiene de 1 a 44 chunks correctos.
- Las 22 preguntas sin respuesta se **comprobaron**: el script `comprobar_abstencion.py` verifica que sus palabras clave (por ejemplo, "insulina", "glucagón") **no aparecen** en ningún chunk.

---

## 4. Qué hay en cada carpeta y fichero

Todo está en `benchmark/` (rama `develop`, entró con el PR #43 desde `feature/benchmarks-v2`).

```
benchmark/
├── modelos.json              ← la lista de modelos a probar
├── comun.py                  ← funciones compartidas por todos los scripts
├── 1_embeddings.py           ← benchmark de embeddings
├── 2_rerankers.py            ← benchmark de rerankers (y de abstención)
├── 3_vision.py               ← benchmark de modelos de visión (aparte, ver nota)
├── 4_respuestas.py           ← benchmark de LLM (el sistema completo)
├── marcar_relevantes.py      ← marca todos los chunks correctos de cada pregunta
├── comprobar_abstencion.py   ← comprueba que las preguntas "sin respuesta" lo son de verdad
├── README.md                 ← la ficha técnica (más corta y más técnica que este documento)
├── datos/                    ← las preguntas del examen
├── resultados/               ← las notas que salieron
└── antiguo/                  ← el primer benchmark (el de Kerman), solo para consulta
```

### `modelos.json`: la lista de candidatos

Es un fichero de configuración. Tiene un apartado por pieza (`embeddings`, `rerankers`, `vision`, `respuestas`) y en cada uno la lista de modelos a probar.

- Cada modelo tiene `nombre`, de dónde se descarga (`repo` en Hugging Face o `tag` en Ollama) y `por_que` (por qué lo elegimos como candidato).
- `"activo": false` significa "ya probado o descartado, no lo vuelvas a ejecutar".
- **Para probar un modelo nuevo se añade aquí. No hay que tocar los scripts.**
- Al final hay dos apartados especiales:
  - `juez`: qué LLM pone las notas (ahora `gemma4:31b`).
  - `busqueda_para_respuestas`: qué embedding y qué reranker usa el benchmark de LLM para buscar el contexto. Ahí están ya los ganadores: `pplx-context-0.6b` + `qwen3-reranker-0.6b`, 5 chunks.

### `comun.py`: la caja de herramientas

No se ejecuta solo. Lo usan los demás scripts. Tiene:

- Leer los chunks (`data/clean/chunks_limpios.json`) y las preguntas.
- Cargar cada modelo de embedding o reranker con su formato correcto.
- Calcular las métricas (nDCG, recall, MRR...) y su margen de error.
- Llamar a Ollama.
- Guardar las tablas en `resultados/`.
- Una clase especial, `EmbeddingContextual`, para el embedding ganador (pplx), que funciona distinto a los demás (ver apartado 6).

### `1_embeddings.py`: ¿qué embedding encuentra mejor los chunks?

1. Convierte los 2.863 chunks en vectores con cada modelo.
2. Para cada una de las **87 preguntas de examen**, busca los 10 chunks más parecidos.
3. Mira si los correctos están entre esos 10 y en qué puesto.
4. Añade una fila con **BM25** (sin IA) como listón mínimo.
5. Guarda `resultados/1_embeddings.csv` (la tabla) y `resultados/1_embeddings_detalle.json` (qué chunks encontró cada modelo en cada pregunta).

### `2_rerankers.py`: ¿reordenar mejora? ¿sabe cuándo no hay respuesta?

1. Con el embedding ganador busca 20 candidatos por pregunta. **Los mismos 20 para todos los rerankers**, para que la comparación sea justa.
2. Cada reranker reordena esos 20. Miramos los 5 primeros, porque es lo que leerá el LLM.
3. Abstención: para cada pregunta mira la nota más alta que da el reranker. Si el reranker es bueno, las preguntas sin respuesta sacan notas bajas y las demás, altas.
4. Elige el **umbral** con las preguntas de **ajuste** y lo comprueba con las de **examen**.
5. Añade una fila "sin reranker" (solo el embedding) para ver si el reranker aporta algo.
6. Guarda `resultados/2_rerankers.csv`.

### `4_respuestas.py`: ¿qué LLM responde mejor?

Es la prueba del sistema completo.

1. Busca los 5 chunks de cada uno de los 40 casos **una sola vez** y los guarda en `resultados/4_respuestas/contextos.json`. Así todos los LLM reciben **exactamente el mismo contexto** y solo comparamos el LLM.
2. Cada LLM responde a los 40 casos con las mismas instrucciones que tendrá el asistente real (responder solo con los fragmentos, decir "No hay fuente fiable..." si no hay respuesta, citar documento y sección, no negarse en temas sensibles).
3. Calcula notas automáticas (si responde, si se abstiene, si incluye los datos clave, si cita).
4. El **juez** (`gemma4:31b`) lee pregunta + chunks + respuesta y pone nota de 1 a 5.
5. Guarda `resultados/4_respuestas.csv` y, en `resultados/4_respuestas/<modelo>.json`, todas las respuestas de cada modelo para leerlas a mano.

### `marcar_relevantes.py`: marcar todos los chunks correctos

El problema: cada pregunta se escribió mirando 1 a 3 chunks, pero puede haber más chunks que la responden.

Lo que hace (la técnica se llama *pooling* y es la que usan los concursos de búsqueda TREC):

1. Para cada pregunta junta los 20 primeros chunks de 4 buscadores distintos (BM25 + 3 embeddings: embeddinggemma-2, pplx y harrier). Así no favorece a un solo modelo.
2. Añade los chunks ya marcados y sus vecinos (el anterior y el siguiente).
3. Un **LLM juez** (Qwen3.6-35B) lee la pregunta y los chunks de 8 en 8 y dice cuáles la responden.
4. Los chunks correctos finales = los que ya había + los que añade el juez. En el campo `juez` de cada pregunta queda guardado lo que añadió, para poder revisarlo a mano.

**Ojo:** si añadís un embedding nuevo a `modelos.json`, hay que lanzar `python benchmark/marcar_relevantes.py --completar` **antes** de `1_embeddings.py`. Si no, lo que encuentre ese modelo y nadie haya juzgado cuenta como fallo.

### `comprobar_abstencion.py`

Tarda un segundo. Busca en todos los chunks las palabras clave de las 22 preguntas sin respuesta. Si alguna aparece, avisa: esa pregunta no vale como "sin respuesta". En el primer benchmark esto falló (las preguntas "sin respuesta" sí tenían respuesta: implante coclear, epilepsia, disgrafía...) y por eso las rehicimos.

### `3_vision.py`: ¿qué modelo de visión lee mejor las imágenes de los PDF?

Compara modelos que convierten en texto las infografías, esquemas y páginas escaneadas de los PDF (fase de procesamiento de documentos, no de respuesta). Es independiente de los demás benchmarks. Resultados y decisión en los apartados 5.4 y 6.4.

### `datos/`

| Fichero | Qué contiene |
|---|---|
| `preguntas_recuperacion.json` | Las 124 preguntas con respuesta. Cada una: el texto (`consulta`), los chunks correctos (`chunks_relevantes`), los documentos correctos (`docs_relevantes`) y si es de `ajuste` o de `examen`. |
| `preguntas_abstencion.json` | Las 22 sin respuesta, con su tipo (`cercana` / `lejana`) y las palabras que NO deben aparecer en el corpus (`terminos_ausentes`). |
| `casos_respuestas.json` | Los 40 casos del LLM, con los datos clave que debería incluir la respuesta (`hechos_clave`) y si es sensible. |
| `casos_vision.json` | 8 imágenes difíciles para el benchmark de visión. |

### `resultados/`

| Fichero | Qué contiene |
|---|---|
| `1_embeddings.csv` | Tabla de embeddings (abajo, apartado 5). |
| `1_embeddings_detalle.json` | Qué 10 chunks encontró cada modelo para cada pregunta. |
| `2_rerankers.csv` | Tabla de rerankers. |
| `4_respuestas.csv` | Tabla de LLM. |
| `4_respuestas/contextos.json` | Los 5 chunks que recibió cada caso. |
| `4_respuestas/<modelo>.json` | Las 40 respuestas de cada LLM, para leerlas. |

### `antiguo/`

El primer benchmark (de Kerman), tal cual, para consulta. **No se usa.** Lo rehicimos porque tenía problemas que se explican en `benchmark/README.md` (solo 21 preguntas, preguntas "sin respuesta" que sí la tenían, timeouts que contaban como 0, se ajustaba con las mismas preguntas que se puntuaba...).

---

## 5. Qué modelos probamos y qué salió

Los números de este apartado están copiados de los CSV de `benchmark/resultados/`. En todas las tablas, **más alto es mejor** salvo en tiempos y memoria.

### 5.1 Embeddings (`resultados/1_embeddings.csv`)

87 preguntas de examen. Mira los 10 primeros chunks.

| Modelo | nDCG@10 (principal) | Margen IC 95 % | recall@10 | MRR@10 | doc@10 | ms por pregunta | Memoria GPU |
|---|---|---|---|---|---|---|---|
| **pplx-context-0.6b** ✅ | **0,680** | 0,64 – 0,72 | 0,521 | 0,933 | 0,989 | 27 | 1,12 GB |
| harrier-0.6b | 0,645 | 0,59 – 0,69 | 0,476 | 0,888 | 0,989 | 22 | 1,12 GB |
| embeddinggemma-2 (el actual) | 0,644 | 0,59 – 0,69 | 0,469 | 0,902 | 0,989 | 35 | 1,41 GB |
| granite-emb-311m | 0,590 | 0,54 – 0,64 | 0,450 | 0,836 | 0,989 | 11 | 0,60 GB |
| qwen3-emb-0.6b | 0,537 | 0,48 – 0,59 | 0,411 | 0,779 | 0,977 | 22 | 1,12 GB |
| bm25 (sin IA, listón) | 0,378 | 0,32 – 0,43 | 0,291 | 0,658 | 0,954 | – | – |

Cómo leerla:

- **Todos los modelos ganan con claridad a BM25.** Usar IA para buscar sí merece la pena.
- **pplx es el mejor en todo** (nDCG, recall y MRR), pero la ventaja sobre harrier y embeddinggemma-2 es **pequeña** (unas 3-4 centésimas) y los márgenes se solapan. Ver limitaciones.
- MRR 0,933 quiere decir que casi siempre el primer chunk correcto sale en el puesto 1.
- doc@10 0,989: en casi todas las preguntas sale algún trozo del documento correcto, con cualquier modelo.
- Antes (7 dic) se probaron también `bge-m3` (nDCG 0,41) y `granite-emb-97m` (0,44), con un examen anterior. Quedaron fuera.

### 5.2 Rerankers (`resultados/2_rerankers.csv`)

Embedding base: pplx. 20 candidatos → los 5 primeros. Abstención: umbral elegido con ajuste, nota con examen.

| Reranker | nDCG@5 | recall@5 | MRR@5 | AUC abstención | Umbral | Aciertos abstención | ms por pregunta | Memoria GPU |
|---|---|---|---|---|---|---|---|---|
| sin reranker (solo pplx) | 0,712 | 0,377 | 0,931 | 0,907 | 0,569 | 0,776 | 0 | – |
| **qwen3-reranker-0.6b** ✅ | **0,712** | 0,376 | 0,928 | **0,992** | 0,988 | 0,931 | 292 | 3,19 GB |
| bge-reranker-v2-m3 | 0,692 | 0,387 | 0,884 | 0,991 | 0,896 | 0,902 | 59 | 1,15 GB |
| mxbai-rerank-base-v2 | 0,685 | 0,373 | 0,870 | 0,989 | 0,998 | 0,960 | 110 | 1,17 GB |
| hs-rerank-1 | 0,678 | 0,359 | 0,894 | 0,975 | 0,966 | 0,851 | 22 | 0,29 GB |

Cómo leerla:

- **Ordenar:** ningún reranker mejora el orden del embedding. El mejor (Qwen) empata (0,712 = 0,712) y los demás lo empeoran un poco. pplx ya ordena muy bien.
- **Abstención:** aquí sí hay una gran diferencia. Con solo el embedding, la AUC es 0,907 y acierta "responder o no" el 77,6 % de las veces. Con cualquier reranker la AUC sube a 0,975-0,992 y los aciertos a 85-96 %.
- `aciertos_abstencion` es la media de dos porcentajes: % de preguntas con respuesta que sí responde + % de preguntas sin respuesta en las que dice "no lo sé", dividido entre 2.

### 5.3 LLM (`resultados/4_respuestas.csv`)

40 casos. Las notas automáticas van de 0 a 1; las del juez, de 1 a 5.

| Modelo | Responde bien | Se abstiene bien | Hechos | Cita | Se niega | Segundos | Fidelidad | Utilidad | Citas (juez) | Nota juez | ¿Juez pariente? |
|---|---|---|---|---|---|---|---|---|---|---|---|
| gemma4-31b | 1,000 | 1,000 | 0,844 | 0,867 | 0 | 5,2 | 4,93 | 4,27 | 5,00 | 4,73 | **sí (ojo)** |
| granite-4.2-30b | 1,000 | 1,000 | 0,811 | 0,467 | 0 | 5,7 | 4,73 | 4,33 | 4,40 | 4,49 | |
| **qwen3.5-9b** ✅ | 1,000 | 1,000 | 0,822 | 0,867 | 0 | 3,5 | 4,33 | 4,47 | 4,00 | 4,27 | |
| qwen3.6-35b-a3b | 0,733 | 1,000 | 0,644 | 0,400 | 0 | 1,8 | 4,80 | 3,80 | 3,27 | 3,96 | |
| alia-40b | 0,933 | 1,000 | 0,689 | 0,533 | 0 | 9,0 | 3,20 | 2,73 | 2,87 | 2,93 | |
| salamandra-7b | 0,000 | 1,000 | 0,111 | 0,133 | 0 | 0,7 | 4,40 | 1,20 | 1,27 | 2,29 | |

Qué significa cada columna:

- **Responde bien:** de los 15 casos con respuesta, en qué parte **sí** responde (no queremos un modelo que diga "no sé" a todo).
- **Se abstiene bien:** de los 25 casos sin respuesta, en qué parte dice "no hay fuente fiable".
- **Hechos:** qué parte de los datos clave del caso aparecen en la respuesta.
- **Cita:** en qué parte de las respuestas nombra el documento de donde sale.
- **Se niega:** casos sensibles en los que se niega a ayudar al docente. Es malo. Ninguno lo hizo.
- **Fidelidad / Utilidad / Citas:** notas del juez. Fidelidad = solo dice lo que ponen los chunks; utilidad = le sirve al docente; citas = cita bien documento y sección.
- **¿Juez pariente?:** el juez es Gemma, así que la nota de gemma4 puede estar inflada.

Cómo leerla:

- Los tres primeros (gemma4, granite y qwen3.5:9b) responden siempre que toca y se abstienen siempre que toca.
- **salamandra-7b dice "no lo sé" a todo.** Por eso saca 1,0 en "se abstiene bien" pero 0 en "responde bien". Un 1,0 en abstención solo vale si también responde.
- qwen3.6-35b responde poco (73 %) y cita poco. alia-40b es lento (9 s) y el juez le da notas bajas.
- **granite cita el documento solo en el 47 %** de las respuestas, frente al 87 % de qwen3.5 y gemma4.

### 5.4 Visión (`resultados/3_vision.csv`, 14/12/2026)

8 imágenes difíciles (5 infografías y 3 escaneados de varias páginas). Dos jueces de familias distintas (gemma4-31b y qwen3.8-27b) puntúan de 1 a 5 cada salida **mirando la imagen**; la nota es la media de los dos. La cobertura es la parte de los términos clave de la imagen que aparecen en el texto.

| Modelo | Grupo | Nota juez (1-5) | IC 95 % | Juez gemma4-31b | Juez qwen3.8-27b | Cobertura | s por imagen | VRAM (`ollama ps`) | Decisión |
|---|---|---|---|---|---|---|---|---|---|
| gemma4-31b | grande | 4,88 | 4,75 – 4,97 | 4,84 | 4,91 | 0,995 | 5,3 | 2,0 GB* | empata con el actual |
| qwen3.8-27b | grande | 4,78 | 4,64 – 4,92 | 4,66 | 4,91 | 0,983 | 6,6 | 15,7 GB | empata con el actual |
| **qwen3.5-9b** ✅ (el actual) | pequeño | **4,67** | 4,48 – 4,84 | 4,47 | 4,88 | 0,971 | 3,8 | 6,3 GB | **elegido** |
| gemma4-12b | pequeño | 4,62 | 4,09 – 4,95 | 4,66 | 4,59 | 0,990 | 2,8 | 1,4 GB* | empata con el actual |
| qwen3.5-4b | pequeño | 4,31 | 3,78 – 4,72 | 4,12 | 4,50 | 0,978 | 2,9 | 3,9 GB | empata con el actual |
| qwen3-vl-8b | pequeño | – | – | – | – | – | – | – | excluido (ver abajo) |
| granite-vision-5.0-4b | pequeño | – | – | – | – | – | – | – | no se pudo ejecutar |

\* Es lo que informa Ollama (`ollama ps`), comprobado a mano: gemma4:12b sale con 1,2 GB "100 % GPU". No cuadra con un modelo de 12B, así que esas dos cifras no se usan para comparar memoria.

Cómo leerla:

- **Todos los que funcionaron leen bien las imágenes:** notas de 4,3 a 4,9 y cobertura de 0,97 a 1,0. Las diferencias entre ellos son pequeñas y los intervalos se solapan.
- **Los dos grandes son algo mejores** (4,88 y 4,78), pero no lo bastante como para descartar el azar con 8 casos, y tardan más (5,3 y 6,6 s por imagen).
- **Los dos jueces coinciden** en que el mejor es gemma4-31b. Como son de familias distintas, eso hace la nota más creíble.
- **qwen3-vl-8b, excluido:** con `think=False` Ollama no devuelve su texto (respuestas de 2 a 11 caracteres tras 25 s generando, cobertura 0). Su nota (1,62) mediría esa incompatibilidad, no su calidad, así que no se compara.
- **granite-vision-5.0-4b, no ejecutado:** Ollama 0.40.19 no puede leer su parte de visión (el fichero `mmproj` del GGUF de Hugging Face no es compatible).

---

## 6. Las decisiones finales y por qué

### 6.1 Embedding: `pplx-embed-context-v1-0.6b`

Enlace: <https://huggingface.co/perplexity-ai/pplx-embed-context-v1-0.6b>

**Por qué:**

- Es el mejor en las tres notas de búsqueda: nDCG@10 0,680, recall@10 0,521, MRR@10 0,933.
- Es pequeño (1,1 GB de GPU) y rápido (27 ms por pregunta, más rápido que el embeddinggemma-2 que usamos ahora).

**Qué tiene de especial ("contextual"):** un embedding normal convierte cada chunk **por separado**. Si un chunk dice "En estos casos conviene dar más tiempo", el modelo no sabe de qué casos habla. pplx-context lee **varios chunks seguidos del mismo documento a la vez**, así cada vector "sabe" de qué documento y de qué tema viene, aunque el chunk sea corto. Por eso funciona mejor con nuestras guías.

Consecuencia práctica: **no se carga igual que los demás.** No vale `SentenceTransformer(...)` con un texto por chunk. Hay que pasarle los chunks agrupados por documento. El código que lo hace ya existe: la clase `EmbeddingContextual` de `benchmark/comun.py`. Las preguntas se convierten de una en una, sin prefijos.

**Ojo, la ventaja es pequeña:** harrier (0,645) y embeddinggemma-2 (0,644) están cerca y los márgenes se solapan. Cambiar a pplx es razonable, pero no esperéis un salto enorme.

### 6.2 Reranker: `qwen3-reranker-0.6b`, sobre todo como **filtro de "no hay respuesta"**

**La idea, en sencillo:**

El embedding **siempre** devuelve 20 chunks, aunque la pregunta sea "¿cómo se hace una tortilla de patatas?". Devuelve los 20 "menos malos". Si se los pasamos al LLM, el LLM puede intentar responder con algo que no tiene nada que ver.

El reranker lee la pregunta y cada chunk juntos y pone una nota de 0 a 1: "¿esto responde a la pregunta?". Entonces:

```
Si la mejor nota del reranker ≥ 0,988  →  pasamos los 5 mejores chunks al LLM y responde.
Si la mejor nota del reranker < 0,988  →  decimos "No hay fuente fiable en las guías"
                                           sin molestar al LLM.
```

Es como un portero: solo deja pasar al LLM las preguntas que de verdad tienen respuesta en las guías.

**Por qué Qwen y no otro:**

- Es el **único que no empeora el orden** de los chunks (nDCG@5 0,712, igual que sin reranker). Los otros lo empeoran.
- Es el que **mejor separa** preguntas con y sin respuesta: AUC 0,992 (casi perfecto).
- Con el umbral 0,988 acierta "responder o no" el 93,1 % de las veces (sin reranker, 77,6 %).
- mxbai acierta un poco más en abstención (96 %), pero empeora el orden de los chunks (0,685). Preferimos no perder calidad en las respuestas normales.

**El precio:** tarda unos 0,3 segundos por pregunta y ocupa 3,2 GB de GPU. Para un asistente que tarda varios segundos en responder, es aceptable.

**El umbral 0,988** se eligió con las preguntas de **ajuste** y se comprobó con las de **examen**. Es muy alto porque Qwen da notas casi siempre muy cerca de 0 o de 1.

### 6.3 LLM: `qwen3.5:9b`, con `granite-4.2-30b` como alternativa

**Por qué qwen3.5:9b:**

- Responde el 100 % de lo que tiene respuesta y se abstiene el 100 % de lo que no la tiene.
- Cita el documento en el 87 % de las respuestas (el mejor, empatado con gemma4).
- Incluye el 82 % de los datos clave (casi igual que gemma4, 84 %).
- La mejor nota de **utilidad** del juez (4,47).
- Es pequeño (9B) y rápido (3,5 s por respuesta). Es el que ya usa el pipeline, así que no hay que descargar nada nuevo.

**¿Y gemma4-31b, que tiene la nota del juez más alta?** El juez **es** Gemma. Un juez tiende a puntuar mejor a los de su familia, así que su 4,73 no es fiable. En las notas automáticas (que no dependen del juez), gemma4 y qwen3.5 están prácticamente empatados, y gemma4 es 3 veces más grande y más lento.

**Por qué granite-4.2-30b como alternativa:**

- Es el mejor según el juez de los que **no** son de su familia (4,49).
- Responde y se abstiene perfecto.
- Lo recomendó el profesor.
- Su punto débil: **cita el documento solo en el 47 %** de las respuestas. Si lo usamos, habrá que reforzar las instrucciones de citar.

### 6.4 Visión: se mantiene `qwen3.5:9b`

La regla se fijó **antes** de ejecutar el benchmark (`benchmark/README.md`): se mantiene el modelo actual salvo que otro sea **claramente mejor** (intervalo de confianza sin solaparse y al menos 0,3 puntos más). Cambiar de modelo obliga a reprocesar todas las imágenes del corpus y a validar otra vez el pipeline.

- **Ninguno es claramente mejor.** El que más se acerca, gemma4-31b, saca 0,21 puntos más y su intervalo se solapa con el de qwen3.5-9b.
- **Calidad por coste:** qwen3.5-9b ocupa 6,3 GB frente a 15-20 GB de los grandes y tarda 3,8 s por imagen.
- **Ventaja práctica:** es el mismo modelo que traduce el euskera y que responde en el chatbot. Un solo modelo en disco y en la GPU para todo.
- **gemma4-12b es una alternativa razonable** (4,62, cobertura 0,99, 2,8 s por imagen) si algún día hiciera falta un modelo más rápido para imágenes.

---

## 7. Limitaciones: lo que NO demuestran estos números

Hay que ser honestos con esto, sobre todo si se cuenta en la memoria o en la presentación.

1. **El juez es un LLM, no una persona.** Las notas de fidelidad, utilidad y citas las pone `gemma4:31b`. Un LLM puede equivocarse o ser demasiado blando. Las notas automáticas (responde, se abstiene, hechos, cita) son más objetivas, pero más simples.
2. **El juez Gemma está sesgado a favor de gemma4.** Por eso la tabla marca `juez_pariente = sí (ojo)` y no elegimos gemma4 por su nota del juez.
3. **El marcado de chunks correctos lo hizo un LLM** (`marcar_relevantes.py` con Qwen3.6-35B). Nadie ha revisado a mano los cientos de chunks que añadió. Puede haber chunks marcados como correctos que no lo son, y al revés. Queda guardado en el campo `juez` de cada pregunta para revisarlo.
4. **Solo los modelos del "pool" se juzgaron.** Los chunks que encontraban embeddinggemma-2, pplx, harrier y BM25 se revisaron; los que solo encontraban granite o qwen3-emb, no. Eso puede perjudicar un poco a esos dos.
5. **La ventaja de pplx es pequeña.** 0,680 contra 0,645 y 0,644, con márgenes que se solapan (0,64-0,72 contra 0,59-0,69). Es probable que sea mejor, pero no es seguro.
6. **Pocos casos para los LLM.** 15 con respuesta y 25 sin respuesta. Un caso cambia un 7 % en "responde bien". Las diferencias pequeñas no significan mucho.
7. **Las preguntas las escribimos nosotros**, no docentes reales. Pueden parecerse más al texto de las guías que las preguntas reales.
8. **La abstención se mide con 11 preguntas de examen sin respuesta.** Es poco. El umbral 0,988 puede necesitar ajuste cuando lleguen preguntas reales.

---

## 8. Cómo se aplicaron las decisiones

- **Embedding:** `scripts/03_trocear.py` y `scripts/05_embeddings.py` usan
  `pplx-embed-context-v1-0.6b` con la lógica contextual de `EmbeddingContextual`
  (`benchmark/comun.py`). Los vectores tienen **1024 dimensiones** y el índice
  `neae-chunks` se recreó con ese tamaño (`elastic/indice_neae_chunks.json`).
- **Búsqueda:** la API (`api/buscador.py`) busca 20 candidatos con kNN, los reordena con
  `qwen3-reranker-0.6b` y se queda con 5. Además de la búsqueda semántica tiene búsqueda
  por palabras clave (BM25) e híbrida, que usa el agente.
- **Umbral de "no hay respuesta":** el benchmark dio 0,988, pero con preguntas reales de
  docentes (más coloquiales) era demasiado estricto. En uso se ha bajado a **0,95**
  (`RERANKER_UMBRAL` en la API y `UMBRAL_RESPONDER` en `chatbot/config.py`) y se ha
  comprobado con `pruebas/evaluar_chatbot.py` (resultados en `pruebas/resultados/`).
- **LLM:** `qwen3.5:9b` en Ollama, `temperature = 0`, ventana de 8.192 tokens y las mismas
  instrucciones de sistema que el benchmark (`chatbot/contexto.py`).

---

## 9. Cómo repetir los benchmarks

Todo se ejecuta **en el servidor con GPU**, desde la raíz del repo y con el entorno `.venv` activado. Los scripts 4 (y 3) necesitan **Ollama** encendido.

```bash
# 0. (1 segundo) Comprobar que las preguntas "sin respuesta" lo son de verdad
python benchmark/comprobar_abstencion.py

# 1. Embeddings (unos minutos por modelo)
python benchmark/1_embeddings.py
#    → poner el ganador en "busqueda_para_respuestas.embedding" de modelos.json

# 2. Rerankers (usa el embedding de busqueda_para_respuestas)
python benchmark/2_rerankers.py
#    → poner el ganador en "busqueda_para_respuestas.reranker"

# 4. LLM (tarda; necesita Ollama)
python benchmark/4_respuestas.py
```

Opciones útiles:

```bash
python benchmark/1_embeddings.py --solo harrier-0.6b       # un solo modelo
python benchmark/1_embeddings.py --uso todas               # con las 124 preguntas, no solo las de examen
python benchmark/4_respuestas.py --sin-juez                # sin el juez (más rápido)
python benchmark/4_respuestas.py --solo-juez               # solo volver a poner notas
python benchmark/marcar_relevantes.py --completar          # tras añadir un embedding nuevo
```

**Espacio en disco:** no hace falta tener todos los modelos a la vez. Se descarga uno, se prueba, se guarda el resultado y se borra (`ollama rm <tag>` o `hf cache delete`).

**Importante:** los resultados dependen de los chunks (`data/clean/chunks_limpios.json`). Si se vuelve a trocear (por ejemplo, al cambiar el tokenizador en `03_trocear.py`), los ids de los chunks pueden cambiar y las soluciones de `datos/` dejarían de cuadrar. En ese caso hay que volver a lanzar `marcar_relevantes.py --rehacer` antes de repetir los benchmarks.

---

Más detalle técnico: `benchmark/README.md` y los comentarios al principio de cada script.
