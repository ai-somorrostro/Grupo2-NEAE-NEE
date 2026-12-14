# Evidencias de consultas al asistente por la API

Generado con `python -m pruebas.evidencias_api` el 14/12/2026 08:34 contra `http://localhost:8000` (índice `neae-chunks`, 2863 chunks).

Logs de la API durante la ejecución: [`api.log`](api.log)

## Consultas a `POST /preguntar`

La primera herramienta de cada traza es siempre la búsqueda inicial con la pregunta tal cual; las siguientes son las que ha elegido el agente.

| # | Pregunta | Herramientas usadas | Esperada | ¿Lo hace? | Abstención · fuentes | Tiempo |
|---|---|---|---|---|---|---|
| 1 | Tengo un alumno que no para quieto en clase y se distrae con todo, ¿qué puedo hacer en el aula? | buscar_semantica | búsqueda inicial | sí | no · 5 | 5.95 s |
| 2 | ¿Qué es un SAAC y cuándo se usa? | buscar_semantica | búsqueda inicial fiable o buscar_palabras_clave | sí | no · 5 | 3.54 s |
| 3 | Según los documentos del Gobierno Vasco, ¿qué es el PTI? | buscar_semantica → buscar_palabras_clave → buscar_semantica → buscar_palabras_clave → buscar_semantica | buscar_semantica o buscar_palabras_clave con `organismo` | sí | no · 5 | 9.54 s |
| 4 | ¿Cuántas guías hay sobre TDAH en el corpus? | buscar_semantica → contar_documentos | contar_documentos | sí | no · 5 | 2.88 s |
| 5 | ¿Qué necesidades tienen más documentos? | buscar_semantica → contar_documentos | contar_documentos | sí | no · 0 | 2.79 s |
| 6 | ¿Cuántos documentos se han incorporado al corpus cada mes, por necesidad? | buscar_semantica → contar_documentos → comparar_periodos → comparar_periodos → comparar_periodos | comparar_periodos | sí | no · 0 | 8.81 s |
| 7 | ¿Qué pautas sobre TEA se han incorporado al corpus desde el 1 de diciembre de 2026? | buscar_semantica → buscar_palabras_clave → buscar_semantica | buscar_semantica o buscar_palabras_clave o contar_documentos con `desde` | no | no · 5 | 5.02 s |
| 8 | ¿Cuántas guías hay sobre dislexia y qué adaptaciones proponen para los exámenes? | buscar_semantica → contar_documentos → buscar_semantica | contar_documentos | sí | no · 0 | 4.55 s |
| 9 | ¿Cuál es la receta tradicional de la paella valenciana? | buscar_semantica → buscar_semantica → buscar_palabras_clave | abstenerse | sí | sí · 3 | 2.98 s |

El agente hace lo esperado en 8 de 9 consultas.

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

- Paso 0: `buscar_semantica` (inicial) consulta=Tengo un alumno que no para quieto en clase y se distrae con todo, ¿qué puedo hacer en el aula? → Mejor nota del reranker: 0.9924 (hay respuesta fiable). · 1002 ms

Respuesta:

> No encuentro esa información específica sobre "un alumno que no para quieto" en los documentos disponibles, pero sí hay pautas generales para alumnado con dificultades de atención (TDAH) y estrategias útiles para cualquier caso de inquietud motora o distracción.  Para gestionar la inquietud motora ("no para quieto"), puedes aplicar las siguientes recomendaciones: *   **Permitir el movimiento:** Es una estrategia explícita mencionada para facilitar la concentración [3]. *   **Modificar la organización espacial:** Ajusta el entorno para controlar estímulos como luz, ruido o contacto inesperado que puedan aumentar la inquietud [1]. *   **Ubicación estratégica:** Coloca al estudiante en un lugar que facilite el contacto visual y evite distractores del entorno [3].  Para abordar la distracción 

### 2. ¿Qué es un SAAC y cuándo se usa?

Fichero: [`02_palabras_clave.json`](02_palabras_clave.json) · nota del reranker 0.9995 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=¿Qué es un SAAC y cuándo se usa? → Mejor nota del reranker: 0.9995 (hay respuesta fiable). · 593 ms

Respuesta:

> Un **SAAC** (Sistema Aumentativo y Alternativo de Comunicación) son formas de expresión distintas al lenguaje hablado que tienen como objetivo aumentar el nivel de expresión y/o compensar las dificultades de comunicación [3]. Se utilizan cuando el/la alumno/a tiene una capacidad de lenguaje hablado muy pobre y/o poco funcional y necesita apoyos para comunicarse con mayor eficacia, por ejemplo utilizando gestos, signos manuales, palabra complementada, fotografías o pictogramas [1][2][3].  Se usan en cualquier persona que, por cualquier causa (como parálisis cerebral, discapacidad intelectual, trastornos del espectro autista, lesiones neurológicas, etc.), no pueda satisfacer sus necesidades comunicativas solo con el habla [3]. Además, son complementarios al habla natural y no interfieren en 

