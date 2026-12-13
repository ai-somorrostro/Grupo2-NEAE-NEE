# Benchmarks: cómo elegimos los modelos del sistema RAG

El asistente funciona así:

```
pregunta del docente
   └─► 1. EMBEDDING: busca los 20 chunks más parecidos
         └─► 2. RERANKER: los reordena y se queda con los 5 mejores
               └─► 4. LLM: escribe la respuesta citando esos 5 chunks

(antes, al preparar los datos)  3. VISIÓN: convierte en texto las infografías de los PDFs
```

Cada pieza es un modelo, y para cada pieza hay un benchmark que compara varios
modelos con **nuestros** documentos y **nuestras** preguntas. Los rankings de internet
(como MTEB) sirven para elegir candidatos, pero la decisión sale de aquí.

## Ficheros

| Fichero | Qué es |
|---|---|
| `modelos.json` | La lista de modelos a comparar. Para probar uno nuevo se añade aquí; no hay que tocar los scripts. |
| `comun.py` | Funciones compartidas: leer datos, métricas, buscar, llamar a Ollama, guardar resultados. |
| `1_embeddings.py` | ¿Qué embedding encuentra mejor los chunks correctos? |
| `2_rerankers.py` | ¿Reordenar mejora? ¿El reranker sabe cuándo NO hay respuesta? |
| `3_vision.py` | ¿Qué modelo de visión da más calidad por lo que cuesta describiendo infografías? |
| `3_vision_grafico.py` | Gráfico calidad frente a coste (VRAM y segundos) del benchmark de visión |
| `4_respuestas.py` | ¿Qué LLM responde mejor, cita bien y dice "no lo sé" cuando toca? |
| `comprobar_abstencion.py` | Demuestra que las preguntas "sin respuesta" de verdad no están en los documentos. |
| `datos/` | Preguntas y casos de prueba (ver abajo). |
| `resultados/` | Lo que sale: un CSV por benchmark y las salidas de cada modelo para leerlas. |
| `antiguo/` | Los scripts y resultados del primer benchmark (Kerman), para consulta. |

## Datos de prueba (`datos/`)

| Fichero | Contenido |
|---|---|
| `preguntas_recuperacion.json` | Preguntas CON respuesta y qué chunks la responden. Cada una lleva `"uso": "ajuste"` o `"examen"`. |
| `preguntas_abstencion.json` | 22 preguntas SIN respuesta en el corpus: 15 "cercanas" (temas de salud o FP que no tratan las guías) y 7 "lejanas" (nada que ver). |
| `casos_vision.json` | 8 imágenes difíciles (infografías, esquemas y páginas escaneadas) con sus términos clave. |
| `casos_respuestas.json` | 40 casos para el LLM: 10 normales, 5 de temas sensibles y 25 sin respuesta. |

**Ajuste y examen.** Si decidimos algo (por ejemplo, la nota mínima del reranker para
responder) mirando unas preguntas, esas preguntas ya no sirven para dar la nota final:
saldría demasiado buena. Por eso se decide con las de *ajuste* y se puntúa con las de *examen*.

## Cómo se ejecuta

En el servidor con GPU, desde la raíz del repo y con el `.venv` activado:

```bash
python benchmark/comprobar_abstencion.py   # 1 segundo: comprueba las preguntas sin respuesta
python benchmark/1_embeddings.py           # unos minutos por modelo
python benchmark/2_rerankers.py            # usa el embedding de "busqueda_para_respuestas"
python benchmark/3_vision.py               # necesita Ollama; tarda (modelos grandes)
python benchmark/3_vision_grafico.py       # 1 segundo: gráfico HTML a partir del CSV
python benchmark/4_respuestas.py           # necesita Ollama; tarda
```

Orden recomendado: 1 → poner el ganador en `busqueda_para_respuestas.embedding` de
`modelos.json` → 2 → poner el ganador en `busqueda_para_respuestas.reranker` → 4.
El 3 es independiente.

**Espacio en disco.** El contenedor tiene 250 GiB. No hace falta tener todos los modelos a
la vez: se descarga uno, se prueba, se guarda el resultado y se borra
(`ollama rm <tag>` o `hf cache delete`).

## Cómo leer los resultados

**Búsqueda (1 y 2)**, sobre los k primeros chunks (10 en embeddings, 5 en rerankers):

| Métrica | Qué significa | Mejor |
|---|---|---|
| `ndcg@k` | Nota global del orden: aciertos arriba valen más. **Es la principal.** | 1 |
| `recall@k` | Parte de los chunks correctos que aparecen | 1 |
| `mrr@k` | Lo arriba que sale el primer correcto (1 = el primero; 0,5 = el segundo) | 1 |
| `doc@k` | % de preguntas en las que sale algo del documento correcto | 1 |
| `ic95_ndcg` | Margen de la nota. Si dos modelos se solapan, la diferencia puede ser casualidad | estrecho |
| `auc_abstencion` | Probabilidad de que una pregunta con respuesta saque más nota que una sin respuesta | 1 (0,5 = azar) |
| `umbral` | Nota mínima del reranker para responder (elegida con las preguntas de ajuste) | — |
| `aciertos_abstencion` | % de veces que ese umbral acierta si responder o decir "no lo sé" (preguntas de examen) | 1 |

La línea `bm25 (palabras clave)` es un buscador sin IA y `sin reranker` es el embedding
solo: un modelo que no les gane no merece la pena.

**Visión (3)**: no buscamos solo el mejor, sino **el que da más calidad por lo que cuesta**.
Se comparan dos grupos de `modelos.json`:

