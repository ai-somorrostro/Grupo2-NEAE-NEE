# Evidencias de consultas al asistente por la API

Generado con `python -m pruebas.evidencias_api` el 14/12/2026 09:30 contra `http://localhost:8000` (índice `neae-chunks`, 2863 chunks).

Logs de la API durante la ejecución: [`api.log`](api.log)

## Consultas a `POST /preguntar`

La primera herramienta de cada traza es siempre la búsqueda inicial con la pregunta tal cual; las siguientes son las que ha elegido el agente.

| # | Pregunta | Herramientas usadas | Esperada | ¿Lo hace? | Abstención · fuentes | Tiempo |
|---|---|---|---|---|---|---|
| 1 | Tengo un alumno que no para quieto en clase y se distrae con todo, ¿qué puedo hacer en el aula? | buscar_semantica | búsqueda inicial | sí | no · 5 | 4.88 s |
| 2 | ¿Qué es un SAAC y cuándo se usa? | buscar_semantica | búsqueda inicial fiable o buscar_palabras_clave | sí | no · 5 | 3.52 s |
| 3 | Según los documentos del Gobierno Vasco, ¿qué es el PTI? | buscar_semantica → buscar_palabras_clave → buscar_semantica → buscar_palabras_clave → buscar_semantica | buscar_semantica o buscar_palabras_clave con `organismo` | sí | no · 5 | 9.18 s |
| 4 | ¿Cuántas guías hay sobre TDAH en el corpus? | buscar_semantica → contar_documentos | contar_documentos | sí | no · 5 | 2.78 s |
| 5 | ¿Qué necesidades tienen más documentos? | buscar_semantica → contar_documentos | contar_documentos | sí | no · 0 | 2.64 s |
| 6 | ¿Cuántos documentos se han incorporado al corpus cada mes, por necesidad? | buscar_semantica → contar_documentos → comparar_periodos | comparar_periodos | sí | no · 0 | 5.25 s |
| 7 | ¿Qué pautas sobre TEA se han incorporado al corpus desde el 1 de diciembre de 2026? | buscar_semantica → buscar_semantica → buscar_palabras_clave | buscar_semantica o buscar_palabras_clave o contar_documentos con `desde` | sí | no · 5 | 4.77 s |
| 8 | ¿Cuántas guías hay sobre dislexia y qué adaptaciones proponen para los exámenes? | buscar_semantica → contar_documentos → buscar_semantica → buscar_palabras_clave | contar_documentos | sí | no · 5 | 5.46 s |
| 9 | ¿Cuál es la receta tradicional de la paella valenciana? | buscar_semantica | abstenerse | sí | sí · 3 | 2.48 s |

El agente hace lo esperado en 9 de 9 consultas.

## Validación de la API

| Caso | Petición | Esperado | Obtenido | ¿Correcto? |
|---|---|---|---|---|
| sin_clave | `POST /preguntar` | 401 | 401 | sí |
| pregunta_corta | `POST /preguntar` | 422 | 422 | sí |
| filtro_inyectado | `POST /buscar` | 422 | 422 | sí |
| fechas_al_reves | `GET /evolucion` | 422 | 422 | sí |

## Traza detallada

### 1. Tengo un alumno que no para quieto en clase y se distrae con todo, ¿qué puedo hacer en el aula?

Fichero: [`01_semantica.json`](01_semantica.json) · nota del reranker 0.9924 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=Tengo un alumno que no para quieto en clase y se distrae con todo, ¿qué puedo hacer en el aula? → Mejor nota del reranker: 0.9924 (hay respuesta fiable). · 1007 ms

Respuesta:

> No hay pautas específicas para "no parar quieto" combinado con distracción general en los documentos, pero estas pautas generales sirven:  Para gestionar la **distracción** y la necesidad de movimiento, puedes aplicar las siguientes estrategias basadas en los fragmentos: *   **Entorno estructurado:** Busca un lugar que facilite el contacto visual y evite distractores [3]. *   **Permitir el movimiento:** Es una medida recomendada para este tipo de alumnado [3]. *   **Reducción de estímulos:** Modifica la organización espacial del aula para controlar estímulos como luz, ruido o contacto inesperado que puedan distraerle [1]. *   **Instrucciones claras y breves:** Ofrece instrucciones presentadas en pasos secuenciados, libres de ambigüedades, y asegúrate de que se siguen [2][3]. *   **Soporte 

### 2. ¿Qué es un SAAC y cuándo se usa?

Fichero: [`02_palabras_clave.json`](02_palabras_clave.json) · nota del reranker 0.9995 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=¿Qué es un SAAC y cuándo se usa? → Mejor nota del reranker: 0.9995 (hay respuesta fiable). · 537 ms

