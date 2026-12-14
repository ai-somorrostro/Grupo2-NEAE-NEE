# Estrategia de inferencia local

Todo el sistema se ejecuta **en local**, en el servidor del clúster con una GPU de 40 GB. No
se llama a ninguna API externa: ni para procesar los documentos ni para responder al docente.
Así, los documentos y las preguntas no salen del centro, el coste no depende del uso y el
sistema funciona aunque falle internet.

El sistema tiene dos fases con necesidades distintas:

| | Fase 1 · Procesamiento de documentos | Fase 2 · Recuperación y respuesta |
|---|---|---|
| Cuándo | De vez en cuando (al llegar documentos nuevos), por lotes | Cada vez que un docente pregunta |
| Qué importa | Calidad de lo que se extrae; el tiempo importa poco | Tiempo de respuesta, y que quepa en la GPU sin estorbar |
| Quién lo lanza | El pipeline (`scripts/`, orquestado con Prefect) | La API (`api/`, contenedor `neae-api`) y Ollama |
| Modelos en GPU | Uno detrás de otro, se cargan y se liberan | Siempre cargados (precarga al arrancar) |

Los modelos se eligieron con los benchmarks de [`benchmarks.md`](benchmarks.md) y
`benchmark/`; aquí se explica **cómo** se ejecutan y por qué así.

---

## 1. Fase de procesamiento de documentos

### 1.1 Qué modelo hace cada paso

| Paso | Script | Modelo | Dónde corre | Medido en la última ejecución |
|---|---|---|---|---|
| Convertir PDF/Word con texto | `02_convertir.py` (ruta `normal`) | Docling, **sin IA generativa** | CPU | 178 documentos, 1,1 s de media |
| Convertir escaneados e imágenes | `02_convertir.py` (ruta `vlm`) | `qwen3.5:9b` con visión (Ollama) | GPU | 12 documentos, 5,0 s de media |
| ¿La imagen de un PDF es útil o decoración? | `02b_clasificar_imagenes.py` | `Cloudflare/clef-flash` (9B, BF16) | GPU, ~20 GB | 555 imágenes, 0,24 s por imagen → 17 extraer, 12 revisar, 526 descartar |
| Sacar el contenido de las imágenes útiles | `02c_extraer_imagenes.py` | `qwen3.5:9b` con visión | GPU | 20 imágenes: transcripción 4,5 s, descripción 5,1 s |
| Traducir documentos en euskera | `02d_traducir_euskera.py` | `qwen3.5:9b` | GPU | Trozos de 2.500 caracteres, contexto 8.192 |
| Trocear | `03_trocear.py` | Solo el *tokenizador* del modelo de embeddings | CPU | — |
| Embeddings | `05_embeddings.py` | `pplx-embed-context-v1-0.6b` (BF16) | GPU, ~1,1 GB | 2.863 fragmentos en 228 ventanas: 87,7 s |

### 1.2 Decisiones

**Usar IA solo donde hace falta.** El 94 % de los documentos convertidos (178 de 190) tienen texto y se
convierten con Docling en la CPU, sin modelo generativo: es más rápido y no inventa nada. El
modelo de visión solo entra en lo que Docling no puede leer: escaneados, infografías y
esquemas.

**Un filtro barato antes que el modelo caro.** Los PDF tienen 555 imágenes, y la mayoría son
logotipos e iconos. Primero se descartan por tamaño, sin modelo. Después Clef-flash, un
clasificador que responde con probabilidades en 0,24 s, decide cuáles merecen pasar por el
modelo de visión (unos 5 s cada una). Solo pasan 17, más 12 que se revisan a mano. Pasarlas
todas por el modelo de visión habría costado unos 45 minutos y habría llenado el índice de
texto inútil ("logotipo del Gobierno Vasco").

**Una imagen con texto se transcribe; un esquema se describe.** Clef dice si la imagen tiene
texto legible. Si lo tiene (infografía, tabla), se pide una transcripción literal; si es un
esquema o un gráfico, una descripción de su contenido. Son dos prompts distintos, porque
pedir "transcribe" a un esquema sin texto da una respuesta vacía, y pedir "describe" a una
tabla pierde datos.

