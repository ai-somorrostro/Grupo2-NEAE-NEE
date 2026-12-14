# Evidencias de consultas al asistente por la API

Generado con `python -m pruebas.evidencias_api` el 14/12/2026 08:21 contra `http://localhost:8000` (índice `neae-chunks`, 2863 chunks).

Logs de la API durante la ejecución: [`api.log`](api.log)

## Consultas a `POST /preguntar`

La primera herramienta de cada traza es siempre la búsqueda inicial con la pregunta tal cual; las siguientes son las que ha elegido el agente.

| # | Pregunta | Herramientas usadas | Esperada | ¿Lo hace? | Abstención · fuentes | Tiempo |
|---|---|---|---|---|---|---|
| 1 | Tengo un alumno que no para quieto en clase y se distrae con todo, ¿qué puedo hacer en el aula? | buscar_semantica | búsqueda inicial | sí | no · 5 | 7.15 s |
| 2 | ¿Qué es un SAAC y cuándo se usa? | buscar_semantica | buscar_palabras_clave | no | no · 5 | 3.72 s |
| 3 | Según los documentos del Gobierno Vasco, ¿qué es el PTI? | buscar_semantica → buscar_palabras_clave → buscar_semantica → buscar_semantica → buscar_palabras_clave | buscar_semantica o buscar_palabras_clave con `organismo` | sí | no · 5 | 13.36 s |
| 4 | ¿Cuántas guías hay sobre TDAH en el corpus? | buscar_semantica → contar_documentos | contar_documentos | sí | no · 5 | 3.89 s |
| 5 | ¿Qué necesidades tienen más documentos? | buscar_semantica → contar_documentos | contar_documentos | sí | no · 0 | 3.92 s |
| 6 | ¿Cuántos documentos se han incorporado al corpus cada mes, por necesidad? | buscar_semantica → contar_documentos → comparar_periodos | comparar_periodos | sí | no · 0 | 4.93 s |
| 7 | ¿Qué pautas sobre TEA se han incorporado al corpus desde el 1 de diciembre de 2026? | buscar_semantica → buscar_semantica → buscar_palabras_clave | buscar_semantica o buscar_palabras_clave o contar_documentos con `desde` | sí | no · 5 | 5.06 s |
| 8 | ¿Cuántas guías hay sobre dislexia y qué adaptaciones proponen para los exámenes? | buscar_semantica → buscar_semantica → buscar_palabras_clave | contar_documentos | no | no · 5 | 4.19 s |
| 9 | ¿Cuál es la receta tradicional de la paella valenciana? | buscar_semantica → buscar_palabras_clave → buscar_semantica | abstenerse | sí | sí · 3 | 10.3 s |

El agente hace lo esperado en 7 de 9 consultas.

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

- Paso 0: `buscar_semantica` (inicial) consulta=Tengo un alumno que no para quieto en clase y se distrae con todo, ¿qué puedo hacer en el aula? → Mejor nota del reranker: 0.9924 (hay respuesta fiable). · 2795 ms

Respuesta:

> No encuentro esa información específica sobre "no parar quieto" (hiperactividad motora) combinada con distracción general en los documentos disponibles. Sin embargo, hay pautas generales para alumnado con dificultades de atención y necesidades específicas que sirven para resolver tu duda:  *   **Estructura y Rutina:** Establece un entorno estructurado con rutinas estables y predecibles para reducir la ansiedad y mejorar el enfoque [3]. *   **Ubicación y Distractores:** Coloca al alumno en una ubicación que facilite el contacto visual y evite distractores del entorno (ruido, actividad, personas) [4]. *   **Movimiento:** Permite el movimiento dentro del aula para gestionar la necesidad de estar activo [3]. *   **Instrucciones Claras:** Asegúrate de que se siguen las instrucciones, preferible

### 2. ¿Qué es un SAAC y cuándo se usa?

Fichero: [`02_palabras_clave.json`](02_palabras_clave.json) · nota del reranker 0.9995 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=¿Qué es un SAAC y cuándo se usa? → Mejor nota del reranker: 0.9995 (hay respuesta fiable). · 819 ms

Respuesta:

