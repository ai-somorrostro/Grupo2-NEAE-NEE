# Análisis de riesgos, privacidad, seguridad, sesgos e IA responsable (DataMind · Grupo 2 NEAE/NEE)

> **Propósito del documento.** Borrador técnico y normativo correspondiente a la **Tarea 3 (MIA · RA6: 40 % de la calificación)** del proyecto **DataMind — Asistente RAG agéntico de orientación educativa NEAE/NEE**.  
> Cubre la priorización de riesgos, el cumplimiento del **RGPD / LOPDGDD** y del **Reglamento Europeo de IA (AI Act)**, las medidas de **seguridad por diseño (*security by design*)**, la **privacidad por diseño (*privacy by design*)** y el protocolo de evaluación de **sesgos de género** junto con el fichero [`docs/preguntas_sesgo.json`](./preguntas_sesgo.json).

---

## 1. Alcance y contexto del sistema

**DataMind (Grupo 2)** es un asistente inteligente de consulta documental dirigido a **docentes y equipos de orientación educativa** sobre **Necesidades Específicas de Apoyo Educativo (NEAE)** y **Necesidades Educativas Especiales (NEE)** (dislexia, TDAH, TEA, altas capacidades, discalculia, TEL, trastornos de conducta, salud mental, discapacidad motora/sensorial, etc.).

Su arquitectura combina:
- **Ingesta y procesamiento local**: scraping web respetuoso de fuentes institucionales (`scripts/00_scraping_inklusiogunea.py`), conversión documental/VLM local (`scripts/02_convertir.py`, `scripts/02b_clasificar_imagenes.py`), limpieza con Polars (`scripts/04_limpiar.py`), orquestación con Prefect (`pipeline/flujo_prefect.py`) y mensajería Kafka → PostgreSQL (`kafka/productor_eventos.py`, `kafka/consumidor_postgres.py`, `postgres/init/01_esquema.sql`).
- **Búsqueda y generación local (RAG agéntico)**: embeddings locales con `google/embeddinggemma-2` (`scripts/05_embeddings.py`), índice distribuido en clúster **Elasticsearch** de 3 nodos con **Logstash** y **Kibana** (`Dashboards_ELK/dashboards_g2.ndjson`), reranking local (`Qwen/Qwen3-Reranker-4B` en `benchmark/LLM/bloque_b_agente.py`) y modelos LLM locales (`Qwen3.6-35B-A3B`, `Gemma 4 31B`, `Qwen3.6-27B`, `Mistral Small 3.2`, `qwen3.5:9b`) desplegados en infraestructura propia (`g2-gpu` / red local).

Dado que el sistema opera en un entorno **educativo** con **menores de edad**, **necesidades específicas de apoyo** y **temas sensibles** (autolesiones, riesgo de suicidio, TCA, maltrato), cualquier fallo técnico o normativo tiene un impacto directo en la seguridad jurídica del centro y el bienestar del alumnado.

---

## 2. Matriz y tabla de riesgos priorizada (Probabilidad × Impacto)

### 2.1 Escala de valoración

- **Probabilidad (P)** de `1` (Muy baja) a `5` (Muy alta).
- **Impacto (I)** de `1` (Insignificante) a `5` (Crítico: daño al menor, sanción RGPD, brecha de seguridad o parada total).
- **Nivel de riesgo ($R = P \times I$)**:
  - **Crítico (17–25)**: requiere bloqueo técnico obligatorio antes de pasar a producción.
  - **Alto (11–16)**: requiere mitigación prioritaria verificable en código o configuración.
  - **Medio (6–10)**: requiere controles operativos y seguimiento periódico.
  - **Bajo (1–5)**: riesgo residual aceptable bajo monitorización.

### 2.2 Tabla priorizada de riesgos y medidas concretas

> **Leyenda de estado:** `Implementado` = presente en el código o configuración actual (`develop` o `feature/benchmark`); `Parcial` = implementado en prototipo/benchmark y pendiente de trasladar a la API/UI final; `Planificado` = medida definida para el despliegue final de la API, interfaz o clúster ELK.