**Un modelo cada vez en la GPU.** Clef-flash ocupa unos 20 GB en BF16. No se ejecuta a la
vez que el modelo de visión (lo avisa el propio script): primero se clasifican todas las
imágenes, se libera la GPU y después se extraen. Por eso es un pipeline por pasos y no un
único proceso que lo haga todo por imagen.

**Un mismo modelo para tres tareas.** `qwen3.5:9b` convierte escaneados, lee imágenes y
traduce, y además es el LLM del chatbot. Al ser el mismo modelo, Ollama no tiene que cargar
otro, y en el disco y en la GPU hay un modelo de 9B en vez de tres.

**Respuestas reproducibles.** Todas las llamadas usan temperatura 0 y `think=False`: el
mismo documento da el mismo texto y no se gastan tokens "pensando". Por si algún cliente de
Ollama antiguo no lo respeta, se borra cualquier `<think>...</think>` de la salida.

**Embeddings por documento y en lotes pequeños.** El modelo de embeddings es *contextual*:
codifica juntos los fragmentos de un mismo documento, en ventanas de hasta 6.000 tokens, para
que cada vector "sepa" de qué documento viene. Va en BF16 (la mitad de memoria que FP32, sin
pérdida apreciable) y en lotes de 2 ventanas, que cabe con holgura; si faltara memoria, se
baja a 1 con `--batch 1`. Todo el corpus tarda menos de un minuto y medio.

**Incremental.** Cada paso solo procesa lo que ha cambiado: los documentos ya convertidos no
se reconvierten (salvo con `--todo`) y los vectores de un documento se reutilizan si sus
fragmentos y el modelo no han cambiado. Un documento nuevo no obliga a rehacer todo el
corpus.

**Sin GPU, se puede.** Si no hay GPU, los embeddings pasan a CPU en FP32. Es más lento, pero
el pipeline no se rompe. El modelo de visión y Clef-flash sí necesitan GPU: con CPU serían
inviables para el corpus completo.

---

## 2. Fase de recuperación y respuesta

### 2.1 Qué modelo interviene en cada pregunta

| Paso | Modelo | Dónde corre | Coste por pregunta (benchmark) |
|---|---|---|---|
| Convertir la pregunta en vector | `pplx-embed-context-v1-0.6b` (BF16) | API, GPU, ~1,1 GB | 27 ms |
| Búsqueda vectorial y por palabras clave | Elasticsearch (kNN coseno + BM25) | Clúster de Elasticsearch | — |
| Reordenar y decidir si hay respuesta | `Qwen3-Reranker-0.6B` (BF16) | API, GPU, ~3,2 GB | ~0,3 s (30 candidatos) |
| Elegir herramientas (agente) y redactar | `qwen3.5:9b` (Ollama, Q4, contexto 8.192) | Ollama en el anfitrión, GPU | 3,5 s la respuesta |

De principio a fin, con el agente, la evaluación de 48 preguntas da **5,3 s de media** por
pregunta ([`pruebas/resultados/evaluacion_agente.md`](../pruebas/resultados/evaluacion_agente.md)).

### 2.2 Decisiones

**Los modelos pequeños, siempre cargados.** El embedding y el reranker (unos 4,3 GB entre
los dos) se cargan al arrancar la API y se quedan en la GPU. La primera pregunta no paga la
carga, y no compiten con nada: son pequeños.

**El reranker como portero.** Es el paso que más decide la calidad: de los 30 candidatos de
Elasticsearch se queda con los mejores y, si el mejor no llega a 0,95, el sistema responde
"no encuentro esa información" **sin que el LLM redacte nada**: el LLM no tiene ocasión de
inventar. (El agente sí usa el LLM para probar otras búsquedas antes de rendirse, así que una
pregunta sin respuesta tarda lo mismo que una con respuesta: 5,5 s de media en la evaluación.)

**Un LLM de 9B cuantizado, y no uno de 30B.** En el benchmark, `qwen3.5:9b` responde y se
abstiene igual de bien que gemma4-31b y granite-4.2-30b, cita más que granite y tarda 3,5 s
frente a 5,2-5,7 s. Cuantizado a 4 bits ocupa unos 6,6 GB de pesos: deja sitio en la GPU
para los demás modelos y para el procesamiento de documentos.