> Un **SAAC** (Sistema Aumentativo y Alternativo de Comunicación) son formas de expresión distintas al lenguaje hablado que tienen como objetivo aumentar el nivel de expresión y/o compensar las dificultades de comunicación [3]. Se utilizan cuando el/la alumno/a tiene una capacidad de lenguaje hablado muy pobre y/o poco funcional, necesitando apoyos para comunicarse con mayor eficacia mediante gestos, signos manuales, pictogramas, fotografías, etc. [1][2][3].  Se usan en cualquier persona que, por cualquier causa (como parálisis cerebral, discapacidad intelectual, TEA, trastornos del espectro autista, lesiones neurológicas, entre otras), no pueda satisfacer sus necesidades comunicativas solo con el habla [3]. Además, los SAAC son complementarios al habla natural y no interfieren en su desarro

### 3. Según los documentos del Gobierno Vasco, ¿qué es el PTI?

Fichero: [`03_filtro_fuente.json`](03_filtro_fuente.json) · nota del reranker 0.9975 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=Según los documentos del Gobierno Vasco, ¿qué es el PTI? → Mejor nota del reranker: 0.2942 (NO hay respuesta fiable). · 493 ms
- Paso 1: `buscar_palabras_clave` consulta=PTI, organismo=gobierno_vasco → Mejor nota del reranker: 0.3923 (NO hay respuesta fiable). · 448 ms
- Paso 1: `buscar_semantica` consulta=Programa de Intervención Temprana niños pequeños intervención temprana Gobierno Vasco, organismo=gobierno_vasco → Mejor nota del reranker: 0.9975 (hay respuesta fiable). · 534 ms
- Paso 2: `buscar_semantica` consulta=Programa de Intervención Temprana PTI niños pequeños intervención temprana → Mejor nota del reranker: 0.9859 (hay respuesta fiable). · 537 ms
- Paso 3: `buscar_palabras_clave` consulta=Programa de Intervención Temprana PTI niños pequeños → Mejor nota del reranker: 0.8872 (NO hay respuesta fiable). · 509 ms

Respuesta:

> No encuentro esa información en los documentos disponibles.  Los fragmentos proporcionados mencionan conceptos como "Atención Temprana", "Equipos de Valoración de Atención Temprana (EVAT)" y "Equipos de Intervención de Atención Temprana (EIAT)", pero no contienen ninguna referencia al acrónimo **PTI** ni a su definición.

### 4. ¿Cuántas guías hay sobre TDAH en el corpus?

Fichero: [`04_conteo.json`](04_conteo.json) · nota del reranker 0.9526 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=¿Cuántas guías hay sobre TDAH en el corpus? → Mejor nota del reranker: 0.9526 (hay respuesta fiable). · 492 ms
- Paso 1: `contar_documentos` agrupar_por=tipo_documento, tipo_necesidad=tdah → Total: 4 documentos y 37 fragmentos. Por tipo_documento: presentacion: 1 documentos (25 fragmentos), web: 2 documentos (10 fragmentos), ficha: 1 documentos (2 fragmentos) · 8 ms

Respuesta:

> No encuentro esa información exacta en los documentos disponibles. Los fragmentos citan una guía específica de Doménech y Pastor (2019) sobre TDAH [1], pero no proporcionan un conteo total de guías dedicadas exclusivamente a este trastorno dentro del corpus. Solo puedo confirmar que existen 4 documentos en total y 37 fragmentos analizados [datos].

### 5. ¿Qué necesidades tienen más documentos?