| Grupo | Modelos | Para qué |
|---|---|---|
| pequeños (4–12B) | qwen3.5-9b (el del pipeline), qwen3.5-4b, qwen3-vl-8b, gemma4-12b, granite-vision-5.0-4b | Rivales directos |
| grandes (27–31B) | gemma4-31b, qwen3.8-27b | Techo: cuánta calidad se pierde por usar uno pequeño |

Columnas: `casos_ok` (los fallos se cuentan aparte, no como un 0), `nota_juez` (1 a 5) con su
`ic95_nota`, la nota de cada juez por separado (`nota_gemma4_31b`, `nota_qwen38_27b`), los
aspectos (`fidelidad`, `completitud`, `relaciones`, `espanol`), `cobertura` (términos clave
que aparecen), `seg_por_imagen` y `vram_gb` (lo que ocupa en la GPU según `ollama ps`).

**Dos jueces de familias distintas** (`jueces_vision` en `modelos.json`) puntúan **todas** las
salidas viendo la imagen. Cada uno puede ser blando con su familia (Gemma con Gemma, Qwen con
Qwen); como los dos puntúan a todos, la media compensa ese sesgo. Si los dos jueces no coinciden
en quién es el mejor, el script lo avisa.

**Regla de decisión (fijada ANTES de ejecutar, no se cambia al ver los resultados):**
1. Se descartan los modelos que fallan algún caso.
2. **Se mantiene el modelo actual del pipeline (qwen3.5-9b) salvo que otro sea claramente
   mejor**, es decir, que su `ic95_nota` quede entero por encima del de qwen3.5-9b (no se
   solapan) **y** que su nota supere a la de qwen3.5-9b en **al menos 0,3 puntos**. Motivo: cambiar de modelo no sale gratis, porque obliga a reprocesar todas las
   imágenes del corpus y volver a validar el pipeline. Con 8 casos, diferencias pequeñas
   pueden ser casualidad; solo merece la pena cambiar por una mejora clara.
3. Si algún modelo sí es claramente mejor, se aplica calidad-precio: entre los que quedan a
   **≤ 0,3 puntos** de la mejor nota, **se elige el que menos VRAM usa** (si empatan, el más
   rápido).

La columna `decision` marca el `ELEGIDO` y, para los demás, si son `claramente mejor`,
`claramente peor` o `empata con el actual`. El script imprime también por qué se eligió.

Más salidas: `3_vision_por_caso.csv` (nota de cada modelo en cada caso, para ver si un modelo
gana solo por un caso), `3_vision.html` (gráfico) y `resultados/3_vision/<modelo>/` (los textos).

**Revisión a ciegas:** `python benchmark/3_vision.py --revision-ciega` copia las salidas de
cada caso como `A.md`, `B.md`... sin decir de qué modelo son. Se puntúan a mano en
`plantilla_notas.csv` mirando la imagen y **después** se abre `clave.json` para comparar con
los jueces. Si coincidimos con ellos, la nota del juez es creíble.

**Antes de ejecutar** comprobar que cada modelo carga con la visión: `ollama run <tag>` con una
imagen. Si un tag de Ollama no existe, el script prueba su `alternativa_tag` (GGUF de Hugging
Face); en los GGUF de unsloth hace falta que el repo traiga el fichero `mmproj` de visión.

**Respuestas (4)**: `responde_bien` (contesta cuando hay respuesta), `abstiene_bien` (dice
"no hay fuente fiable" cuando no la hay), `hechos` (datos clave que incluye), `cita` (nombra
el documento), `se_niega` (se niega a ayudar en un tema sensible: malo) y la nota del juez
(`fidelidad`, `utilidad`, `citas`).

**El juez** es otro LLM (`juez` en `modelos.json` para respuestas, `jueces_vision` para visión).
En visión **ve la imagen**; en respuestas lee los chunks. En respuestas, si es de la misma familia que el modelo evaluado, la tabla lo marca con
`juez_pariente`, porque puede puntuarlo de forma más blanda.

## Qué se corrigió respecto al primer benchmark

| Problema | Arreglo |
|---|---|
| Las preguntas "sin respuesta" del reranker sí tenían respuesta (implante coclear, epilepsia, disgrafía...) | 22 preguntas nuevas, comprobadas con `comprobar_abstencion.py` |
| Qwen3.6-27B salió castigado por timeouts en visión | Calentamiento antes de medir, 2 reintentos, y los fallos se cuentan aparte |
| El juez de visión comparaba con la salida del modelo antiguo y a veces no veía la imagen | El juez siempre ve todas las imágenes y no recibe ninguna "referencia" |
| Los términos clave de visión salían de lo que escribió el modelo antiguo, así que todos sacaban ~97 % | 144 términos rehechos mirando las imágenes (todos los textos importantes) |
| Se ajustaba con las mismas preguntas con las que se puntuaba | Preguntas separadas en *ajuste* y *examen* |
| 6 scripts (casi 6.000 líneas), dos versiones de cada uno y el reranker dependía del script viejo | 4 scripts cortos + `comun.py` |
| Diferencias pequeñas entre modelos se tomaban como reales | Intervalo de confianza (`ic95_ndcg`) en la tabla |
| `chroma_db` subido a git (56 MB, roto) y `data/interim/` ignorado por error | Fuera de git; los vectores van a `benchmark/cache/` (ignorado) |

## Pendiente

- Ampliar `preguntas_recuperacion.json` a 50-100 preguntas y marcar **todos** los chunks que
  responden a cada una (ahora solo hay 1-3, y eso castiga a modelos que encuentran otros
  chunks igual de buenos).
- Rellenar `modelos.json` con los candidatos elegidos: **una lista corta** (Nahia quiere menos
  modelos que los ~45 de la guía inicial), sin modelos de euskera ni de relleno.