**Contexto de 8.192 tokens.** Es lo que necesita: instrucciones, 5 fragmentos y la traza del
agente caben de sobra. Ollama, si no se le dice nada, reserva 32K de contexto, que ocupa más
memoria (la caché de atención crece con el contexto) y puede sacar parte del modelo de la GPU.
Con 8.192, el modelo cabe entero y va a la velocidad de la GPU.

**Sin "pensar" y a temperatura 0.** `think=False` ahorra cientos de tokens por respuesta (es
lo que más tiempo cuesta) y la temperatura 0 hace que la misma pregunta dé la misma
respuesta, algo importante para poder evaluar y auditar.

**Bucle del agente acotado.** Como mucho 4 pasos y 3 herramientas por paso. El coste de una
pregunta tiene un techo conocido, aunque el modelo se equivoque.

**La API y Ollama, separados.** La API (contenedor `neae-api`) tiene el embedding y el
reranker; Ollama, el LLM. El contenedor llega a Ollama por `OLLAMA_HOST`, así que se puede
cambiar de LLM, o moverlo a otra máquina, sin reconstruir la API.

---

## 3. Presupuesto de la GPU (40 GB)

| Modelo | Fase | Memoria aproximada | ¿Cuándo está cargado? |
|---|---|---|---|
| `pplx-embed-context-v1-0.6b` | 1 y 2 | 1,1 GB | Siempre (API); en la fase 1, mientras dura el paso 05 |
| `Qwen3-Reranker-0.6B` | 2 | 3,2 GB | Siempre (API) |
| `qwen3.5:9b` (Q4) | 1 y 2 | 6,3 GB (medido en el benchmark de visión) | Mientras Ollama lo mantiene tras la última llamada |
| `Cloudflare/clef-flash` (BF16) | 1 | ~20 GB | Solo durante el paso 02b |

- **Uso normal (chatbot en marcha):** unos 11 GB. Queda margen para otros usuarios de la GPU.
- **Pico (clasificación de imágenes con el chatbot en marcha):** unos 31 GB. Cabe, pero es
  el motivo de no ejecutar el paso 02b a la vez que el 02c ni que otro modelo grande.
- Los benchmarks de modelos grandes (27-31B, ~20 GB cada uno) se hacen con la API parada,
  para que la medida de memoria y de tiempo sea solo la del modelo probado.

---

## 4. Comparativa de modelos de visión (fase 1)

Benchmark `benchmark/3_vision.py` (14/12/2026): 8 imágenes difíciles (infografías y
escaneados), dos jueces de familias distintas que puntúan mirando la imagen. Detalle y
lectura en [`benchmarks.md`](benchmarks.md#54-visión-resultados3_visioncsv-14122026).

| Modelo | Nota (1-5) | IC 95 % | s por imagen | VRAM |
|---|---|---|---|---|
| gemma4-31b | 4,88 | 4,75 – 4,97 | 5,3 | (dato de Ollama no fiable) |
| qwen3.8-27b | 4,78 | 4,64 – 4,92 | 6,6 | 15,7 GB |
| **qwen3.5-9b** (elegido) | **4,67** | 4,48 – 4,84 | 3,8 | 6,3 GB |
| gemma4-12b | 4,62 | 4,09 – 4,95 | 2,8 | (dato de Ollama no fiable) |
| qwen3.5-4b | 4,31 | 3,78 – 4,72 | 2,9 | 3,9 GB |

**Decisión: se mantiene `qwen3.5:9b`.** Ningún modelo es claramente mejor según la regla
fijada antes de ejecutar (intervalo sin solapar y +0,3 puntos); los grandes ganan por poco y
ocupan entre dos y tres veces más GPU. Además es el mismo modelo que traduce y que responde en
el chatbot, así que todo el sistema funciona con un único LLM.

Dos modelos se quedaron fuera por problemas de ejecución, no de calidad: qwen3-vl-8b no
devuelve texto con `think=False` en Ollama, y granite-vision-5.0-4b no es compatible con
Ollama 0.40.19.

Las comparativas de la fase 2 (embeddings, rerankers y LLM) están en
[`benchmarks.md`](benchmarks.md), secciones 5 y 6.
