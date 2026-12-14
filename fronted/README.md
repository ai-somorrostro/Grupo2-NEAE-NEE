# Página del asistente NEAE (Streamlit)

Es la página que usa el docente para hablar con el chatbot de [`chatbot/`](../chatbot/README.md).
Está hecha con Streamlit y llama a `chatbot.asistente.responder()`. La carpeta `frontend/` guarda
la primera versión de la página, que ya no se usa.

## Arrancar

Con el entorno virtual activado y la API de búsqueda y Ollama en marcha:

```bash
cd fronted
streamlit run app.py
```

Hay que arrancarla **desde dentro de `fronted/`** para que Streamlit lea el tema de
`fronted/.streamlit/config.toml`. Si se arranca desde la raíz, usa el tema de `frontend/` y los
colores no cuadran.

En el servidor se levanta sola con el servicio `frontend` del `docker-compose.yml` de la raíz.

## Modo de prueba (sin API ni Ollama)

Para ver cómo queda la página con respuestas de ejemplo:

```bash
cd fronted
streamlit run demo.py
```

Usa el código real del chatbot y solo sustituye las llamadas a la API y a Ollama. Arriba aparece
la etiqueta «Modo de prueba: respuestas de ejemplo». Las guías y respuestas son inventadas para
la prueba y no salen de los documentos del proyecto.

- Responde a las cuatro preguntas de la portada y a preguntas sobre TDAH.
- Cualquier otra pregunta (por ejemplo, «¿Qué tiempo hace hoy?») muestra el caso
  «No encuentro esa información».
- El filtro por necesidad también funciona: con «TDAH» elegido, una pregunta sobre dislexia no
  encuentra nada.
- Los casos de aula solo se comprueban, no se guardan.

## Archivos

| Archivo | Qué hace |
|---|---|
| `app.py` | La página: portada, conversación, barra lateral y caja de pregunta. |
| `demo.py` | Modo de prueba con respuestas de ejemplo (ver arriba). |
| `estilo.css` | Letras, maquetación y detalles visuales encima del tema. |
| `.streamlit/config.toml` | Colores base del tema de Streamlit. |
| `Dockerfile`, `requirements.txt` | Imagen del servicio `frontend` del `docker-compose.yml`. |

## Cómo está pensada

### Aspecto

- **Idea**: una guía de consulta. Cada cita `[n]` de la respuesta se marca como un subrayado de
  fosforito y las guías de las que sale aparecen debajo, como fichas numeradas.
- **Letras**: Atkinson Hyperlegible Next en la interfaz (diseñada para personas con baja visión)
  y Literata en las respuestas, pensada para leer textos largos.
- **Colores**: verde pino sobre un papel gris verdoso, con el amarillo fosforito reservado para
  las citas. La respuesta va en una hoja algo más clara que el fondo, para separarla de la
  pregunta.
- **Una sola columna centrada**: la pregunta, la respuesta y las guías consultadas van en una
  columna del mismo ancho que la caja de pregunta (46rem). Las guías salen debajo de la
  respuesta como fichas en dos columnas (en móvil, una).
- **Portada**: cabe entera en pantalla sin bajar. La palabra «alumnado» del titular va
  subrayada con fosforito y las preguntas de ejemplo son tarjetas en dos columnas con el tema
  encima (`EJEMPLOS` en `app.py`).
- **Modo oscuro**: cambia los colores con CSS (`:root:has(.st-key-tema_oscuro)` en `estilo.css`)
  y se recuerda en la dirección (`?tema=oscuro`).

### Respuestas y citas

- Al pasar el ratón por una cita se ilumina su guía; al pulsarla, la página salta a ella. El
  resaltado se hace solo con CSS (`:has`). El salto necesita un pequeño script, porque Streamlit
  mantiene la conversación pegada al final y los enlaces `#...` no bajan solos; por eso hace
  falta Streamlit 1.50 o más nuevo (`st.html(..., unsafe_allow_javascript=True)`).
- Cuando el reranker no llega al umbral, la página explica por qué no responde y deja plegados
  los fragmentos más parecidos.
- Debajo de cada respuesta hay un aviso de que está generada con IA (y el tiempo que ha
  tardado), para que se compruebe en la guía citada.
- El texto del modelo se escapa antes de mostrarlo: si el LLM escribe HTML, se ve como texto y
  no se ejecuta.
- **Memoria**: cada pregunta se manda a `responder()` con las anteriores. Si es de seguimiento
  («¿y en secundaria?»), el LLM la completa antes de buscar (`pregunta_completa()` en
  `chatbot/generador.py`) y la página enseña «Entendida como: …».

### Filtro por necesidad

El desplegable «Buscar en las guías sobre» de la barra lateral manda `tipo_necesidad` a la API,
que solo busca en las guías de esa necesidad. La lista se pide a la API (`GET /necesidades`, así
solo salen las que tienen guías en el índice); si no responde, se lee de
`config/diccionario_necesidades.csv`. Debajo de cada pregunta se ve qué filtro se usó y, si no
encuentra nada, sugiere volver a «Todas las necesidades». El buscador local de respaldo no
tiene ese dato y lo ignora.

### Barra lateral

En móvil se abre con el botón de arriba a la izquierda.

- **Nueva conversación**.
- *Buscar en*: el selector de necesidad.
- *Conversaciones*: las conversaciones guardadas, un JSON cada una en `data/conversaciones/`
  (fuera de git; las del modo de prueba van a `data/conversaciones_prueba/`). Al pulsar una se
  abre entera. Debajo están **Descargar** (Markdown con las respuestas y las guías de cada una)
  y **Borrar**. Se guardan en el servidor, así que todo el que abre la página ve la misma lista.
- *Estado*: si la API responde y cuántos fragmentos hay en el índice.
- **Modo oscuro**.

### Compartir un caso de aula

El botón de arriba a la derecha abre una ventana con el mismo esquema que los casos de
[`casos_uso/`](../casos_uso/README.md): necesidad, etapa, curso, problema, solución, medidas y
resultado. Hay que marcar que el caso no lleva datos personales.

El caso se comprueba con las mismas reglas que `scripts/05_generar_casos.py` (campos completos,
en castellano y no repetido) y se manda al topic `casos_uso` de Kafka con `origen: caso_real` y
`simulado: false`. `consumer_casos.py` lo guarda en `data/casos/casos_simulados.json` con un id
`caso-real-...`. Si Kafka no está arrancado, se guarda directamente con las mismas reglas.