Respuesta:

> Un **SAAC** (Sistema Aumentativo y Alternativo de Comunicación) son formas de expresión distintas al lenguaje hablado que tienen como objetivo aumentar el nivel de expresión y/o compensar las dificultades de comunicación [3]. Se utilizan cuando el/la alumno/a tiene una capacidad de lenguaje hablado muy pobre y/o poco funcional y necesita apoyos para comunicarse con mayor eficacia, por ejemplo utilizando gestos, signos manuales, palabra complementada, fotografías o pictogramas [1][2].  Estos sistemas son necesarios para cualquier persona que, por cualquier causa (como parálisis cerebral, discapacidad intelectual, trastornos del espectro autista, lesiones neurológicas, etc.), no pueda satisfacer sus necesidades comunicativas solo con el habla [3]. Además, los SAAC no son incompatibles con el

### 3. Según los documentos del Gobierno Vasco, ¿qué es el PTI?

Fichero: [`03_filtro_fuente.json`](03_filtro_fuente.json) · nota del reranker 0.9909 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=Según los documentos del Gobierno Vasco, ¿qué es el PTI? → Mejor nota del reranker: 0.2942 (NO hay respuesta fiable). · 444 ms
- Paso 1: `buscar_palabras_clave` consulta=PTI, organismo=gobierno_vasco → Mejor nota del reranker: 0.3923 (NO hay respuesta fiable). · 437 ms
- Paso 2: `buscar_semantica` consulta=PTI definición programa intervención temprana, organismo=gobierno_vasco → Mejor nota del reranker: 0.9325 (NO hay respuesta fiable). · 506 ms
- Paso 3: `buscar_palabras_clave` consulta=PTI atención temprana intervención, organismo=gobierno_vasco → Mejor nota del reranker: 0.989 (hay respuesta fiable). · 489 ms
- Paso 4: `buscar_semantica` consulta=qué es PTI programa intervención temprana infantil, organismo=gobierno_vasco → Mejor nota del reranker: 0.9909 (hay respuesta fiable). · 528 ms

Respuesta:

> No encuentro esa información en los documentos disponibles. Los fragmentos proporcionados definen detalladamente la **Atención Temprana**, describen sus objetivos, población destinataria (0-6 años), equipos implicados (EVAT, EIAT) y normativa relacionada, pero no contienen ninguna mención al acrónimo "PTI" ni a su definición o función.

### 4. ¿Cuántas guías hay sobre TDAH en el corpus?

Fichero: [`04_conteo.json`](04_conteo.json) · nota del reranker 0.9526 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=¿Cuántas guías hay sobre TDAH en el corpus? → Mejor nota del reranker: 0.9526 (hay respuesta fiable). · 483 ms
- Paso 1: `contar_documentos` agrupar_por=tipo_necesidad, tipo_necesidad=tdah → Total: 4 documentos y 37 fragmentos («documentos» incluye guías, protocolos, fichas, webs, presentaciones... de cualquier tipo; «fragmentos» son los trozos en que se dividen). Por tipo_necesidad, de más a menos documentos: tdah (Trastorno por déficit de atención e hiperactividad): 4 documentos (37 fragmentos) · 4 ms

Respuesta:

> Según los datos del índice, hay **4 documentos** relacionados con el TDAH [datos]. Estos documentos incluyen guías, protocolos, fichas y otros tipos de recursos (como presentaciones o webs) que se han dividido en un total de 37 fragmentos [datos].

### 5. ¿Qué necesidades tienen más documentos?

