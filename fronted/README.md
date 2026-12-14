# Página del asistente NEAE (Streamlit)

Nueva versión del frontend del chatbot de `chatbot/`, hecha con Streamlit.
La versión anterior sigue en `frontend/`, sin cambios.

## Arrancar

Con el `.venv` activado y la API de búsqueda y Ollama en marcha:

```bash
cd fronted
streamlit run app.py
```

Hay que arrancarla **desde dentro de `fronted/`** para que Streamlit lea el tema de
`fronted/.streamlit/config.toml`. Si se arranca desde la raíz, usará el tema de
`frontend/` y los colores no cuadrarán.

## Modo de prueba (sin API ni Ollama)

Para ver cómo queda la página con respuestas de ejemplo:

```bash
cd fronted
streamlit run demo.py
```

Usa el código real del chatbot y solo sustituye las llamadas a la API y a Ollama.
Arriba aparece la etiqueta «Modo de prueba: respuestas de ejemplo». Las guías y respuestas
son inventadas para la prueba y no salen de los documentos del proyecto.

- Responde a las cuatro preguntas de la portada y a preguntas sobre TDAH.
- Cualquier otra pregunta (por ejemplo, «¿Qué tiempo hace hoy?») muestra el caso
  «No encuentro esa información».

## Archivos

| Archivo                    | Qué hace |
|----------------------------|----------|
| `app.py`                   | La página: portada, conversación y caja de pregunta. Llama a `chatbot.asistente.responder()`. |
| `demo.py`                  | Modo de prueba con respuestas de ejemplo (ver arriba). |
| `panel.py`                 | Panel de casos de aula en tiempo real (`streamlit run panel.py --server.port 8502`). Ver `casos_uso/README.md`, apartado 7. |
| `estilo.css`               | Letras, maquetación y detalles visuales encima del tema. |
| `.streamlit/config.toml`   | Colores base del tema de Streamlit. |

## Decisiones de diseño

- **Idea**: una guía de consulta. Cada cita `[n]` de la respuesta se marca como un
  subrayado de fosforito y las guías de las que sale aparecen debajo, como fichas numeradas.
- **Letras**: Atkinson Hyperlegible Next en la interfaz (diseñada para personas con baja
  visión) y Literata en las respuestas, pensada para leer textos largos.
- **Colores**: verde pino sobre un papel gris verdoso, con el amarillo fosforito reservado
  para las citas.
- Al pasar el ratón por una cita se ilumina su guía; al pulsarla, la página
  salta a ella. Se hace solo con CSS (`:has`), sin JavaScript.
- Cuando el reranker no llega al umbral, la página explica por qué no responde y deja
  plegados los fragmentos más parecidos.
- El texto del modelo se escapa antes de mostrarlo: si el LLM escribe HTML, se ve como
  texto y no se ejecuta.
- **Una sola columna centrada**: la pregunta, la respuesta y las guías consultadas van en
  una columna del mismo ancho que la caja de pregunta (46rem). Las guías salen debajo de la
  respuesta como fichas en dos columnas (en móvil, una).
- **Filtro por necesidad**: el desplegable «Buscar en las guías sobre» de la barra lateral manda `tipo_necesidad`
  a la API, que solo busca en las guías de esa necesidad. La lista se pide a la API
  (`GET /necesidades`, así solo salen las que tienen guías en el índice); si no responde, se
  lee de `config/diccionario_necesidades.csv`. Debajo de cada pregunta se ve qué filtro se usó
  y, si no encuentra nada, sugiere volver a «Todas las necesidades». El buscador local de
  respaldo no tiene ese dato y lo ignora.
- **Barra lateral** (en móvil se abre con el botón de arriba a la izquierda):
  - **Nueva conversación**.
  - *Buscar en*: el selector de necesidad.
  - *Conversaciones*: las conversaciones guardadas (un JSON cada una en `data/conversaciones/`,
    que está en `.gitignore`; las del modo de prueba van a `data/conversaciones_prueba/`).
    Al pulsar una se abre entera. Debajo, **Descargar** (Markdown con las respuestas y las
    guías de cada una) y **Borrar**. Ojo: se guardan en el servidor, así que cualquiera que
    abra la página ve la misma lista.
  - *Estado*: si la API responde y cuántos fragmentos hay en el índice.
  - **Modo oscuro**: cambia los colores con CSS (`:root:has(.st-key-tema_oscuro)` en
    `estilo.css`) y se recuerda en la dirección (`?tema=oscuro`).
- **Memoria**: cada pregunta se manda a `responder()` con las anteriores. Si es de
  seguimiento («¿y en secundaria?»), el LLM la completa antes de buscar
  (`pregunta_completa()` en `chatbot/generador.py`) y la página enseña «Entendida como: …».
- **Compartir un caso de aula** (botón arriba a la derecha): una ventana con el mismo
  esquema que los casos de `casos_uso/` (necesidad, etapa, curso, problema, solución,
  medidas y resultado). Se comprueba con las mismas reglas que `scripts/05_generar_casos.py`
  (campos, castellano, no repetido) y se manda al topic `casos_uso` de Kafka con
  `origen: caso_real` y `simulado: false`; el `consumer_casos.py` lo guarda en
  `data/casos/casos_simulados.json` con un id `caso-real-...`. Si Kafka no está arrancado,
  se guarda directamente con las mismas reglas. Hay que marcar que no lleva datos personales.
  En el modo de prueba solo se comprueba, no se guarda.
- Los saltos dentro de la página (citas) se hacen con un pequeño script, porque
  Streamlit mantiene la conversación pegada al final y los enlaces `#...` no bajaban solos.
  Necesita Streamlit 1.50 o más nuevo (`st.html(..., unsafe_allow_javascript=True)`).
- **Maquetación centrada**: la portada y la caja de pregunta van centradas, y la portada
  cabe entera en pantalla sin bajar.
- **Portada**: la palabra «alumnado» del titular va subrayada con fosforito y las preguntas
  de ejemplo son tarjetas en dos columnas con el tema encima (`EJEMPLOS` en `app.py`).
- La respuesta va en una hoja algo más clara que el fondo, para separarla de la pregunta y del margen.
- Debajo de cada respuesta hay un aviso de que está generada con IA (y el tiempo que ha
  tardado), para que se compruebe en la guía citada.
- En el modo de prueba el filtro también funciona: con «TDAH» elegido, una pregunta sobre
  dislexia no encuentra nada.