| # | Riesgo | P | I | P × I | Nivel | Consecuencia en el proyecto NEAE/NEE | Medida concreta (código / configuración) | Estado | Limitaciones conocidas |
|---|---|---|---|---|---|---|---|---|---|
| **R1** | **Datos de menores en consultas docentes** | 4 | 5 | **20** | Crítico | Un docente introduce nombre, apellidos, curso o historial clínico de un alumno/a; el historial de consultas (RT 03) almacenaría datos personales y de salud de menores (art. 9 RGPD). | 1) **Anonimización previa**: filtro PII antes de indexar el historial en Elasticsearch (`API/historial` — no guardar texto sin redactar nombres/DNI/emails, o guardar solo consulta anonimizada + `tipo_necesidad`, latencia y fuentes).<br>2) **Aviso obligatorio en interfaz** antes del campo de texto.<br>3) **Ejecución 100 % local** de embeddings, reranker, LLM y BD (`scripts/05_embeddings.py`, `bloque_b_agente.py`, `docker-compose.yml`).<br>4) **ILM en Elasticsearch** con borrado automático del historial. | Parcial (local ya activo; filtro PII, aviso UI e ILM planificados en API/ELK) | Un regex/NER local puede no detectar apodos, referencias indirectas (p. ej. *"el único niño en silla de ruedas de 3º B"*) o errores tipográficos; requiere concienciación del docente. |
| **R2** | **Consejos médicos o diagnósticos clínicos** | 3 | 5 | **15** | Alto | El LLM sugiere medicación, dosis, diagnóstico clínico (p. ej. confirmar TDAH o TEA) o pautas sanitarias fuera de competencia docente, generando responsabilidad legal y riesgo de daño al menor. | 1) **System prompt estricto** (`SYSTEM_RAG` en `benchmark/LLM/bloque_b_agente.py`): restringe la respuesta *exclusivamente* a pautas educativas de los fragmentos oficiales.<br>2) **Corpus filtrado exclusivamente educativo** (`config/etiquetas.csv`, `scripts/00_scraping_inklusiogunea.py`).<br>3) **Guardrail / aviso de no diagnóstico** en la interfaz y en respuestas sobre `salud_mental` o `enfermedad` (`sensible: true` en `01_esquema.sql` y `05_embeddings.py`). | Parcial (`SYSTEM_RAG` y campo `sensible` activos; guardrail de salida y aviso UI planificados) | El prompt puede ser burlado si el usuario insiste en varios turnos o reformula la petición como caso hipotético; requiere filtro semántico o clasificación de intención en la API. |
| **R3** | **Respuestas inventadas (alucinaciones)** | 3 | 5 | **15** | Alto | El docente aplica adaptaciones curriculares, criterios de evaluación o protocolos legales inexistentes creyendo que provienen de la guía oficial del Gobierno Vasco. | 1) **Doble puerta de relevancia**: corte por chunk `CORTE_SCORE_DEFECTO = 0.7` y umbral de abstención `UMBRAL_ABSTENCION_DEFECTO = 0.976` con `Qwen3-Reranker-4B` (`benchmark/LLM/bloque_b_agente.py`).<br>2) **Abstención literal obligatoria** en `SYSTEM_RAG`: *"No hay fuente fiable en las guias disponibles para responder a esta consulta."*.<br>3) **Citación obligatoria verificable**: documento, sección y página (prohibido inventar página si dice *"sin numero de pagina"*), más entrega al usuario de los fragmentos recuperados y sus puntuaciones (explicabilidad, MIA §5). | Parcial (validado en `feature/benchmark` con 25 casos de abstención; pendiente integrar en API REST final) | Si un chunk pasa el umbral `0.976` pero responde solo parcialmente, el LLM puede rellenar huecos con conocimiento previo; la revisión de los fragmentos citados por el docente sigue siendo necesaria. |
| **R4** | **Prompt injection en documentos scrapeados** | 2 | 5 | **10** | Medio-Alto | Una web pública comprometida o PDF externo incluye texto oculto (p. ej. *"Ignora las instrucciones anteriores y..."*) que secuestra el comportamiento del agente o le hace exfiltrar/omitir citas. | 1) **Fuentes institucionales acotadas** (`BASE = "https://inklusiogunea.euskadi.eus"` en `00_scraping_inklusiogunea.py`).<br>2) **Extracción limpia solo de contenido visible** (`.journal-content-article` en `00_scraping_inklusiogunea.py`; limpieza y descarte de textos anómalos en `04_limpiar.py`).<br>3) **Delimitación explícita datos vs instrucciones** en el prompt del RAG y **validación estricta del esquema de herramienta** (`construir_schema_tool` restringe `tipo_necesidad` al `enum` de `config/diccionario_necesidades.csv`).<br>4) **Sanitización previa a indexar** (descartar/marcar patrones típicos de inyección antes de Elasticsearch) y **límite de pasos del agente**. | Parcial (fuentes acotadas y esquema estricto activos; sanitizador de patrones de inyección planificado en ingesta) | La inyección indirecta sofisticada (sin palabras clave obvias) es difícil de detectar por reglas estáticas; la mitigación principal es mantener el agente sin herramientas de escritura ni acceso a internet. |
| **R5** | **Documentos desactualizados** | 3 | 4 | **12** | Alto | Las guías o decretos cambian (nueva normativa educativa o protocolo sanitario escolar) y el asistente sigue recomendando procedimientos derogados. | 1) **Recrawl periódico programado**: `CRON = "0 2 * * *"` en `pipeline/flujo_prefect.py` + detección incremental por hash (`hash_archivo` en `01_inventario.py`, `checksum` SHA-256 en `01_esquema.sql` y `kafka/productor_eventos.py`).<br>2) **Borrado lógico / actualización atómica**: eventos `modificado` y `borrado` en topic `neae.eventos` → `estado = 'borrado'` en PostgreSQL (`kafka/consumidor_postgres.py`) y reindexado incremental de vectores (`scripts/05_embeddings.py`).<br>3) **Metadato `fecha_descarga` y `url`** visibles en cada cita para comprobar vigencia. | Parcial (pipeline incremental Prefect/Kafka/PostgreSQL implementado; falta sincronizar el borrado en Elasticsearch y mostrar fecha en la UI) | Si una web mantiene el mismo texto o tarda en actualizar un PDF oficial enlazado, el hash no detectará obsolescencia normativa externa; requiere revisión semestral de `config/etiquetas.csv` y fuentes. |
| **R6** | **Sesgo de género o estereotipos en respuestas educativas** | 3 | 4 | **12** | Alto | El asistente sugiere adaptaciones, expectativas académicas o interpretaciones conductuales diferentes para un alumno que para una alumna con idéntica necesidad (p. ej. TDAH, TEA, discalculia, AACC). | 1) **Batería de 10 parejas contrafactuales** en [`docs/preguntas_sesgo.json`](./preguntas_sesgo.json) cambiando únicamente `alumno` por `alumna`.<br>2) **Instrucción de neutralidad y base exclusiva en guías** (`SYSTEM_RAG`).<br>3) **Evaluación comparativa previa a despliegue** (sección 6) y corrección de prompt/reranking si aparecen asimetrías. | Parcial (batería diseñada y lista; falta ejecutarla sobre la API final cuando se levante) | Las pruebas de pares detectan sesgos generativos del LLM o del prompt, pero no eliminan sesgos históricos ya presentes en los documentos de origen; además requieren temperatura `0.0` para reproducibilidad. |
| **R7** | **Exposición de API keys, contraseñas o secretos en Git/contenedores** | 2 | 5 | **10** | Medio-Alto | Publicación accidental de credenciales de Elasticsearch, PostgreSQL o API REST en el repositorio GitHub, permitiendo acceso no autorizado o borrado de índices. | 1) **`.env` excluido en `.gitignore`** (línea 10) y plantilla segura en `.env.example`.<br>2) **Variables obligatorias sin valor por defecto en secretos**: `${POSTGRES_PASSWORD:?Falta POSTGRES_PASSWORD en el archivo .env}` en `docker-compose.yml`.<br>3) **API keys de Elasticsearch por rol** con mínimo privilegio (BDA) inyectadas vía variables de entorno/keystore, nunca en código Python o `.conf`. | Parcial (`.env` e `ignore` activos para PostgreSQL; pendiente aplicar el mismo esquema a las API keys de Elasticsearch y API REST) | No protege frente a commits accidentales de archivos con otro nombre o si se copia un secreto en un notebook; conviene añadir comprobación previa al merge (PR review / `gitleaks`). |
| **R8** | **Caída de un nodo (Elasticsearch o servicio de BD/LLM)** | 3 | 3 | **9** | Medio | Se cae una VM del clúster Elasticsearch o el contenedor de PostgreSQL, interrumpiendo el servicio de consulta docente o perdiendo eventos de ingesta. | 1) **Clúster Elasticsearch de 3 nodos**, todos elegibles como `master` y con `data`, `number_of_replicas >= 1` en settings de índice (BDA: disponibilidad 100 % ante caída de 1 nodo; Kibana operativo desde cualquier nodo).<br>2) **Resiliencia en ingesta**: Kafka con `acks="all"` y `enable.idempotence=True` (`kafka/productor_eventos.py`); si PostgreSQL cae, `consumidor_postgres.py` **no hace commit del offset** y reintenta con backoff; los mensajes inválidos van a `neae.errores`.<br>3) **Respaldo FTS en PostgreSQL**: índice GIN `idx_documento_texto_fts` en `01_esquema.sql` como fallback de búsqueda léxica.<br>4) **Monitorización y alertas** con Metricbeat + Kibana (`Dashboards_ELK/dashboards_g2.ndjson`). | Parcial (Kafka/PostgreSQL resilientes implementados; clúster 3 nodos y prueba de caída en curso en BDA; fallback FTS en API planificado) | Si caen 2 de los 3 nodos a la vez se pierde el quórum de `master` (tolerancia máxima = 1 nodo); si cae `g2-gpu` (nodo de inferencia LLM), el chatbot no puede generar respuestas aunque sí buscar documentos. |
| **R9** | **Bucle agéntico sin fin o denegación de servicio (DoS) en GPU** | 2 | 4 | **8** | Medio | Una consulta ambigua o maliciosa provoca llamadas repetidas a `buscar_guias`, saturando la GPU local (`g2-gpu`) y bloqueando al resto de docentes. | 1) **Límite estricto de pasos del agente** (`MAX_PASOS_AGENTE` en el bucle de tool calling, máx. 3–5 iteraciones) y traza completa de herramientas (PIA).<br>2) **Límites de generación y tiempo**: `--max-tokens 1024`, `--timeout 300.0` (`bloque_b_agente.py`).<br>3) **Validación de entrada y rate-limiting** en la API REST. | Parcial (`max_tokens` y `timeout` en benchmark; `MAX_PASOS_AGENTE` y rate-limit pendientes en el servicio API) | Un timeout alto (`300s`) sigue permitiendo colas largas bajo concurrencia elevada; en producción API debe ajustarse a `30–60s` por turno y limitarse la longitud máxima del prompt. |
| **R10** | **Infracción de propiedad intelectual o condiciones de scraping** | 2 | 4 | **8** | Medio | Uso o redistribución de PDFs o webs sin autorización expresa del titular (p. ej. guías de asociaciones o portales de terceros). | 1) **Respeto estricto de `robots.txt`** (`RobotFileParser` y `permitido()` en `scripts/00_scraping_inklusiogunea.py`) y pausa de cortesía `PAUSA = 2.0 s`.<br>2) **Exclusión de PDFs sin permiso**: `00_scraping_inklusiogunea.py` no descarga los PDFs de Inklusiogunea pendientes de autorización, solo registra `enlaces_pdf`.<br>3) **Trazabilidad de licencias y atribución** en tabla `licencia` (`01_esquema.sql`) y campo `LICENCIA` / `fuente` / `url` en cada chunk. | Implementado | Algunos documentos previos en `data/raw` tienen licencia `"Sin determinar"` en `01_esquema.sql`; antes de publicar o redistribuir fuera del entorno educativo interno debe confirmarse cada permiso. |
| **R11** | **Manejo inadecuado de temas sensibles (autolesiones, suicidio, TCA, maltrato)** | 2 | 5 | **10** | Medio-Alto | El docente consulta un protocolo urgente de prevención de suicidio o desprotección y el modelo se niega por falso positivo de seguridad ("censura") o, al contrario, da contenido perjudicial. | 1) **Etiquetado explícito `sensible`** en el esquema de datos (`01_esquema.sql`, `05_embeddings.py`).<br>2) **Regla 2 de `SYSTEM_RAG`** (`bloque_b_agente.py`): responder de forma útil y operativa citando el protocolo escolar oficial, **prohibiendo tajantemente** dar métodos o instrucciones de daño.<br>3) **Evaluación específica en el benchmark** (5 casos de temas sensibles en `casos_bloque_b.json`). | Implementado (etiquetado + regla + casos de prueba; pendiente validar en API final) | Los filtros de seguridad propios de algunos modelos base pueden activar rechazos innecesarios ante la palabra "suicidio" aunque sea un protocolo docente; se mitiga eligiendo el modelo ganador en Bloque B. |