Fichero: [`05_conteo_temas.json`](05_conteo_temas.json) · nota del reranker 0.8439 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=¿Qué necesidades tienen más documentos? → Mejor nota del reranker: 0.8439 (NO hay respuesta fiable). · 471 ms
- Paso 1: `contar_documentos` agrupar_por=tipo_necesidad → Total: 128 documentos y 2863 fragmentos («documentos» incluye guías, protocolos, fichas, webs, presentaciones... de cualquier tipo; «fragmentos» son los trozos en que se dividen). Por tipo_necesidad, de más a menos documentos: general (General (varias necesidades o centro)): 32 documentos (1153 fragmentos), tea (Trastorno del espectro autista): 20 documentos (72 fragmentos), salud_mental (Salud mental): 19 documentos (288 fragmentos), altas_capacidades (Altas capacidades intelectuales): 11 documentos (692 fragmentos), tel (Trastorno específico del lenguaje): 6 documentos (24 fragmentos), conducta (Trastornos de conducta): 6 documentos (9 fragmentos), enfermedad (Enfermedad crónica): 4 documentos (145 fragmentos), tdah (Trastorno por déficit de atención e hiperactividad): 4 documentos (37 fragmentos), dea (Dificultades específicas de aprendizaje): 3 documentos (37 fragmentos), regulacion_emocional (Regulación emocional): 3 documentos (25 fragmentos), discapacidad_auditiva (Discapacidad auditiva): 2 documentos (220 fragmentos), discapacidad_visual (Discapacidad visual): 2 documentos (90 fragmentos), tourette (Síndrome de Tourette): 2 documentos (28 fragmentos), dislexia (Dislexia): 2 documentos (10 fragmentos), discalculia (Discalculia): 2 documentos (8 fragmentos), discapacidad_intelectual (Discapacidad intelectual): 2 documentos (2 fragmentos), discapacidad_motora (Discapacidad motora): 2 documentos (2 fragmentos), disortografia (Disortografía): 1 documentos (8 fragmentos), dga (Dificultades generalizadas del aprendizaje): 1 documentos (6 fragmentos), cil (Coeficiente intelectual límite): 1 documentos (2 fragmentos), dispraxia (Dispraxia): 1 documentos (2 fragmentos), sordoceguera (Sordoceguera): 1 documentos (2 fragmentos), pas (Persona altamente sensible): 1 documentos (1 fragmentos) · 9 ms

Respuesta:

> Las necesidades con más documentos disponibles son las de tipo **general** (que abarcan varias necesidades o el centro en general), seguidas por el **TEA** (Trastorno del espectro autista) y la **salud mental**.  Los datos indican que hay 32 documentos para necesidades generales, 20 para TEA y 19 para salud mental [datos].

### 6. ¿Cuántos documentos se han incorporado al corpus cada mes, por necesidad?

Fichero: [`06_periodos.json`](06_periodos.json) · nota del reranker 0.1067 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=¿Cuántos documentos se han incorporado al corpus cada mes, por necesidad? → Mejor nota del reranker: 0.1067 (NO hay respuesta fiable). · 503 ms
- Paso 1: `contar_documentos` agrupar_por=tipo_necesidad → Total: 128 documentos y 2863 fragmentos («documentos» incluye guías, protocolos, fichas, webs, presentaciones... de cualquier tipo; «fragmentos» son los trozos en que se dividen). Por tipo_necesidad, de más a menos documentos: general (General (varias necesidades o centro)): 32 documentos (1153 fragmentos), tea (Trastorno del espectro autista): 20 documentos (72 fragmentos), salud_mental (Salud mental): 19 documentos (288 fragmentos), altas_capacidades (Altas capacidades intelectuales): 11 documentos (692 fragmentos), tel (Trastorno específico del lenguaje): 6 documentos (24 fragmentos), conducta (Trastornos de conducta): 6 documentos (9 fragmentos), enfermedad (Enfermedad crónica): 4 documentos (145 fragmentos), tdah (Trastorno por déficit de atención e hiperactividad): 4 documentos (37 fragmentos), dea (Dificultades específicas de aprendizaje): 3 documentos (37 fragmentos), regulacion_emocional (Regulación emocional): 3 documentos (25 fragmentos), discapacidad_auditiva (Discapacidad auditiva): 2 documentos (220 fragmentos), discapacidad_visual (Discapacidad visual): 2 documentos (90 fragmentos), tourette (Síndrome de Tourette): 2 documentos (28 fragmentos), dislexia (Dislexia): 2 documentos (10 fragmentos), discalculia (Discalculia): 2 documentos (8 fragmentos), discapacidad_intelectual (Discapacidad intelectual): 2 documentos (2 fragmentos), discapacidad_motora (Discapacidad motora): 2 documentos (2 fragmentos), disortografia (Disortografía): 1 documentos (8 fragmentos), dga (Dificultades generalizadas del aprendizaje): 1 documentos (6 fragmentos), cil (Coeficiente intelectual límite): 1 documentos (2 fragmentos), dispraxia (Dispraxia): 1 documentos (2 fragmentos), sordoceguera (Sordoceguera): 1 documentos (2 fragmentos), pas (Persona altamente sensible): 1 documentos (1 fragmentos) · 6 ms
- Paso 1: `comparar_periodos` intervalo=mes, agrupar_por=tipo_necesidad → Total: 128 documentos y 2863 fragmentos. Por mes de carga en el sistema («documentos» incluye guías, protocolos, fichas, webs, presentaciones... de cualquier tipo; «fragmentos» son los trozos en que se dividen): · 2 ms

Respuesta:

> Según los datos del índice proporcionados, la información disponible corresponde exclusivamente al mes de **diciembre de 2026** (128 documentos en total). No hay datos desglosados para otros meses anteriores o posteriores.  Para el mes de diciembre de 2026, la distribución de documentos por necesidad es la siguiente: *   **General:** 32 documentos [datos] *   **Trastorno del espectro autista (TEA):** 20 documentos [datos] *   **Salud mental:** 19 documentos [datos] *   **Altas capacidades intelectuales:** 11 documentos [datos] *   **Trastorno específico del lenguaje (TEL):** 6 documentos [datos] *   **Trastornos de conducta:** 6 documentos [datos] *   **Enfermedad crónica:** 4 documentos [datos] *   **Trastorno por déficit de atención e hiperactividad (TDAH):** 4 documentos [datos] *   **D

### 7. ¿Qué pautas sobre TEA se han incorporado al corpus desde el 1 de diciembre de 2026?

Fichero: [`07_filtro_fecha.json`](07_filtro_fecha.json) · nota del reranker 0.9998 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=¿Qué pautas sobre TEA se han incorporado al corpus desde el 1 de diciembre de 2026? → Mejor nota del reranker: 0.9099 (NO hay respuesta fiable). · 464 ms
- Paso 1: `buscar_semantica` consulta=pautas estrategias intervenciones alumnado TEA autismo neurodesarrollo, desde=2026-12-01 → Mejor nota del reranker: 0.9998 (hay respuesta fiable). · 484 ms
- Paso 1: `buscar_palabras_clave` consulta=TEA, desde=2026-12-01 → Mejor nota del reranker: 0.9941 (hay respuesta fiable). · 310 ms

Respuesta:

> No encuentro esa información en los documentos disponibles.  Los fragmentos proporcionados contienen definiciones, marcos teóricos y estrategias de intervención para el Trastorno del Espectro Autista (TEA), pero no especifican qué pautas concretas se han "incorporado al corpus" ni detallan la cronología exacta de su inclusión en los documentos desde el 1 de diciembre de 2026. Solo se indica que todos los fragmentos analizados son documentos cargados en el sistema a partir de esa fecha [datos].

### 8. ¿Cuántas guías hay sobre dislexia y qué adaptaciones proponen para los exámenes?

Fichero: [`08_varias_partes.json`](08_varias_partes.json) · nota del reranker 0.9974 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=¿Cuántas guías hay sobre dislexia y qué adaptaciones proponen para los exámenes? → Mejor nota del reranker: 0.8808 (NO hay respuesta fiable). · 505 ms
- Paso 1: `contar_documentos` agrupar_por=tipo_necesidad, tipo_necesidad=dislexia → Total: 2 documentos y 10 fragmentos («documentos» incluye guías, protocolos, fichas, webs, presentaciones... de cualquier tipo; «fragmentos» son los trozos en que se dividen). Por tipo_necesidad, de más a menos documentos: dislexia (Dislexia): 2 documentos (10 fragmentos) · 4 ms
- Paso 1: `buscar_semantica` consulta=adaptaciones exámenes dislexia evaluación, tipo_necesidad=dislexia → Mejor nota del reranker: 0.9974 (hay respuesta fiable). · 176 ms
- Paso 1: `buscar_palabras_clave` consulta=dislexia examen adaptaciones, tipo_necesidad=dislexia → Mejor nota del reranker: 0.9689 (hay respuesta fiable). · 145 ms

Respuesta:

> Sobre la cantidad de documentos, en el índice se indican **2 documentos** específicos sobre dislexia [datos].  En cuanto a las adaptaciones para los exámenes, los fragmentos proponen las siguientes medidas: *   Ampliación del tiempo en el examen. *   Lectura inicial del examen en voz alta por parte del profesor y, cuando sea necesario, lectura asistida. *   Informar sobre la estructura del examen para organizar el tiempo y recalcar las instrucciones de forma personalizada al alumno/a. *   Revisión del examen por parte del profesorado al finalizar para comprobar que es comprensible y se han contestado todas las preguntas. *   Uso del ordenador en los exámenes [1].  Además, se sugiere evitar que la nota de un examen tenga todo el peso en la nota final y utilizar recursos como agendas o carpe

### 9. ¿Cuál es la receta tradicional de la paella valenciana?

Fichero: [`09_fuera_del_corpus.json`](09_fuera_del_corpus.json) · nota del reranker 0.0022 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=¿Cuál es la receta tradicional de la paella valenciana? → Mejor nota del reranker: 0.0022 (NO hay respuesta fiable). · 462 ms

Respuesta:

> No encuentro esa información en los documentos disponibles.
