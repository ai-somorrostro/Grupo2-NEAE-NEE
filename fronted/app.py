"""
app.py · Página del asistente NEAE hecha con Streamlit
======================================================
Arrancar (con el .venv activado):
    cd fronted
    streamlit run app.py

- El tema (colores base) está en fronted/.streamlit/config.toml.
- El resto del aspecto está en fronted/estilo.css.
- Idea del diseño: una guía de consulta. Cada cita [n] de la respuesta se marca
  con fosforito y las guías de las que sale aparecen en el margen derecho.
- Streamlit vuelve a ejecutar este archivo entero cada vez que haces algo en la
  página; los mensajes se guardan en st.session_state para no perderlos.
"""
import html
import os
import re
import sys
import uuid
from pathlib import Path

import streamlit as st

CARPETA = Path(__file__).resolve().parent
sys.path.insert(0, str(CARPETA.parent))          # para que Python encuentre chatbot/

from chatbot.asistente import precargar, responder  # noqa: E402

EJEMPLOS = [
    "¿Qué es la dislexia y cómo se detecta en primaria?",
    "¿Qué signos de alerta indican un posible TCA?",
    "¿Qué pautas se recomiendan en el aula para alumnado con TEA?",
    "¿Cómo adapto un examen para un alumno con discapacidad intelectual?",
]
MAX_FRAGMENTO = 900       # caracteres que se enseñan de cada fragmento
MODO_PRUEBA = os.getenv("NEAE_MODO_PRUEBA") == "1"     # lo activa fronted/demo.py

st.set_page_config(page_title="Asistente NEAE", page_icon=":material/menu_book:",
                   layout="wide", initial_sidebar_state="collapsed")
st.html(f"<style>{(CARPETA / 'estilo.css').read_text(encoding='utf-8')}</style>")

if "mensajes" not in st.session_state:
    st.session_state.mensajes = []      # lista de {"pregunta", "resultado"} o {"pregunta", "error"}

if "sesion_id" not in st.session_state:
    st.session_state.sesion_id = str(uuid.uuid4())


@st.cache_resource(show_spinner="Preparando el modelo (solo la primera vez)…")
def cargar_modelos():
    """Se ejecuta UNA vez por servidor. Si falla no se guarda y se reintenta al recargar."""
    precargar()
    return True


try:
    cargar_modelos()
    AVISO = ""
except Exception as error:                       # la página sigue abierta y avisa arriba
    AVISO = f"La búsqueda no responde ({error}). Revisa la API y Ollama."


# ------------------------------------------------------------------ texto de las respuestas
def con_citas(texto, id_turno, total):
    """Escapa el HTML del modelo y convierte [1], [2][3] o [1, 2] en marcas de fosforito."""
    texto = html.escape(texto or "", quote=False)

    def marca(m):
        piezas = []
        for n in m.group(1).split(","):
            numero = int(n)
            if 1 <= numero <= total:
                piezas.append(f'<a class="cita c{numero}" href="#{id_turno}-f{numero}" '
                              f'title="Fuente {numero}">{numero}</a>')
        return "".join(piezas)

    return re.sub(r"\[(\d+(?:\s*,\s*\d+)*)\]", marca, texto)


def html_nota(fragmento, numero, id_turno):
    """Una guía del margen: número, título (con enlace si hay URL) y el fragmento plegado."""
    titulo = html.escape(fragmento.get("titulo_documento") or "Guía sin título")
    doc = fragmento.get("documento") or ""
    if doc.startswith(("http://", "https://")):
        titulo = f'<a href="{html.escape(doc)}" target="_blank" rel="noopener">{titulo}</a>'
    texto = (fragmento.get("texto") or "").strip()
    if len(texto) > MAX_FRAGMENTO:
        texto = texto[:MAX_FRAGMENTO].rsplit(" ", 1)[0] + "…"
    detalle = (f"<details><summary>Leer el fragmento</summary>"
               f"<p class='nota-texto'>{html.escape(texto)}</p></details>") if texto else ""
    return (f"<div class='nota n{numero}' id='{id_turno}-f{numero}'>"
            f"<span class='nota-numero'>{numero}</span>"
            f"<p class='nota-titulo'>{titulo}</p>{detalle}</div>")


def html_margen(resultado, id_turno):
    fragmentos = resultado.get("fragmentos") or []
    if not fragmentos:
        return ""
    notas = "".join(html_nota(f, i, id_turno) for i, f in enumerate(fragmentos, start=1))
    if resultado.get("abstencion"):
        return (f"<details class='margen descartados'><summary class='margen-titulo'>"
                f"Lo más parecido que he encontrado ({len(fragmentos)})</summary>{notas}</details>")
    titulo = "Guía consultada" if len(fragmentos) == 1 else f"Guías consultadas ({len(fragmentos)})"
    return f"<div class='margen'><p class='margen-titulo'>{titulo}</p>{notas}</div>"