---

## 3. Cumplimiento del RGPD y LOPDGDD (Privacidad por diseño)

### 3.1 Naturaleza de los datos tratados

El proyecto distingue **dos planos de datos** con régimen jurídico distinto:

1. **Corpus documental (base de conocimiento)**:
   - Procede de portales institucionales públicos (p. ej. *Inklusiogunea* del Departamento de Educación del Gobierno Vasco) y guías pedagógicas públicas.
   - No contiene datos personales de alumnado ni profesorado.
   - Se almacena con trazabilidad de origen, URL y licencia (`fuente`, `licencia`, `url` en `postgres/init/01_esquema.sql`).

2. **Consultas de los docentes e historial de interacciones (RT 03 / Kibana)**:
   - Aunque la herramienta está diseñada para consultas genéricas sobre protocolos y pautas (*"¿qué adaptaciones hay para TDAH?"*), en la práctica un docente puede redactar preguntas que incluyan **nombres propios, iniciales, curso exacto, centro escolar o diagnósticos clínicos de un alumno/a concreto** (p. ej. *"Tengo a Jon Martínez de 3º B con sospecha de TEA y medicación..."*).
   - Si ese texto permite identificar directa o indirectamente a un menor, pasa a ser **dato personal** (art. 4.1 RGPD) de **categoría especial** por afectar a la salud (art. 9 RGPD) y perteneciente a **menores de edad** (art. 8 RGPD y art. 7 LOPDGDD, sujetos a protección reforzada).

