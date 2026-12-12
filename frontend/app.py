"""
app.py · Frontend del chatbot NEAE con Streamlit
================================================
Arrancar (desde la raíz del repo, con el .venv activado):
    streamlit run frontend/app.py
 
- Los colores y letras generales están en .streamlit/config.toml (el "tema").
- Los retoques finos están en frontend/estilo.css.
- Streamlit vuelve a ejecutar este archivo entero cada vez que haces algo en la página.
  Por eso lo que hay que recordar (los mensajes del chat) se guarda en st.session_state.
"""
import html
import sys
import uuid
from pathlib import Path
 
import streamlit as st
 
CARPETA = Path(__file__).resolve().parent
sys.path.insert(0, str(CARPETA.parent))          # para que Python encuentre chatbot/
 
from chatbot import config  # noqa: E402
from chatbot.asistente import precargar, responder  # noqa: E402
 
EJEMPLOS = [
    "¿Qué es la dislexia?",
    "¿Qué signos de alerta indican un posible TCA?",
    "¿Qué pautas se recomiendan en el aula para alumnado con TEA?",
    "¿Cómo puedo adaptar un examen a un alumno con discapacidad intelectual?",
]
 
st.set_page_config(page_title="Asistente NEAE", page_icon=":material/school:", layout="centered",
                   initial_sidebar_state="collapsed")
st.markdown(f"<style>{(CARPETA / 'estilo.css').read_text(encoding='utf-8')}</style>",
            unsafe_allow_html=True)
 
if "mensajes" not in st.session_state:
    st.session_state.mensajes = []          # lista de {"rol": "user"/"assistant", ...}

if "sesion_id" not in st.session_state:
    st.session_state.sesion_id = str(uuid.uuid4())
 
 
@st.cache_resource(show_spinner="Cargando los modelos (solo la primera vez)…")
def cargar_modelos():
    """st.cache_resource: se ejecuta UNA vez por servidor, no en cada recarga de la página."""
    precargar()
    return True
 
 
cargar_modelos()
 
 
# ------------------------------------------------------------------ piezas
def boton_nueva():
    """Empieza una conversación nueva."""
    if st.button("Nueva conversación", icon=":material/add:"):
        st.session_state.mensajes = []
        st.session_state.sesion_id = str(uuid.uuid4())
        st.rerun()
 
 
def _pintar_fragmentos(fragmentos):
    for numero, f in enumerate(fragmentos, start=1):
        nota = f.get("puntuacion_reranker")
        nota_texto = f" · reranker {nota}" if nota is not None else ""
        texto = f["texto"][:600] + ("…" if len(f["texto"]) > 600 else "")
        st.markdown(
            f"<div class='fuente'>"
            f"<div class='fuente-titulo'>[{numero}] "
            f"{html.escape(f.get('titulo_documento') or '')}{nota_texto}</div>"
            f"<div class='fuente-doc'>{html.escape(f.get('documento') or '')}</div>"
            f"<div class='fuente-texto'>{html.escape(texto)}</div></div>",
            unsafe_allow_html=True)


def mostrar_fuentes(resultado):
    """Debajo de cada respuesta: las fuentes o el motivo de la abstención."""
    fragmentos = resultado.get("fragmentos") or []
    if resultado.get("abstencion"):
        nota = resultado.get("mejor_nota_reranker")
        umbral = resultado.get("umbral")
        if nota is not None and umbral is not None:
            st.info(f"No hay respuesta fiable: la mejor nota del reranker es {nota}, "
                    f"por debajo del umbral {umbral}.")
        if fragmentos:
            with st.expander(f"Fragmentos descartados ({len(fragmentos)})"):
                _pintar_fragmentos(fragmentos)
        return
    if not fragmentos:
        return
    with st.expander(f"Fuentes ({len(fragmentos)})"):
        _pintar_fragmentos(fragmentos)
 
 
# ------------------------------------------------------------------ cabecera
if not st.session_state.mensajes:
    # Portada: título grande y preguntas de ejemplo
    st.markdown("<div class='titulo-portada'>¿En qué te puedo ayudar con tu alumnado?</div>"
                "<div class='subtitulo-portada'>Pregunta sobre NEAE y NEE. Respondo solo con las "
                "guías del proyecto y te enseño de dónde sale cada dato.</div>",
                unsafe_allow_html=True)
    columnas = st.columns(2)
    for i, ejemplo in enumerate(EJEMPLOS):
        if columnas[i % 2].button(ejemplo, use_container_width=True, key=f"ej{i}"):
            st.session_state.pregunta_pendiente = ejemplo
else:
    izquierda, derecha = st.columns([3, 1])
    izquierda.markdown("<div class='titulo-chat'>Asistente NEAE</div>", unsafe_allow_html=True)
    with derecha:
        boton_nueva()
 
# ------------------------------------------------------------------ el chat
# 1. Pintar los mensajes que ya hay
for mensaje in st.session_state.mensajes:
    with st.chat_message(mensaje["rol"], avatar=":material/person:" if mensaje["rol"] == "user" else ":material/school:"):
        if mensaje["rol"] == "user":
            st.markdown(f"<div class='burbuja-usuario'>{html.escape(mensaje['texto'])}</div>",
                        unsafe_allow_html=True)
        else:
            st.markdown(mensaje["texto"])
            mostrar_fuentes(mensaje["resultado"])
 
# 2. Recoger una pregunta nueva (escrita o de un botón de ejemplo)
pregunta = st.chat_input("Escribe tu pregunta (por ejemplo: ¿qué adaptaciones necesita un alumno con TDAH?)",
                         max_chars=1000)
if not pregunta:
    pregunta = st.session_state.pop("pregunta_pendiente", None)
 
# 3. Responderla
if pregunta:
    st.session_state.mensajes.append({"rol": "user", "texto": pregunta})
    with st.spinner("Buscando en las guías y redactando la respuesta…"):
        try:
            resultado = responder(pregunta, sesion_id=st.session_state.sesion_id)
        except Exception as error:
            st.error(f"Algo ha fallado: {error}")
            st.stop()
    st.session_state.mensajes.append(
        {"rol": "assistant", "texto": resultado["respuesta"], "resultado": resultado})
    st.rerun()      # vuelve a pintar la página ya en modo chat
 