def html_abstencion(resultado):
    nota, umbral = resultado.get("mejor_nota_reranker"), resultado.get("umbral")
    detalle = (f" La coincidencia más alta es {nota:.2f} y hace falta al menos {umbral:.2f}."
               if nota is not None and umbral is not None else "")
    return (f"<p class='sin-respuesta'>{html.escape(resultado['respuesta'])}</p>"
            f"<p class='sin-respuesta-detalle'>Las guías del proyecto no tratan esta pregunta "
            f"con suficiente seguridad, así que prefiero no inventar.{detalle} Prueba a nombrar "
            f"la necesidad concreta (por ejemplo, «TDAH» en lugar de «no para quieto»).</p>")


# ------------------------------------------------------------------ piezas de la página
def cabecera():
    marca, boton = st.container(key="cabecera").columns([4, 1], vertical_alignment="center")
    aviso = f"<span class='estado'>{html.escape(AVISO)}</span>" if AVISO else ""
    if MODO_PRUEBA:
        aviso += "<span class='modo-prueba'>Modo de prueba: respuestas de ejemplo</span>"
    marca.html(
        f"<div class='cabecera'><span class='marca'>Asistente NEAE</span>{aviso}</div>")
    if st.session_state.mensajes:
        with boton.container(key="nueva"):
            if st.button("Empezar de nuevo"):
                st.session_state.mensajes = []
                st.session_state.sesion_id = str(uuid.uuid4())
                st.rerun()


def portada():
    st.html(
        "<section class='portada'>"
        "<h1>¿Qué necesitas saber sobre tu alumnado?</h1>"
        "<p class='entradilla'>Pregunta sobre necesidades educativas: dislexia, TEA, TDAH, "
        "altas capacidades, adaptaciones en el aula… La respuesta sale de las guías del "
        "proyecto y cada dato lleva marcada la guía de la que procede, para que puedas "
        "comprobarlo.</p>"
        "<p class='ejemplos-titulo'>Algunas preguntas para empezar</p></section>")
    with st.container(key="ejemplos"):
        for i, ejemplo in enumerate(EJEMPLOS):
            if st.button(ejemplo, key=f"ej{i}", width="stretch"):
                st.session_state.pregunta_pendiente = ejemplo


def turno(numero, pregunta, cuerpo):
    """Dibuja una pregunta y, debajo, la respuesta y su margen. `cuerpo` rellena las columnas."""
    with st.container(key=f"turno_{numero}"):
        st.html(f"<p class='turno-pregunta'>{html.escape(pregunta)}</p>")
        izquierda, derecha = st.columns([2.35, 1], gap="large")
        cuerpo(izquierda, derecha)


def pintar_mensaje(numero, mensaje):
    id_turno = f"t{numero}"

    def cuerpo(izquierda, derecha):
        if "error" in mensaje:
            izquierda.html(f"<p class='error'>No he podido responder: "
                           f"{html.escape(mensaje['error'])}. Comprueba que la API de búsqueda "
                           f"y Ollama están en marcha y vuelve a preguntar.</p>")
            return
        resultado = mensaje["resultado"]
        total = len(resultado.get("fragmentos") or [])
        with izquierda.container(key=f"respuesta_{numero}"):
            if resultado.get("abstencion"):
                st.html(html_abstencion(resultado))
            else:
                st.markdown(con_citas(resultado["respuesta"], id_turno, total),
                            unsafe_allow_html=True)
        margen = html_margen(resultado, id_turno)
        if margen:
            derecha.html(margen)

    turno(numero, mensaje["pregunta"], cuerpo)


# ------------------------------------------------------------------ la página
cabecera()

if not st.session_state.mensajes:
    portada()

for numero, mensaje in enumerate(st.session_state.mensajes, start=1):
    pintar_mensaje(numero, mensaje)

pregunta = st.chat_input("Escribe tu pregunta", max_chars=1000)
if not pregunta:
    pregunta = st.session_state.pop("pregunta_pendiente", None)

if pregunta:
    pregunta = pregunta.strip()
    numero = len(st.session_state.mensajes) + 1

    def esperando(izquierda, _derecha):
        izquierda.html("<p class='esperando'><span>Buscando en las guías y redactando "
                       "la respuesta…</span></p>")

    if not st.session_state.mensajes:      # que la portada no se quede debajo
        st.html("<style>.portada, .st-key-ejemplos { display: none; }</style>")
    turno(numero, pregunta, esperando)
    try:
        resultado = responder(pregunta, sesion_id=st.session_state.sesion_id)
        st.session_state.mensajes.append({"pregunta": pregunta, "resultado": resultado})
    except Exception as error:
        st.session_state.mensajes.append({"pregunta": pregunta, "error": str(error).rstrip(".")})
    st.rerun()