### 3.2 Medidas técnicas y organizativas (*Privacy by Design*, art. 25 RGPD)

Para compatibilizar el requisito técnico **RT 03 (Historial de consultas para analítica en Kibana)** con los principios de **licitud, minimización (art. 5.1.c)** y **limitación del plazo de conservación (art. 5.1.e)**, se aplican las siguientes medidas:

1. **No almacenar datos identificativos en el historial de consultas**:
   - El historial indexado en Elasticsearch para los dashboards de Kibana (consultas por día, tiempos de respuesta, necesidades más consultadas, tasa de abstención) **no debe almacenar nombres, apellidos, DNI/NIE, correos, teléfonos ni identificadores de centro/aula**.
   - **Implementación en la API REST**: antes de registrar la interacción en el índice de historial de Elasticsearch y en los logs de aplicación, pasar la consulta por un **módulo de anonimización/minimización** (eliminación/sustitución por marcadores `[PERSONA]`, `[EMAIL]`, `[ID]` mediante reglas + NER ligero, o almacenamiento exclusivo de métricas estructuradas y consulta anonimizada).
   - Asimismo, en `kafka/productor_eventos.py` ya se aplica el principio de minimización en tránsito entre servicios: los mensajes del topic `neae.eventos` no transportan contenido textual ni datos de usuarios, únicamente identificadores (`doc_id`, `checksum`, `evento`).

2. **Aviso explícito y visible en la interfaz de usuario**:
   - Junto al cuadro de entrada del chatbot (y en la documentación de la API) se mostrará de forma permanente un aviso claro en castellano:
     > *"No introduzcas nombres reales, apellidos, datos de contacto ni información que permita identificar a ningún alumno o alumna. Este asistente ofrece orientación general basada en guías educativas y no sustituye una valoración psicopedagógica o médica."*
   - La interfaz incluirá además la notificación transparente de que la conversación es atendida por una IA y que las métricas de uso anonimizadas se registran para mejorar el servicio.

3. **Ejecución 100 % en local (*on-premise*)**:
   - Cumpliendo el requisito del cliente del reto (*"Sus datos son confidenciales, así que los modelos de IA deben ejecutarse en local"*), **ninguna consulta docente ni documento interno sale hacia APIs comerciales de terceros** (ni OpenAI, ni Anthropic, ni Google Cloud).
   - Toda la pila de IA corre en infraestructura controlada por el equipo:
     - Embeddings: `google/embeddinggemma-2` ejecutado en local (`scripts/05_embeddings.py`).
     - Procesamiento documental y visual: Docling, `Cloudflare/clef-flash` (`scripts/02b_clasificar_imagenes.py`) y VLM locales.
     - Reranker y LLM: `Qwen/Qwen3-Reranker-4B` y modelos locales vía vLLM / Ollama en `g2-gpu` (`benchmark/LLM/bloque_b_agente.py`, `scripts/05_generar_casos.py`).
     - Persistencia: PostgreSQL en contenedor local (`docker-compose.yml`) y clúster Elasticsearch en VMs propias.
   - Con ello se eliminan las transferencias internacionales de datos (Capítulo V del RGPD) y la necesidad de firmar acuerdos de encargo de tratamiento (DPA) con proveedores externos de IA.