### 3. Según los documentos del Gobierno Vasco, ¿qué es el PTI?

Fichero: [`03_filtro_fuente.json`](03_filtro_fuente.json) · nota del reranker 0.9991 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=Según los documentos del Gobierno Vasco, ¿qué es el PTI? → Mejor nota del reranker: 0.2942 (NO hay respuesta fiable). · 442 ms
- Paso 1: `buscar_palabras_clave` consulta=PTI, organismo=gobierno_vasco → Mejor nota del reranker: 0.3923 (NO hay respuesta fiable). · 435 ms
- Paso 2: `buscar_semantica` consulta=qué es PTI programa intervención temprana, organismo=gobierno_vasco → Mejor nota del reranker: 0.8355 (NO hay respuesta fiable). · 522 ms
- Paso 3: `buscar_palabras_clave` consulta=PTI intervención temprana, organismo=gobierno_vasco → Mejor nota del reranker: 0.9903 (hay respuesta fiable). · 486 ms
- Paso 4: `buscar_semantica` consulta=PTI programa intervención temprana infantil gobierno vasco → Mejor nota del reranker: 0.9991 (hay respuesta fiable). · 505 ms

Respuesta:

> No encuentro esa información en los documentos disponibles.  Los fragmentos proporcionados mencionan conceptos como "Atención Temprana", "Equipos de Valoración de Atención Temprana (EVAT)" y "Equipos de Intervención de Atención Temprana (EIAT)", pero no contienen ninguna referencia al acrónimo **PTI** ni a su definición.

### 4. ¿Cuántas guías hay sobre TDAH en el corpus?

Fichero: [`04_conteo.json`](04_conteo.json) · nota del reranker 0.9526 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=¿Cuántas guías hay sobre TDAH en el corpus? → Mejor nota del reranker: 0.9526 (hay respuesta fiable). · 481 ms
- Paso 1: `contar_documentos` agrupar_por=tipo_necesidad, tipo_necesidad=tdah → Total: 4 documentos y 37 fragmentos («documentos» incluye guías, protocolos, fichas, webs, presentaciones... de cualquier tipo; «fragmentos» son los trozos en que se dividen). Por tipo_necesidad, de más a menos documentos: tdah (Trastorno por déficit de atención e hiperactividad): 4 documentos (37 fragmentos) · 3 ms

Respuesta:

> Según los datos del índice, hay **4 documentos** relacionados con el TDAH [datos]. Estos documentos incluyen guías, protocolos, fichas y otros tipos de recursos (como webs o presentaciones) que se han dividido en un total de 37 fragmentos [datos].

### 5. ¿Qué necesidades tienen más documentos?

Fichero: [`05_conteo_temas.json`](05_conteo_temas.json) · nota del reranker 0.8439 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=¿Qué necesidades tienen más documentos? → Mejor nota del reranker: 0.8439 (NO hay respuesta fiable). · 457 ms
- Paso 1: `contar_documentos` agrupar_por=tipo_necesidad → Total: 128 documentos y 2863 fragmentos («documentos» incluye guías, protocolos, fichas, webs, presentaciones... de cualquier tipo; «fragmentos» son los trozos en que se dividen). Por tipo_necesidad, de más a menos documentos: general (General (varias necesidades o centro)): 32 documentos (1153 fragmentos), tea (Trastorno del espectro autista): 20 documentos (72 fragmentos), salud_mental (Salud mental): 19 documentos (288 fragmentos), altas_capacidades (Altas capacidades intelectuales): 11 documentos (692 fragmentos), tel (Trastorno específico del lenguaje): 6 documentos (24 fragmentos), conducta (Trastornos de conducta): 6 documentos (9 fragmentos), enfermedad (Enfermedad crónica): 4 documentos (145 fragmentos), tdah (Trastorno por déficit de atención e hiperactividad): 4 documentos (37 fragmentos), dea (Dificultades específicas de aprendizaje): 3 documentos (37 fragmentos), regulacion_emocional (Regulación emocional): 3 documentos (25 fragmentos), discapacidad_auditiva (Discapacidad auditiva): 2 documentos (220 fragmentos), discapacidad_visual (Discapacidad visual): 2 documentos (90 fragmentos), tourette (Síndrome de Tourette): 2 documentos (28 fragmentos), dislexia (Dislexia): 2 documentos (10 fragmentos), discalculia (Discalculia): 2 documentos (8 fragmentos), discapacidad_intelectual (Discapacidad intelectual): 2 documentos (2 fragmentos), discapacidad_motora (Discapacidad motora): 2 documentos (2 fragmentos), disortografia (Disortografía): 1 documentos (8 fragmentos), dga (Dificultades generalizadas del aprendizaje): 1 documentos (6 fragmentos), cil (Coeficiente intelectual límite): 1 documentos (2 fragmentos), dispraxia (Dispraxia): 1 documentos (2 fragmentos), sordoceguera (Sordoceguera): 1 documentos (2 fragmentos), pas (Persona altamente sensible): 1 documentos (1 fragmentos) · 5 ms