Fichero: [`05_conteo_temas.json`](05_conteo_temas.json) · nota del reranker 0.8439 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=¿Qué necesidades tienen más documentos? → Mejor nota del reranker: 0.8439 (NO hay respuesta fiable). · 470 ms
- Paso 1: `contar_documentos` agrupar_por=tipo_necesidad → Total: 128 documentos y 2863 fragmentos. Por tipo_necesidad: general: 32 documentos (1153 fragmentos), altas_capacidades: 11 documentos (692 fragmentos), salud_mental: 19 documentos (288 fragmentos), discapacidad_auditiva: 2 documentos (220 fragmentos), enfermedad: 4 documentos (145 fragmentos), discapacidad_visual: 2 documentos (90 fragmentos), tea: 20 documentos (72 fragmentos), dea: 3 documentos (37 fragmentos), tdah: 4 documentos (37 fragmentos), tourette: 2 documentos (28 fragmentos), regulacion_emocional: 3 documentos (25 fragmentos), tel: 6 documentos (24 fragmentos), dislexia: 2 documentos (10 fragmentos), conducta: 6 documentos (9 fragmentos), discalculia: 2 documentos (8 fragmentos), disortografia: 1 documentos (8 fragmentos), dga: 1 documentos (6 fragmentos), cil: 1 documentos (2 fragmentos), discapacidad_intelectual: 2 documentos (2 fragmentos), discapacidad_motora: 2 documentos (2 fragmentos), dispraxia: 1 documentos (2 fragmentos), sordoceguera: 1 documentos (2 fragmentos), pas: 1 documentos (1 fragmentos) · 2 ms

Respuesta:

> Según los datos del índice, las necesidades con mayor cantidad de documentos disponibles son:  *   **General**: 32 documentos [datos] *   **TEA (Trastorno del Espectro Autista)**: 20 documentos [datos] *   **Salud mental**: 19 documentos [datos] *   **TDAH**: 4 documentos [datos] *   **Enfermedad**: 4 documentos [datos] *   **TEL (Trastorno de Aprendizaje por Lectura)**: 6 documentos [datos] *   **Conducta**: 6 documentos [datos] *   **Discapacidad intelectual**: 2 documentos [datos] *   **Discapacidad auditiva**: 2 documentos [datos] *   **Discapacidad visual**: 2 documentos [datos] *   **Tourette**: 2 documentos [datos] *   **Altas capacidades**: 11 documentos [datos]  Las necesidades con menos documentación son aquellas con solo 1 o 2 fragmentos/documentos (como dislexia, discalculia, d

### 6. ¿Cuántos documentos se han incorporado al corpus cada mes, por necesidad?

Fichero: [`06_periodos.json`](06_periodos.json) · nota del reranker 0.1067 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=¿Cuántos documentos se han incorporado al corpus cada mes, por necesidad? → Mejor nota del reranker: 0.1067 (NO hay respuesta fiable). · 516 ms
- Paso 1: `contar_documentos` agrupar_por=tipo_necesidad → Total: 128 documentos y 2863 fragmentos. Por tipo_necesidad: general: 32 documentos (1153 fragmentos), altas_capacidades: 11 documentos (692 fragmentos), salud_mental: 19 documentos (288 fragmentos), discapacidad_auditiva: 2 documentos (220 fragmentos), enfermedad: 4 documentos (145 fragmentos), discapacidad_visual: 2 documentos (90 fragmentos), tea: 20 documentos (72 fragmentos), dea: 3 documentos (37 fragmentos), tdah: 4 documentos (37 fragmentos), tourette: 2 documentos (28 fragmentos), regulacion_emocional: 3 documentos (25 fragmentos), tel: 6 documentos (24 fragmentos), dislexia: 2 documentos (10 fragmentos), conducta: 6 documentos (9 fragmentos), discalculia: 2 documentos (8 fragmentos), disortografia: 1 documentos (8 fragmentos), dga: 1 documentos (6 fragmentos), cil: 1 documentos (2 fragmentos), discapacidad_intelectual: 2 documentos (2 fragmentos), discapacidad_motora: 2 documentos (2 fragmentos), dispraxia: 1 documentos (2 fragmentos), sordoceguera: 1 documentos (2 fragmentos), pas: 1 documentos (1 fragmentos) · 7 ms
- Paso 2: `comparar_periodos` intervalo=mes, agrupar_por=tipo_necesidad → Total: 128 documentos y 2863 fragmentos. Por month (fecha de carga): · 10 ms

Respuesta:

> Según los datos del índice proporcionados, la información disponible corresponde únicamente al mes de **diciembre de 2026** [datos]. Por lo tanto, no es posible determinar cuántos documentos se han incorporado en otros meses ni desglosar la distribución por necesidad para periodos anteriores a esta fecha.  Para el mes de diciembre de 2026, los conteos por tipo de necesidad son los siguientes: *   **General:** 32 documentos [datos] *   **Salud mental:** 19 documentos [datos] *   **TEA (Trastorno del Espectro Autista):** 20 documentos [datos] *   **Altas capacidades:** 11 documentos [datos] *   **Enfermedad:** 4 documentos [datos] *   **TDAH:** 4 documentos [datos] *   **TEL (Trastorno del Espectro del Lenguaje):** 6 documentos [datos] *   **Discapacidad auditiva:** 2 documentos [datos] *   

### 7. ¿Qué pautas sobre TEA se han incorporado al corpus desde el 1 de diciembre de 2026?

Fichero: [`07_filtro_fecha.json`](07_filtro_fecha.json) · nota del reranker 0.9997 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=¿Qué pautas sobre TEA se han incorporado al corpus desde el 1 de diciembre de 2026? → Mejor nota del reranker: 0.9099 (NO hay respuesta fiable). · 475 ms
- Paso 1: `buscar_semantica` consulta=pautas estrategias intervenciones alumnado TEA Trastorno del espectro autista, desde=2026-12-01 → Mejor nota del reranker: 0.9997 (hay respuesta fiable). · 532 ms
- Paso 2: `buscar_palabras_clave` consulta=TEA Trastorno del espectro autista pautas guías, desde=2026-12-01 → Mejor nota del reranker: 0.9984 (hay respuesta fiable). · 347 ms

Respuesta:

> No encuentro esa información en los documentos disponibles.  Los fragmentos proporcionados contienen definiciones, características, intervenciones y pautas generales para la inclusión del alumnado con Trastorno del Espectro Autista (TEA) [1][2][3][4][5], pero no incluyen ninguna mención a fechas de incorporación específicas ni referencias a un corpus actualizado desde el 1 de diciembre de 2026. Por lo tanto, no es posible determinar qué pautas se han incorporado en esa fecha concreta basándose únicamente en la información suministrada.

### 8. ¿Cuántas guías hay sobre dislexia y qué adaptaciones proponen para los exámenes?

Fichero: [`08_varias_partes.json`](08_varias_partes.json) · nota del reranker 0.9974 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=¿Cuántas guías hay sobre dislexia y qué adaptaciones proponen para los exámenes? → Mejor nota del reranker: 0.8808 (NO hay respuesta fiable). · 519 ms
- Paso 1: `buscar_semantica` consulta=adaptaciones exámenes dislexia evaluación, tipo_necesidad=dislexia → Mejor nota del reranker: 0.9974 (hay respuesta fiable). · 181 ms
- Paso 2: `buscar_palabras_clave` consulta=dislexia adaptaciones exámenes evaluación, tipo_necesidad=dislexia → Mejor nota del reranker: 0.9968 (hay respuesta fiable). · 153 ms

Respuesta:

> No encuentro esa información en los documentos disponibles.  Los fragmentos proporcionados contienen pautas detalladas sobre **adaptaciones para exámenes** (como ampliar el tiempo, lectura inicial del examen en voz alta, uso de ordenador, anticipar instrucciones y revisar la estructura del examen) [1], pero no especifican cuántas guías existen ni enumeran títulos de documentos distintos. Por lo tanto, no puedo citar una cantidad concreta de guías basándome en los textos.

### 9. ¿Cuál es la receta tradicional de la paella valenciana?

Fichero: [`09_fuera_del_corpus.json`](09_fuera_del_corpus.json) · nota del reranker 0.0049 (umbral 0.95)

Traza del agente:

- Paso 0: `buscar_semantica` (inicial) consulta=¿Cuál es la receta tradicional de la paella valenciana? → Mejor nota del reranker: 0.0022 (NO hay respuesta fiable). · 468 ms
- Paso 1: `buscar_palabras_clave` consulta=paella valenciana receta → Mejor nota del reranker: 0.0006 (NO hay respuesta fiable). · 691 ms
- Paso 2: `buscar_semantica` consulta=comida tradicional valenciana gastronomía → Mejor nota del reranker: 0.0049 (NO hay respuesta fiable). · 492 ms

Respuesta:

> No encuentro esa información en los documentos disponibles.