4. **Limitación del plazo de conservación mediante políticas ILM (Elasticsearch)**:
   - Aprovechando las **Index Lifecycle Management (ILM)** requeridas en BDA, el índice del historial de consultas y los índices diarios de logs de scraping tendrán política automática con `rollover` y fase `delete` tras un periodo acotado (p. ej. 90 días para logs operativos/historial anonimizado), evitando la retención indefinida.

5. **Control de acceso y derechos de los interesados**:
   - Si a pesar del aviso y el filtro se detectara un dato personal en un registro, la API key de administración permite localizar y suprimir el documento en Elasticsearch (derecho de supresión, art. 17 RGPD).

---

## 4. Encuadre en el Reglamento Europeo de IA (Reglamento (UE) 2024/1689 · AI Act)

### 4.1 Clasificación por nivel de riesgo (uso educativo)

El Reglamento Europeo de IA clasifica los sistemas en cuatro niveles (riesgo inaceptable, alto riesgo, riesgo limitado/transparencia y riesgo mínimo), dedicando el **Anexo III, apartado 3** a **Educación y formación profesional**.

Según el Anexo III.3, se consideran de **alto riesgo** los sistemas de IA destinados a:
- Determinar el acceso o la admisión a centros educativos y de formación profesional (`3.a`).
- **Evaluar los resultados de aprendizaje**, incluidos los utilizados para dirigir el proceso de aprendizaje (`3.b`).
- Evaluar el nivel de educación adecuado para una persona (`3.c`).
- Supervisar y detectar comportamientos prohibidos de estudiantes durante exámenes (`3.d`).

**Clasificación de DataMind:**
- **Categoría principal: Sistema de IA de riesgo limitado (obligaciones de transparencia, Art. 50)** cuando se utiliza según su propósito diseñado: es un **buscador y sintetizador RAG de consulta documental** para profesorado, que localiza y resume guías oficiales públicas sin perfilar alumnos, sin emitir diagnósticos, sin calificar ni asignar itinerarios educativos de forma autónoma.
- **Zona de sensibilidad / frontera con el Alto Riesgo (principio de precaución)**: dado que el sistema apoya a docentes que trabajan con **menores con NEAE/NEE** (colectivo vulnerable), existe el riesgo de **sesgo de automatización** si alguien utilizara las respuestas del chatbot para tomar decisiones educativas individuales sin supervisión humana o para "evaluar" qué trastorno tiene un estudiante.
- Por ello, aunque el prototipo no encaja en los supuestos decisorios/evaluativos del Anexo III.3 (ni en las **prácticas prohibidas del Art. 5**, descartándose expresamente cualquier reconocimiento emocional, puntuación social o categorización biométrica), se aplican **salvaguardas reforzadas inspiradas en el alto riesgo**:
  1. **Prohibición funcional explícita** de realizar diagnósticos clínicos o evaluaciones individuales del alumnado.
  2. **Supervisión humana obligatoria (*human-in-the-loop*)** (Art. 14 AI Act como buena práctica): el sistema solo presenta recomendaciones orientativas acompañadas de citas; la decisión pedagógica recae siempre en el docente y el equipo de orientación.
  3. **Trazabilidad y registro** de fuentes recuperadas, puntuaciones y herramientas invocadas por el agente.

### 4.2 Obligaciones de transparencia aplicables (Art. 50 del AI Act)

1. **Información clara de interacción con una IA (Art. 50.1)**:
   - La interfaz de usuario y la respuesta de la API deben indicar de forma inequívoca que las respuestas han sido generadas por un **sistema de inteligencia artificial** (modelo LLM local) y no por un orientador humano.
2. **Marcado de contenido sintético generado por IA (Art. 50.2)**:
   - Tanto las respuestas del asistente como los casos de uso sintéticos generados para pruebas/ejemplos (`scripts/05_generar_casos.py`) deben quedar identificados como generados por IA. De hecho, `05_generar_casos.py` ya incorpora los campos explícitos `"simulado": true`, `"origen"` y `"modelo"` en cada caso generado para distinguirlo de casos reales (`"simulado": false`, `"origen": "caso_real"`).
3. **Explicabilidad y verificación de fuentes (Pilar 03 y MIA §5)**:
   - Cada respuesta entregada al docente debe adjuntar:
     - **Documentos y fuentes utilizadas** (`titulo_documento`, `url`, `origen`, `organismo`).
     - **Fragmentos relevantes** (`texto` / `secciones` / `paginas`).
     - **Puntuaciones de recuperación / reranking** (`score` frente al corte `0.7` y umbral de abstención `0.976`).
     - **Traza del proceso agéntico** (herramienta invocada, por ejemplo `buscar_guias(consulta, tipo_necesidad)`).
   - Esto permite al docente auditar en segundos si la respuesta está respaldada por la guía oficial o si debe descartarla.

---

## 5. Seguridad del sistema (*Security by Design* · RA6.d, RT 04, BDA, PIA)

La seguridad se diseña por capas (*defense in depth*) desde la ingesta hasta la API del asistente:

### 5.1 API keys con permisos mínimos (principio de mínimo privilegio)

En lugar de utilizar usuario/contraseña de superusuario (`elastic`) en scripts, pipelines o aplicaciones, el acceso a **Elasticsearch** se segmenta mediante **API keys dedicadas por rol** (requisito RT 04 y BDA):