Respuesta:

> Las necesidades con más documentos disponibles son las de tipo **general** (que abarcan varias necesidades o el centro en general), seguidas por el **TEA** (Trastorno del espectro autista) y la **salud mental**.  Los datos indican que hay 32 documentos para necesidades generales, 20 para TEA y 19 para salud mental [datos].

### 6. ¿Cuántos documentos se han incorporado al corpus cada mes, por necesidad?

Fichero: [`06_periodos.json`](06_periodos.json) · nota del reranker 0.1067 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=¿Cuántos documentos se han incorporado al corpus cada mes, por necesidad? → Mejor nota del reranker: 0.1067 (NO hay respuesta fiable). · 500 ms
- Paso 1: `contar_documentos` agrupar_por=tipo_necesidad → Total: 128 documentos y 2863 fragmentos («documentos» incluye guías, protocolos, fichas, webs, presentaciones... de cualquier tipo; «fragmentos» son los trozos en que se dividen). Por tipo_necesidad, de más a menos documentos: general (General (varias necesidades o centro)): 32 documentos (1153 fragmentos), tea (Trastorno del espectro autista): 20 documentos (72 fragmentos), salud_mental (Salud mental): 19 documentos (288 fragmentos), altas_capacidades (Altas capacidades intelectuales): 11 documentos (692 fragmentos), tel (Trastorno específico del lenguaje): 6 documentos (24 fragmentos), conducta (Trastornos de conducta): 6 documentos (9 fragmentos), enfermedad (Enfermedad crónica): 4 documentos (145 fragmentos), tdah (Trastorno por déficit de atención e hiperactividad): 4 documentos (37 fragmentos), dea (Dificultades específicas de aprendizaje): 3 documentos (37 fragmentos), regulacion_emocional (Regulación emocional): 3 documentos (25 fragmentos), discapacidad_auditiva (Discapacidad auditiva): 2 documentos (220 fragmentos), discapacidad_visual (Discapacidad visual): 2 documentos (90 fragmentos), tourette (Síndrome de Tourette): 2 documentos (28 fragmentos), dislexia (Dislexia): 2 documentos (10 fragmentos), discalculia (Discalculia): 2 documentos (8 fragmentos), discapacidad_intelectual (Discapacidad intelectual): 2 documentos (2 fragmentos), discapacidad_motora (Discapacidad motora): 2 documentos (2 fragmentos), disortografia (Disortografía): 1 documentos (8 fragmentos), dga (Dificultades generalizadas del aprendizaje): 1 documentos (6 fragmentos), cil (Coeficiente intelectual límite): 1 documentos (2 fragmentos), dispraxia (Dispraxia): 1 documentos (2 fragmentos), sordoceguera (Sordoceguera): 1 documentos (2 fragmentos), pas (Persona altamente sensible): 1 documentos (1 fragmentos) · 3 ms
- Paso 2: `comparar_periodos` intervalo=mes, agrupar_por=tipo_necesidad → Total: 128 documentos y 2863 fragmentos. Por mes de carga en el sistema («documentos» incluye guías, protocolos, fichas, webs, presentaciones... de cualquier tipo; «fragmentos» son los trozos en que se dividen): · 57 ms
- Paso 3: `comparar_periodos` intervalo=mes, agrupar_por=tipo_necesidad, desde=2020-01-01, hasta=2026-12-31 → BadRequestError(400, 'search_phase_execution_exception', 'failed to parse date field [2020-01-01] with format [yyyy-MM]: [failed to parse date field [2020-01-01] with format [yyyy-MM]]') · 21 ms
- Paso 4: `comparar_periodos` intervalo=mes, agrupar_por=tipo_necesidad, desde=2020-01, hasta=2026-12 → 'desde' debe ser una fecha AAAA-MM-DD (has puesto '2020-01') · 0 ms

