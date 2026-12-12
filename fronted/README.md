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
| `estilo.css`               | Letras, maquetación y detalles visuales encima del tema. |
| `.streamlit/config.toml`   | Colores base del tema de Streamlit. |

## Decisiones de diseño

- **Idea**: una guía de consulta. Cada cita `[n]` de la respuesta se marca como un
  subrayado de fosforito y las guías de las que sale aparecen en el margen derecho, como
  las notas que toma un profesor al leer.
- **Letras**: Atkinson Hyperlegible Next en la interfaz (diseñada para personas con baja
  visión) y Literata en las respuestas, pensada para leer textos largos.
- **Colores**: verde pino sobre un papel gris verdoso, con el amarillo fosforito reservado
  para las citas.
- Al pasar el ratón por una cita se ilumina su guía en el margen; al pulsarla, la página
  salta a ella. Se hace solo con CSS (`:has`), sin JavaScript.
- Cuando el reranker no llega al umbral, la página explica por qué no responde y deja
  plegados los fragmentos más parecidos.
- El texto del modelo se escapa antes de mostrarlo: si el LLM escribe HTML, se ve como
  texto y no se ejecuta.
- En móvil, el margen pasa debajo de la respuesta.