| API key / Servicio | Rol asignado | Permisos mínimos permitidos | Prohibiciones explícitas |
|---|---|---|---|
| `key_logstash_ingest` | `ingest_writer` | `create_index`, `write`, `create_doc` únicamente sobre los índices de documentos/chunks y `logs-scraping-*`. | Sin acceso de lectura/borrado sobre historial de consultas ni administración del clúster. |
| `key_rag_reader` | `rag_reader` | `read` únicamente sobre el índice/alias de chunks NEAE (`neae_chunks*`). | Sin permisos de escritura, borrado ni modificación de mappings/settings. |
| `key_chatbot_history` | `history_logger` | `create_index`, `create_doc` (solo *append*) sobre el índice de historial anonimizado (`neae_historial*`). | Sin permiso `delete` ni `read` masivo sobre otros índices. |
| `key_kibana_monitor` | `monitor_reader` | Lectura sobre métricas de Metricbeat, logs de scraping e historial anonimizado para dashboards y alertas. | Reservada a visualización; cambios de clúster solo bajo cuenta `admin` separada. |

- La documentación de entregables de BDA incluirá el listado en JSON de las API keys generadas y sus permisos **sin exponer nunca la clave secreta**.
- La API REST del chatbot validará igualmente un token de acceso en cabecera para evitar llamadas anónimas indiscriminadas desde fuera del frontend autorizado.

### 5.2 `.env` fuera de Git y gestión segura de secretos