Respuesta:

> Según los datos del índice proporcionados, la información disponible corresponde exclusivamente al mes de **diciembre de 2026** (donde se registran un total de 128 documentos y 2.863 fragmentos). Por lo tanto, no es posible determinar cuántos documentos se incorporaron en otros meses específicos, ya que los datos solo reflejan el estado actual del corpus para esa fecha [datos].  Para este mes concreto (diciembre de 2026), la distribución de documentos por necesidad educativa es la siguiente: *   **General:** 32 documentos. *   **TEA (Trastorno del espectro autista):** 20 documentos. *   **Salud mental:** 19 documentos. *   **Altas capacidades intelectuales:** 11 documentos. *   **TEL (Trastorno específico del lenguaje):** 6 documentos. *   **Conducta:** 6 documentos. *   **Enfermedad cróni

### 7. ¿Qué pautas sobre TEA se han incorporado al corpus desde el 1 de diciembre de 2026?

Fichero: [`07_filtro_fecha.json`](07_filtro_fecha.json) · nota del reranker 0.9985 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=¿Qué pautas sobre TEA se han incorporado al corpus desde el 1 de diciembre de 2026? → Mejor nota del reranker: 0.9099 (NO hay respuesta fiable). · 457 ms
- Paso 1: `buscar_palabras_clave` consulta=TEA desde 2026-12-01 → Mejor nota del reranker: 0.9797 (hay respuesta fiable). · 370 ms
- Paso 2: `buscar_semantica` consulta=pautas estrategias intervenciones alumnado TEA desde 2026-12-01 → Mejor nota del reranker: 0.9985 (hay respuesta fiable). · 512 ms

Respuesta:

> No encuentro esa información en los documentos disponibles.  Los fragmentos proporcionados contienen pautas generales sobre la intervención con alumnado con Trastorno del Espectro Autista (TEA), como el uso de metodologías estructuradas (TEACCH/DUA), materiales visuales, guiones sociales y la importancia del lenguaje y la comunicación [1][2][4]. Sin embargo, ninguno de los textos incluye una fecha específica de incorporación al corpus ni menciona que estos contenidos hayan sido añadidos desde el 1 de diciembre de 2026. Por tanto, no es posible confirmar si se han incorporado nuevas pautas en esa fecha concreta basándonos únicamente en la información actual.

### 8. ¿Cuántas guías hay sobre dislexia y qué adaptaciones proponen para los exámenes?

Fichero: [`08_varias_partes.json`](08_varias_partes.json) · nota del reranker 0.9941 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=¿Cuántas guías hay sobre dislexia y qué adaptaciones proponen para los exámenes? → Mejor nota del reranker: 0.8808 (NO hay respuesta fiable). · 510 ms
- Paso 1: `contar_documentos` agrupar_por=tipo_necesidad, tipo_necesidad=dislexia → Total: 2 documentos y 10 fragmentos («documentos» incluye guías, protocolos, fichas, webs, presentaciones... de cualquier tipo; «fragmentos» son los trozos en que se dividen). Por tipo_necesidad, de más a menos documentos: dislexia (Dislexia): 2 documentos (10 fragmentos) · 5 ms
- Paso 1: `buscar_semantica` consulta=adaptaciones exámenes dislexia evaluación pruebas, tipo_necesidad=dislexia → Mejor nota del reranker: 0.9941 (hay respuesta fiable). · 180 ms

Respuesta:

> No encuentro esa información en los documentos disponibles.  Aunque el índice indica que existen 2 documentos relacionados con la dislexia [datos], no se han proporcionado los fragmentos de texto necesarios para conocer las adaptaciones específicas propuestas para los exámenes ni para confirmar si esos documentos son guías o de otro tipo.

### 9. ¿Cuál es la receta tradicional de la paella valenciana?

Fichero: [`09_fuera_del_corpus.json`](09_fuera_del_corpus.json) · nota del reranker 0.0049 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=¿Cuál es la receta tradicional de la paella valenciana? → Mejor nota del reranker: 0.0022 (NO hay respuesta fiable). · 455 ms
- Paso 1: `buscar_semantica` consulta=receta tradicional paella valenciana cocinatura gastronomía → Mejor nota del reranker: 0.0025 (NO hay respuesta fiable). · 506 ms
- Paso 2: `buscar_palabras_clave` consulta=paella valenciana receta tradicional → Mejor nota del reranker: 0.0049 (NO hay respuesta fiable). · 462 ms

Respuesta:

> No encuentro esa información en los documentos disponibles.