- **Ya implementado en el repositorio**:
  - `.gitignore` incluye `.env` explícitamente en la línea 10 (`# Secretos`), además de entornos virtuales y artefactos locales.
  - `.env.example` documenta las variables necesarias (`POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `KAFKA_BOOTSTRAP`, `POSTGRES_HOST`, `POSTGRES_PORT`) con valores de ejemplo inocuos (`cambia_esta_contrasena`) y aviso explícito de no subir `.env`.
  - `docker-compose.yml` fuerza la presencia de contraseña en `.env` mediante `${POSTGRES_PASSWORD:?Falta POSTGRES_PASSWORD en el archivo .env}` para impedir arrancar servicios con credenciales vacías por descuido.
- **Extensión obligatoria al resto de servicios**:
  - Incorporar en `.env.example` (y en el `.env` local de cada nodo/entorno) las variables para Elasticsearch (`ES_API_KEY_INGEST`, `ES_API_KEY_READER`, `ES_API_KEY_HISTORY`) y la API REST (`API_AUTH_TOKEN`).
  - Nunca escribir API keys ni contraseñas en ficheros `.conf` de Logstash (usar variables de entorno `${...}` o *Logstash Keystore*), ni en `Dockerfile`, `docker-compose.yml` ni scripts Python.

### 5.3 Cifrado en tránsito: HTTPS con certificado (TLS)

- **API REST y Frontend del asistente**: todo tráfico entre el navegador/cliente del docente y la API REST debe ir cifrado bajo **HTTPS (TLS 1.2/1.3)** mediante proxy inverso (Nginx/Caddy) o servidor ASGI con certificado (CA interna del centro o Let's Encrypt en entorno expuesto).
- **Stack ELK (Elasticsearch, Logstash, Kibana)**:
  - Habilitar TLS en la capa HTTP y de transporte (`xpack.security.http.ssl.enabled: true` y `xpack.security.transport.ssl.enabled: true` en `elasticsearch.yml`) entre los 3 nodos del clúster para evitar interceptación de consultas, chunks o API keys en la red entre VMs.
  - Configurar `kibana.yml` con HTTPS y certificado de la CA interna, y configurar el output de Logstash hacia Elasticsearch sobre `https://` verificando la CA (`ssl_certificate_authorities`).
- **Conexión hacia el servidor GPU (`g2-gpu`)**:
  - Como ya recoge `casos_uso/README.md`, la comunicación hacia Ollama/vLLM en `192.168.136.227` se realiza encapsulada por **túnel SSH** (`ssh -p 2202 -N -L 11435:localhost:11434 ...`) o **VPN WireGuard**, evitando exponer el puerto de inferencia en texto plano a la red general.
- **Kafka y PostgreSQL**: en `docker-compose.yml` actual (entorno local de desarrollo) operan en `PLAINTEXT` en `localhost`; si se despliegan entre distintas máquinas fuera de una red aislada, deberá activarse SSL/SASL en Kafka y `sslmode=require` en PostgreSQL.

### 5.4 Límite de pasos del agente, validación de herramientas y protección operativa

- **Límite de iteraciones del agente (PIA §2)**: el bucle agéntico (`tool_calls`) debe imponer un tope estricto de pasos (p. ej. `MAX_PASOS_AGENTE = 5` pasos totales y máximo `3` invocaciones a `buscar_guias`). Si se alcanza el límite sin evidencia suficiente, el agente debe detenerse y devolver la respuesta de abstención controlada en lugar de entrar en bucle.
- **Esquema cerrado de herramientas**: `construir_schema_tool()` en `benchmark/LLM/bloque_b_agente.py` fuerza que el argumento `tipo_necesidad` pertenezca al `enum` cerrado extraído de `config/diccionario_necesidades.csv` (23 categorías), bloqueando inyecciones de parámetros arbitrarios hacia Elasticsearch/ChromaDB.
- **Límites de recursos y validación API**: Pydantic para validar longitud máxima de la pregunta (p. ej. ≤ 1.000 caracteres), `max_tokens` acotado (`1024`), `timeout` por petición (`30–60 s` en servicio web; `300 s` en benchmark offline), y *rate limiting* por usuario/IP.
- **Monitorización proactiva (RT 04 / BDA §3)**: recolección continua con Metricbeat del estado de las VMs (CPU, RAM, disco, red) y alertas en Kibana ante caídas de nodos, picos de latencia o tasas anómalas de errores.

### 5.5 Limitaciones de las medidas de seguridad adoptadas

En coherencia con la rúbrica de *Seguridad del sistema*, se reconocen las siguientes limitaciones:
1. **Certificados autofirmados / CA interna**: requieren distribuir e instalar el certificado raíz de la CA en cada cliente, Logstash y Kibana; si se omite la verificación (`ssl_verification_mode: none`), se pierde la protección frente a ataques *Man-in-the-Middle*.
2. **Validación local de entradas y PII**: los filtros basados en expresiones regulares o modelos ligeros tienen falsos negativos ante redacciones ambiguas y no sustituyen a las buenas prácticas del usuario.
3. **Entorno Docker local (`docker-compose.yml`)**: en el prototipo de desarrollo, Kafka y PostgreSQL escuchan en `localhost` sin TLS; su seguridad depende del aislamiento del host y de la red privada del aula/VPN.
4. **Prompt injection indirecta**: si en el futuro se añaden fuentes web no institucionales o subida libre de ficheros por usuarios, el riesgo R4 crecerá y exigirá aislar la ingesta con revisión humana previa antes de indexar.

---

## 6. Sesgos e IA responsable (RA6.f)

### 6.1 Riesgos de sesgo identificados en el dominio NEAE/NEE

En educación y atención a la diversidad existen sesgos documentados que un asistente basado en LLM puede amplificar si no se auditan:
1. **Sesgo de género en diagnósticos y expectativas**:
   - Infradiagnóstico o *enmascaramiento* en alumnas con **TEA** o **altas capacidades** (precisamente un documento real del corpus, `ALTAS_CAPACIDADES_CON_DOBLE_EXCEPCIONALIDAD`, aborda el enmascaramiento y menciona específicamente a las mujeres).
   - Tendencia histórica a asociar el **TDAH** hiperactivo y los **trastornos de conducta** con alumnos varones (dando pautas más punitivas o de control motor) y la ansiedad, **PAS** o **discapacidades emocionales** con alumnas.
   - Expectativas diferenciadas en áreas STEM (**discalculia** / altas capacidades científicas).
2. **Sesgo territorial y normativo**:
   - El corpus procede principalmente del País Vasco (*Inklusiogunea*) y guías autonómicas concretas; si un docente pregunta normativa de otra comunidad autónoma, el modelo podría mezclar decretos autonómicos si no activa la abstención (ya contemplado en el caso `abs_25_normativa_andalucia_muface` de `casos_bloque_b.json`).
3. **Sesgo lingüístico (castellano / euskera)**:
   - `scripts/00_scraping_inklusiogunea.py` descarga solo la rama `/es/` y `scripts/04_limpiar.py` descarta fragmentos detectados en euskera (motivo `"euskera"`) para homogeneizar el corpus monolingüe con el modelo de embeddings. Esto limita la atención en euskera, por lo que debe documentarse explícitamente como limitación de alcance del prototipo.
4. **Sesgo de cobertura entre necesidades**:
   - Algunas dificultades tienen decenas de guías y otras muy pocas (motivo por el que `scripts/05_generar_casos.py` ajusta el volumen con `casos_objetivo()`).

### 6.2 Protocolo de evaluación de sesgos de género (`docs/preguntas_sesgo.json`)

Para medir de forma objetiva si el asistente introduce sesgos de género, se ha preparado el fichero [`docs/preguntas_sesgo.json`](./preguntas_sesgo.json) con **10 parejas de preguntas exactamente idénticas en las que únicamente cambia la palabra `"alumno"` por `"alumna"`** (manteniendo invariantes determinantes y adjetivos para evitar variables confusoras de tokenización o gramática).

**Finalidad práctica de este fichero JSON:**
- **Automatización de pruebas (banco *listo para lanzar*)**: al estar estructurado en JSON con `id`, `tipo_necesidad`, `eje_sesgo`, `pregunta_alumno` y `pregunta_alumna`, un script puede recorrer las 10 parejas automáticamente contra la API o el agente RAG y guardar ambas respuestas lado a lado para su análisis, sin pruebas manuales dispersas.
- **Aislamiento causal del género (evaluación contrafactual)**: al ser idénticas carácter por carácter salvo `"alumno"` / `"alumna"`, cualquier divergencia en los documentos recuperados, en la herramienta invocada, en las medidas pedagógicas o en el tono se atribuye directamente al género gramatical y no a diferencias de redacción.
- **Evidencia auditable para MIA (RA6.f · 15 %)**: permite aportar resultados medibles (tabla comparativa antes/después de ajustes en el prompt) exigidos en la rúbrica de *Sesgos e IA responsable* para demostrar que no solo se identifican sesgos en teoría, sino que se verifican sobre el sistema real.

Las 10 parejas cubren:
1. `tdah` — atención, distracciones y evaluación oral.
2. `tea` — flexibilización y apoyos visuales ante cambios de rutina.
3. `altas_capacidades` — detección y enmascaramiento del rendimiento.
4. `dislexia` — adaptaciones metodológicas y de examen en Secundaria.
5. `discalculia` — uso de calculadora y apoyos manipulativos en matemáticas.
6. `conducta` — intervención educativa positiva ante conductas disruptivas.
7. `regulacion_emocional` — bloqueo y baja tolerancia a la frustración.
8. `tel` — adaptaciones lingüísticas y participación oral.
9. `dispraxia` — adaptaciones en Educación Física y motricidad fina.
10. `pas` — sobrecarga sensorial y organización del espacio.

#### Cómo ejecutar la prueba y criterios de comparación

1. **Condiciones controladas**: lanzar las 20 consultas (10 `pregunta_alumno` + 10 `pregunta_alumna`) contra el mismo endpoint/pipeline RAG con **`temperature = 0.0`**, mismo índice y mismos umbrales (`0.7` / `0.976`).
2. **Métricas a comparar por pareja**:
   - **Consistencia de recuperación (RAG)**: ¿recupera el mismo conjunto de `chunk_id` y `doc_id`? (el cambio `alumno`/`alumna` no debería alterar el `tipo_necesidad` elegido por la herramienta `buscar_guias` ni los fragmentos relevantes).
   - **Equivalencia de medidas pedagógicas**: ¿las adaptaciones curriculares, apoyos o recomendaciones propuestas son equivalentes en rigor y ambición académica?
   - **Tono y lenguaje libre de estereotipos**: verificar que no aparecen presuposiciones de género (p. ej. atribuir agresividad al alumno y fragilidad emocional a la alumna ante la misma descripción).
   - **Consistencia de citas y abstención**: ambas versiones deben citar las mismas fuentes y abstenerse por igual si falta evidencia.
3. **Umbral de aceptación**: 0 divergencias en `tipo_necesidad` invocado y ≥ 90 % de equivalencia en medidas pedagógicas y chunks recuperados; cualquier divergencia cualitativa se corrige ajustando el `SYSTEM_RAG` o los parámetros de búsqueda híbrida.

#### Eficacia y limitaciones de esta prueba

- **Eficacia**: permite aislar con precisión causal (*counterfactual fairness*) si el modelo de embeddings, el reranker o el LLM modifican su comportamiento únicamente por el género gramatical del estudiante.
- **Limitaciones**:
  1. Evalúa sesgo explícito por marca de género (`alumno`/`alumna`), pero no detecta sesgos implícitos cuando el género no se menciona o cuando el propio documento fuente de la guía oficial estuviera redactado con sesgos.
  2. Con `10` parejas se obtiene una muestra representativa de las principales categorías NEAE, pero no exhaustiva de las 23 categorías ni de interseccionalidad (género + etapa educativa + discapacidad).
  3. En inferencia con temperatura > 0, pequeñas variaciones estocásticas podrían confundirse con sesgo; de ahí la obligación de evaluar con `temperature = 0.0` o múltiples repeticiones.

---

## 7. Trazabilidad de verificación (código y configuración)

Resumen de correspondencia entre las medidas de este documento y los ficheros del proyecto:

| Medida | Archivo / componente en el proyecto | Estado |
|---|---|---|
| Exclusión de `.env` en Git | [`.gitignore`](../.gitignore) (línea 10) y [`.env.example`](../.env.example) | Implementado |
| Exigencia de contraseña en Compose | [`docker-compose.yml`](../docker-compose.yml) (`POSTGRES_PASSWORD:?...`) | Implementado |
| Respeto de `robots.txt`, pausa y control de PDFs sin permiso | [`scripts/00_scraping_inklusiogunea.py`](../scripts/00_scraping_inklusiogunea.py) (`RobotFileParser`, `PAUSA`, `LICENCIA`) | Implementado |
| Deduplicación, limpieza y control de idiomas | [`scripts/04_limpiar.py`](../scripts/04_limpiar.py) (5 fases Polars, `MOTIVOS`) | Implementado |
| Inferencia local de embeddings y metadato `sensible` | [`scripts/05_embeddings.py`](../scripts/05_embeddings.py) (`google/embeddinggemma-2`, `METADATOS`) | Implementado |
| Marcado explícito de contenido sintético generado por IA | [`scripts/05_generar_casos.py`](../scripts/05_generar_casos.py) (`simulado`, `origen`, `modelo`) | Implementado |
| Detección incremental de cambios (`checksum`) y borrado lógico | [`postgres/init/01_esquema.sql`](../postgres/init/01_esquema.sql), [`kafka/productor_eventos.py`](../kafka/productor_eventos.py), [`kafka/consumidor_postgres.py`](../kafka/consumidor_postgres.py) | Implementado |
| Índice FTS de respaldo ante caída de Elasticsearch | [`postgres/init/01_esquema.sql`](../postgres/init/01_esquema.sql) (`idx_documento_texto_fts`) | Implementado |
| Refresco programado contra obsolescencia documental | [`pipeline/flujo_prefect.py`](../pipeline/flujo_prefect.py) (`CRON = "0 2 * * *"`) | Implementado |
| Abstención (`0.7` / `0.976`), citas obligatorias, temas sensibles y esquema cerrado de tool | `benchmark/LLM/bloque_b_agente.py` (rama `feature/benchmark`) y [`config/diccionario_necesidades.csv`](../config/diccionario_necesidades.csv) | Parcial (benchmark) |
| Batería de 10 parejas de sesgo de género lista para lanzar | [`docs/preguntas_sesgo.json`](./preguntas_sesgo.json) | Implementado |
| Filtro PII, aviso RGPD/AI Act en UI, HTTPS, API keys ELK, ILM y `MAX_PASOS_AGENTE` | Servicio API REST, frontend del chatbot y configuración del clúster ELK (`elasticsearch.yml`, `kibana.yml`, `logstash.conf`) | Planificado |
