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
import csv
import html
import json
import os
import re
import sys
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

import streamlit as st

CARPETA = Path(__file__).resolve().parent
sys.path.insert(0, str(CARPETA.parent))          # para que Python encuentre chatbot/
sys.path.insert(0, str(CARPETA))                 # y dialogo_casos.py

from pydantic import ValidationError  # noqa: E402

from chatbot import cliente_api, config  # noqa: E402
from chatbot.anonimizar import anonimizar  # noqa: E402
from chatbot.asistente import precargar, responder  # noqa: E402
from chatbot.caso import Caso, casos, montar_json, motivo_rechazo  # noqa: E402
from chatbot.envio_casos import enviar_a_kafka  # noqa: E402
from dialogo_casos import campos_del_caso, dialogo_agente  # noqa: E402

EJEMPLOS = [            # (tema que se ve encima, pregunta)
    ("Dislexia", "¿Qué es la dislexia y cómo se detecta en primaria?"),
    ("Salud mental", "¿Qué signos de alerta indican un posible TCA?"),
    ("TEA", "¿Qué pautas se recomiendan en el aula para alumnado con TEA?"),
    ("Discapacidad intelectual", "¿Cómo adapto un examen para un alumno con discapacidad intelectual?"),
]
MODO_PRUEBA = os.getenv("NEAE_MODO_PRUEBA") == "1"     # lo activa fronted/demo.py
DICCIONARIO = CARPETA.parent / "config" / "diccionario_necesidades.csv"
TODAS = "Todas las necesidades"
# Conversaciones guardadas: un JSON por conversación (la carpeta está en .gitignore)
CONVERSACIONES = CARPETA.parent / "data" / ("conversaciones_prueba" if MODO_PRUEBA else "conversaciones")
MAX_CONVERSACIONES = 30   # cuántas se enseñan en la barra lateral
CONSERVAR_DIAS = 30       # las conversaciones guardadas se borran solas pasado este tiempo
MAX_PREGUNTAS_MINUTO = 6  # límite por docente (la API tiene además el suyo: api/limite.py)

AVISO_PRIVACIDAD = """
**Quién es el responsable.** Este asistente es un prototipo académico del Grupo 2 (DataMind)
del reto 1 de IA y Big Data. Si se usara en un centro, el responsable del tratamiento sería el
centro educativo o el Departamento de Educación que lo pusiera en marcha, y a él habría que
dirigirse para ejercer los derechos.

**Qué datos se recogen.** El texto de tus preguntas y de las respuestas, la necesidad que
filtras, las guías consultadas, los tiempos y un identificador anónimo de la sesión (no tu
nombre ni tu correo). No se recogen datos del navegador ni se usan cookies de seguimiento.

**Para qué.** Para responderte y, de forma agregada, para mejorar el servicio: ver qué
necesidades se consultan más, qué preguntas no tienen respuesta en las guías y cuánto tarda.

**Qué se hace con los datos personales.** Antes de guardar una consulta se quitan los nombres,
DNI, correos, teléfonos, fechas y cursos con grupo (se cambian por [PERSONA], [DNI]...). El
filtro no es perfecto: **no escribas nombres ni datos que permitan reconocer a un alumno o
alumna**, sobre todo de salud, porque son datos de menores y de categoría especial (art. 9 RGPD).

**Dónde y cuánto tiempo.** Todo se procesa en los servidores del centro (red de clase): ni la
pregunta ni las guías salen a servicios de IA externos. Las consultas anonimizadas se guardan
en Elasticsearch **90 días** y se borran solas (política ILM `politica-consultas-chatbot-g2`).
Las conversaciones de la barra lateral se guardan en el servidor **30 días** o hasta que pulses
«Borrar».

**Cómo evitar que se guarde.** Activa **«No guardar mis consultas»** en la barra lateral: tus
preguntas no se registran en Elasticsearch ni se guardan en la lista de conversaciones.

**Tus derechos.** Acceso, rectificación, supresión, oposición y limitación (arts. 15-21 RGPD).
Como las consultas se guardan sin tu nombre, para localizarlas hace falta el identificador de
sesión, que puedes ver aquí abajo.

**Es una IA.** Las respuestas las redacta un modelo de lenguaje a partir de las guías citadas
(AI Act, art. 50). Puede equivocarse: compruébalas en la guía original y no las uses para
diagnosticar ni para decidir sobre un alumno sin el equipo de orientación.
"""

st.set_page_config(page_title="Asistente NEAE", page_icon=":material/menu_book:",
                   layout="wide", initial_sidebar_state="auto")
st.html(f"<style>{(CARPETA / 'estilo.css').read_text(encoding='utf-8')}</style>")
# Los enlaces internos (#t1, #t1-f2...) no bajan solos porque Streamlit mantiene la
# conversación pegada al final. Este script hace el salto a mano (se instala una vez).
st.html("""<script>
if (!window.saltosNEAE) {
  window.saltosNEAE = true;
  document.addEventListener("click", (e) => {
    const enlace = e.target.closest("a[href^='#t']");
    const destino = enlace && document.getElementById(enlace.getAttribute("href").slice(1));
    if (!destino) return;
    e.preventDefault();
    const caja = destino.closest("[data-testid='stAppScrollToBottomContainer']")
                 || document.scrollingElement;
    caja.scrollTo({top: destino.getBoundingClientRect().top - caja.getBoundingClientRect().top
                        + caja.scrollTop - 24});
    if (destino.classList.contains("nota")) {          // ilumina la guía citada un momento
      destino.classList.add("destacada");
      setTimeout(() => destino.classList.remove("destacada"), 1600);
    }
  });
}
</script>""", unsafe_allow_javascript=True)

if "mensajes" not in st.session_state:
    st.session_state.mensajes = []      # lista de {"pregunta", "resultado"} o {"pregunta", "error"}
    st.session_state.conversacion = None  # id de la conversación guardada (None = nueva)

if "sesion_id" not in st.session_state:
    st.session_state.sesion_id = str(uuid.uuid4())


@st.cache_resource(show_spinner="Preparando el modelo (solo la primera vez)…")
def cargar_modelos():
    """Se ejecuta UNA vez por servidor. Si falla no se guarda y se reintenta al recargar."""
    precargar()
    return True


try:
    cargar_modelos()
    AVISO, AVISO_DETALLE = "", ""
except Exception as error:                       # la página sigue abierta y avisa arriba
    AVISO = "La búsqueda no responde: revisa la API y Ollama."
    AVISO_DETALLE = str(error)                   # se ve al pasar el ratón por el aviso


def _leer_diccionario():
    """{tipo_necesidad: (nombre, sigla)} de config/diccionario_necesidades.csv.
    La sigla es el primer sinónimo si va en mayúsculas (TDAH, TEA, AACC...)."""
    datos = {}
    with open(DICCIONARIO, encoding="utf-8") as f:
        for fila in csv.DictReader(f):
            primero = (fila.get("sinonimos") or "").split("|")[0].strip()
            sigla = primero if primero.isupper() and len(primero) <= 6 else ""
            datos[fila["tipo_necesidad"]] = (fila["nombre"], sigla)
    return datos


DICC = _leer_diccionario()


def nombre_corto(tipo, nombre):
    """La sigla si la hay (más fácil de leer en la etiqueta); si no, el nombre."""
    return DICC.get(tipo, ("", ""))[1] or nombre


@st.cache_data(ttl=600, show_spinner=False)
def necesidades():
    """{tipo_necesidad: nombre} para el selector.

    Primero se pide a la API (así solo salen las necesidades que tienen guías en el
    índice). Si la API no responde, se leen todas del diccionario del proyecto.
    """
    try:
        lista = {n["tipo_necesidad"]: n.get("nombre") or n["tipo_necesidad"]
                 for n in cliente_api.necesidades() if n.get("tipo_necesidad")}
        if lista:
            return dict(sorted(lista.items(), key=lambda par: par[1].lower()))
    except Exception:
        pass
    lista = {tipo: nombre for tipo, (nombre, _sigla) in DICC.items()}
    return dict(sorted(lista.items(), key=lambda par: par[1].lower()))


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
    texto = (fragmento.get("texto") or "").strip()      # el fragmento entero, sin recortar
    detalle = (f"<details><summary>Leer el fragmento</summary>"
               f"<p class='nota-texto'>{html.escape(texto)}</p></details>") if texto else ""
    return (f"<div class='nota n{numero}' id='{id_turno}-f{numero}'>"
            f"<span class='nota-numero'>{numero}</span>"
            f"<p class='nota-titulo'>{titulo}</p>{html_fecha(fragmento)}{detalle}</div>")


def html_fecha(fragmento):
    """Fecha de la guía (chatbot/fuentes.py) y aviso si tiene más de 6 años."""
    fecha = fragmento.get("fecha")
    nota = fragmento.get("puntuacion_reranker")
    relevancia = f" · relevancia {nota:.2f}" if isinstance(nota, (int, float)) else ""
    if not fecha:
        return f"<p class='nota-fecha' style='{ESTILO_FECHA}'>Fecha desconocida{relevancia}</p>"
    aviso = (" · <b>puede estar desactualizada</b>" if fecha.get("antigua") else "")
    return (f"<p class='nota-fecha' style='{ESTILO_FECHA}' title='{html.escape(fecha['tipo'])}'>"
            f"Fecha: {html.escape(fecha['texto'])}{aviso}{relevancia}</p>")


ESTILO_FECHA = "font-size:0.78rem;opacity:0.75;margin:0.1rem 0 0.2rem 0"
COLORES_EVIDENCIA = {"suficiente": "#2e7d32", "limitada": "#b26a00",
                     "insuficiente": "#b3261e", "bloqueada": "#b3261e"}
TITULOS_EVIDENCIA = {"suficiente": "Información suficiente en las guías",
                     "limitada": "Información limitada: revisa las guías",
                     "insuficiente": "Las guías no responden a esta pregunta",
                     "bloqueada": "Petición bloqueada por seguridad"}


def html_evidencia(resultado):
    """Encima de la respuesta: ¿basta la información de las guías? (chatbot/asistente.py)."""
    evidencia = resultado.get("evidencia")
    if not evidencia:
        return ""
    color = COLORES_EVIDENCIA.get(evidencia["nivel"], "#666")
    return (f"<p class='evidencia' style='font-size:0.82rem;margin:0 0 0.4rem 0'>"
            f"<span style='display:inline-block;width:0.6rem;height:0.6rem;border-radius:50%;"
            f"background:{color};margin-right:0.4rem'></span>"
            f"<b>{html.escape(TITULOS_EVIDENCIA.get(evidencia['nivel'], ''))}.</b> "
            f"<span style='opacity:0.8'>{html.escape(evidencia['explicacion'])}</span></p>")


def html_sugerencia(texto):
    """La parte que NO sale de las guías, separada y marcada (chatbot/contexto.py)."""
    return (f"<div class='sugerencia' style='border-left:3px solid #b26a00;padding:0.3rem 0.7rem;"
            f"margin:0.6rem 0;font-size:0.92rem'><b>Sugerencia del asistente</b> "
            f"<span style='opacity:0.75'>· no sale de las guías, es una recomendación general "
            f"del modelo</span><br>{html.escape(texto)}</div>")


def html_contexto(resultado):
    """Explicabilidad: el texto exacto que ha recibido el LLM (fragmentos con su fecha)."""
    contexto = resultado.get("contexto")
    if not contexto:
        return ""
    return (f"<details style='font-size:0.85rem;opacity:0.85;margin-top:0.3rem'>"
            f"<summary style='cursor:pointer'>Ver el contexto completo que ha leído el modelo "
            f"({len(contexto):,} caracteres)</summary>".replace(",", ".") +
            f"<pre style='white-space:pre-wrap;font-size:0.8rem;max-height:28rem;overflow:auto'>"
            f"{html.escape(contexto)}</pre></details>")


def html_margen(resultado, id_turno):
    fragmentos = resultado.get("fragmentos") or []
    if not fragmentos:
        return ""
    notas = "".join(html_nota(f, i, id_turno) for i, f in enumerate(fragmentos, start=1))
    if resultado.get("abstencion"):
        return (f"<details class='margen descartados'><summary class='margen-titulo'>"
                f"Lo más parecido que he encontrado ({len(fragmentos)})</summary>"
                f"<div class='notas'>{notas}</div></details>")
    titulo = "Guía consultada" if len(fragmentos) == 1 else f"Guías consultadas ({len(fragmentos)})"
    return (f"<div class='margen'><p class='margen-titulo'>{titulo}</p>"
            f"<div class='notas'>{notas}</div></div>")


def html_abstencion(resultado, nombre_filtro=None):
    nota, umbral = resultado.get("mejor_nota_reranker"), resultado.get("umbral")
    detalle = (f" La coincidencia más alta es {nota:.2f} y hace falta al menos {umbral:.2f}."
               if nota is not None and umbral is not None else "")
    if nombre_filtro:
        consejo = (f" Solo he buscado en las guías de «{html.escape(nombre_filtro)}»: prueba "
                   f"a elegir «{TODAS}» arriba o a nombrar la necesidad concreta.")
    else:
        consejo = (" Prueba a nombrar la necesidad concreta (por ejemplo, «TDAH» en lugar de "
                   "«no para quieto») o a elegirla en el selector de arriba.")
    return (f"<p class='sin-respuesta'>{html.escape(resultado['respuesta'])}</p>"
            f"<p class='sin-respuesta-detalle'>Las guías del proyecto no tratan esta pregunta "
            f"con suficiente seguridad, así que prefiero no inventar.{detalle}{consejo}</p>")


NOMBRES_HERRAMIENTA = {"buscar_semantica": "Búsqueda por significado",
                       "buscar_palabras_clave": "Búsqueda por palabras clave",
                       "contar_documentos": "Conteo de documentos",
                       "comparar_periodos": "Comparativa entre periodos",
                       "guardia": "Filtro de seguridad",
                       "agente": "Agente"}


def html_traza(resultado):
    """Explicabilidad: qué herramientas ha usado el agente, con qué y qué ha encontrado."""
    traza = resultado.get("traza") or []
    if not traza:
        return ""
    pasos = []
    for paso in traza:
        nombre = NOMBRES_HERRAMIENTA.get(paso["herramienta"], paso["herramienta"])
        args = paso.get("argumentos") or {}
        detalle = ", ".join(f"{k}: {v}" for k, v in args.items() if v)
        resultado_paso = paso.get("resumen") or paso.get("error") or ""
        extra = " (la pregunta tal cual)" if paso.get("inicial") else ""
        pasos.append(f"<li><b>{html.escape(nombre)}</b>{extra}"
                     f"{' · ' + html.escape(detalle) if detalle else ''}"
                     f"<br><span class='traza-resultado'>{html.escape(resultado_paso)}"
                     f" · {paso.get('ms', 0)} ms</span></li>")
    # estilos en línea: así no se toca estilo.css (y se ve igual en modo claro y oscuro)
    return (f"<details class='traza' style='font-size:0.85rem;opacity:0.8;margin-top:0.4rem'>"
            f"<summary style='cursor:pointer'>Cómo lo he buscado ({len(traza)} "
            f"paso{'s' if len(traza) != 1 else ''})</summary><ol>{''.join(pasos)}</ol></details>")


def html_pie(resultado):
    """Debajo de cada respuesta: aviso de IA y tiempo que ha tardado."""
    tiempo = resultado.get("tiempo_s")
    tardado = f" Ha tardado {tiempo:.1f} s.".replace(".", ",", 1) if tiempo is not None else ""
    return (f"<p class='pie-respuesta'>Respuesta generada con IA a partir de las guías "
            f"citadas: cada dato lleva el número de su guía; lo que no lleva número es redacción "
            f"del asistente. Puede contener errores: compruébala en la guía original.{tardado}</p>")


# ------------------------------------------------------------------ piezas de la página
def cabecera():
    aviso = (f"<span class='estado' title='{html.escape(AVISO_DETALLE)}'>{html.escape(AVISO)}</span>"
             if AVISO else "")
    if MODO_PRUEBA:
        aviso += ("<span class='modo-prueba' title='Respuestas de ejemplo, sin API ni Ollama'>"
                  "Modo de prueba</span>")
    marca, boton = st.container(key="cabecera").columns([3, 1], vertical_alignment="center")
    marca.html(f"<div class='cabecera'><span class='marca'>Asistente NEAE</span>{aviso}</div>")
    with boton.container(key="compartir"):
        if st.button("Compartir un caso de aula", icon=":material/edit_note:",
                     help="Cuenta un caso real de tu aula para que el asistente aprenda de él"):
            if config.USAR_AGENTE_CASOS:
                dialogo_agente(MODO_PRUEBA)
            else:
                formulario_caso()


# ------------------------------------------------------------------ conversaciones guardadas
def _ruta_conversacion(id_conv):
    return CONVERSACIONES / f"{id_conv}.json"


def guardar_conversacion():
    """Guarda la conversación actual en data/conversaciones/<id>.json (preguntas sin datos
    personales). Con «No guardar mis consultas» activado no se guarda nada."""
    if not st.session_state.mensajes or st.session_state.get("privado"):
        return
    if not st.session_state.conversacion:
        st.session_state.conversacion = f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
    ruta = _ruta_conversacion(st.session_state.conversacion)
    anterior = json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else {}
    datos = {
        "id": st.session_state.conversacion,
        "titulo": st.session_state.mensajes[0]["pregunta"][:120],
        "creada": anterior.get("creada", datetime.now().isoformat(timespec="seconds")),
        "actualizada": datetime.now().isoformat(timespec="seconds"),
        "mensajes": [{**m, "pregunta": anonimizar(m["pregunta"])}
                     for m in st.session_state.mensajes],
    }
    CONVERSACIONES.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    tmp.replace(ruta)                      # así nunca queda un JSON a medio escribir


def listar_conversaciones():
    """[(id, titulo, fecha)] de las conversaciones guardadas, de la más reciente a la más antigua."""
    lista = []
    caducidad = (datetime.now() - timedelta(days=CONSERVAR_DIAS)).isoformat()
    for ruta in CONVERSACIONES.glob("*.json") if CONVERSACIONES.exists() else []:
        try:
            datos = json.loads(ruta.read_text(encoding="utf-8"))
            if datos.get("actualizada", "9") < caducidad:    # conservación: 30 días
                ruta.unlink(missing_ok=True)
                continue
            lista.append((datos["id"], datos["titulo"], datos.get("actualizada", "")))
        except (ValueError, KeyError):
            continue                       # un archivo roto no debe tirar la página
    return sorted(lista, key=lambda c: c[2], reverse=True)[:MAX_CONVERSACIONES]


def abrir_conversacion(id_conv):
    datos = json.loads(_ruta_conversacion(id_conv).read_text(encoding="utf-8"))
    st.session_state.mensajes = datos["mensajes"]
    st.session_state.conversacion = id_conv


def nueva_conversacion():
    st.session_state.mensajes = []
    st.session_state.conversacion = None
    st.session_state.sesion_id = str(uuid.uuid4())


def fecha_corta(iso):
    try:
        momento = datetime.fromisoformat(iso)
    except ValueError:
        return ""
    if momento.date() == date.today():
        return f"hoy, {momento:%H:%M}"
    return f"{momento:%d/%m/%Y}"


# ------------------------------------------------------------------ privacidad
@st.dialog("Aviso de privacidad", width="large")
def dialogo_privacidad():
    st.markdown(AVISO_PRIVACIDAD)
    st.caption(f"Identificador anónimo de esta sesión: `{st.session_state.sesion_id}`")


# ------------------------------------------------------------------ casos del profesorado
# Con USAR_AGENTE_CASOS=true (por defecto) el botón abre el chat de dialogo_casos.py. Este
# formulario sigue aquí para USAR_AGENTE_CASOS=false.
@st.dialog("Compartir un caso de aula", width="large")
def formulario_caso():
    st.html("<p class='dialogo-intro'>Cuenta un caso real: qué pasaba, qué hiciste y qué "
            "resultado tuvo. Se revisa automáticamente y se guarda junto a los casos de uso del "
            "proyecto. <strong>No pongas nombres ni datos que permitan reconocer al alumno o "
            "alumna.</strong></p>")
    with st.form("caso", border=False, enter_to_submit=False):
        datos = campos_del_caso()
        anonimo = st.checkbox("Confirmo que el caso no incluye nombres ni datos que permitan "
                              "reconocer al alumno o alumna")
        enviado = st.form_submit_button("Enviar caso", type="primary")

    if not enviado:
        return
    if not (datos["tipo_necesidad"] and datos["etapa"]):
        st.error("Elige la necesidad y la etapa.")
        return
    if not anonimo:
        st.error("Marca la casilla de que el caso no incluye datos personales.")
        return
    # Mismas comprobaciones que hace el consumer, para avisar aquí mismo de lo que falte
    try:
        caso = montar_json(Caso.model_validate(datos))
    except ValidationError:
        st.error("Rellena todos los campos.")
        return
    motivo = motivo_rechazo(caso)
    if motivo == "no está en castellano":
        st.error("El caso tiene que estar escrito en castellano.")
        return
    if motivo:
        st.error(f"No se puede guardar: {motivo}.")
        return

    if MODO_PRUEBA:
        st.success("Caso correcto. En el modo de prueba no se guarda.")
        return
    error = enviar_a_kafka(caso)
    if error is None:
        st.success("Gracias. El caso se ha enviado y se guardará con los casos de uso del proyecto.")
    else:                                  # sin Kafka, se guarda directamente con las mismas reglas
        todos = casos.leer_casos()
        motivo = casos.guardar_caso(caso, todos)
        if motivo:
            st.error(f"No se puede guardar: {motivo}.")
            return
        casos.escribir_casos(todos)
        print(f"AVISO: Kafka no ha recibido el caso ({error}); se guarda directamente.")
        st.success(f"Gracias. El caso se ha guardado con el código {todos[-1]['chunk_id']}.")


@st.cache_data(ttl=60, show_spinner=False)
def estado_api():
    """Lo que devuelve GET /salud (índice, chunks, umbral) o None si no responde."""
    try:
        return cliente_api.salud(timeout=3)
    except Exception:
        return None


def conversacion_markdown():
    """La conversación entera en Markdown, con las guías de cada respuesta."""
    lineas = ["# Conversación con el Asistente NEAE",
              f"Fecha: {datetime.now():%d/%m/%Y %H:%M}", "",
              "> Respuestas generadas con IA a partir de las guías del proyecto. "
              "Pueden contener errores: compruébalas en la guía original.", ""]
    for numero, mensaje in enumerate(st.session_state.mensajes, start=1):
        lineas += [f"## {numero}. {mensaje['pregunta']}", ""]
        if mensaje.get("filtro"):
            lineas += [f"*Solo guías de: {mensaje['filtro']}*", ""]
        if "error" in mensaje:
            lineas += [f"No se pudo responder: {mensaje['error']}.", ""]
            continue
        resultado = mensaje["resultado"]
        lineas += [resultado["respuesta"], ""]
        fragmentos = resultado.get("fragmentos") or []
        if fragmentos and not resultado.get("abstencion"):
            lineas.append("**Guías consultadas**")
            for i, f in enumerate(fragmentos, start=1):
                titulo = f.get("titulo_documento") or "Guía sin título"
                doc = f.get("documento") or ""
                enlace = f" ({doc})" if doc.startswith(("http://", "https://")) else ""
                lineas.append(f"{i}. {titulo}{enlace}")
            lineas.append("")
    return "\n".join(lineas)


def barra_lateral():
    """Conversaciones guardadas, filtro por necesidad, estado y modo oscuro. Devuelve el filtro."""
    with st.sidebar:
        with st.container(key="nueva"):
            st.button("Nueva conversación", icon=":material/add:", width="stretch",
                      on_click=nueva_conversacion)

        st.html("<p class='lateral-titulo'>Buscar en</p>")
        filtro = selector_necesidad()

        st.html("<p class='lateral-titulo'>Conversaciones</p>")
        guardadas = listar_conversaciones()
        if guardadas:
            with st.container(key="conversaciones"):
                for id_conv, titulo, fecha in guardadas:
                    actual = id_conv == st.session_state.conversacion
                    corto = titulo if len(titulo) <= 70 else titulo[:68].rsplit(" ", 1)[0] + "…"
                    st.button(f"{corto}  \n:small[{fecha_corta(fecha)}]", key=f"conv_{id_conv}",
                              width="stretch", type="primary" if actual else "secondary",
                              on_click=abrir_conversacion, args=(id_conv,))
        else:
            st.html("<p class='historial-vacio'>Tus conversaciones se guardan aquí para "
                    "volver a ellas.</p>")
        if st.session_state.mensajes:
            uno, dos = st.columns(2, gap="small")
            uno.download_button("Descargar", conversacion_markdown(), icon=":material/download:",
                                file_name=f"asistente_neae_{datetime.now():%Y%m%d_%H%M}.md",
                                mime="text/markdown", width="stretch",
                                help="Descarga esta conversación con las guías de cada respuesta")
            with dos.container(key="borrar"):
                if st.button("Borrar", icon=":material/delete:", width="stretch",
                             help="Borra esta conversación de la lista"):
                    if st.session_state.conversacion:
                        _ruta_conversacion(st.session_state.conversacion).unlink(missing_ok=True)
                    nueva_conversacion()
                    st.rerun()

        st.html("<p class='lateral-titulo'>Privacidad</p>")
        st.toggle("No guardar mis consultas", key="privado",
                  help="Tus preguntas no se registran en Elasticsearch ni se guardan en la lista "
                       "de conversaciones. Se pierden al cerrar la página.")
        if st.button("Aviso de privacidad", icon=":material/shield:", width="stretch"):
            dialogo_privacidad()

        st.html("<p class='lateral-titulo'>Estado</p>")
        salud = estado_api() if not (AVISO or MODO_PRUEBA) else None
        if MODO_PRUEBA:
            filas = [("Búsqueda", "modo de prueba", "aviso")]
        elif salud:
            filas = [("Búsqueda", "conectada", "ok"),
                     ("Guías indexadas", f"{salud.get('chunks', '?')} fragmentos", "")]
        else:
            filas = [("Búsqueda", "sin conexión", "mal")]
        st.html("<dl class='estado-lateral'>" + "".join(
            f"<dt>{html.escape(k)}</dt><dd class='{c}'>{html.escape(str(v))}</dd>"
            for k, v, c in filas) + "</dl>")
        # el modo se guarda en la dirección (?tema=oscuro) para que siga al recargar la página
        if "oscuro" not in st.session_state:
            st.session_state.oscuro = st.query_params.get("tema") == "oscuro"

        def cambiar_tema():
            if st.session_state.oscuro:
                st.query_params["tema"] = "oscuro"
            else:
                st.query_params.pop("tema", None)

        st.toggle("Modo oscuro", key="oscuro", on_change=cambiar_tema)
        if st.session_state.get("oscuro"):
            with st.container(key="tema_oscuro"):   # estilo.css cambia los colores si existe esta marca
                st.html("<span></span>")
    return filtro


def selector_necesidad():
    """Desplegable para buscar solo en las guías de una necesidad. Devuelve (tipo, nombre)."""
    opciones = necesidades()

    def etiqueta(tipo):
        if tipo is None:
            return TODAS
        sigla = DICC.get(tipo, ("", ""))[1]
        return f"{opciones[tipo]} ({sigla})" if sigla and sigla not in opciones[tipo] else opciones[tipo]

    with st.container(key="filtro"):
        elegida = st.selectbox(
            "Buscar en las guías sobre", [None, *opciones], key="necesidad",
            format_func=etiqueta, label_visibility="collapsed")
    return elegida, (nombre_corto(elegida, opciones[elegida]) if elegida else None)


def portada():
    st.html(
        "<section class='portada'>"
        "<h1>¿Qué necesitas saber sobre tu <mark>alumnado</mark>?</h1>"
        "<p class='entradilla'>Pregunta sobre dislexia, TEA, TDAH, altas capacidades o "
        "adaptaciones en el aula. Cada dato de la respuesta lleva marcada la guía de la que "
        "sale, para que puedas comprobarlo.</p>"
        "<p class='ejemplos-titulo'>Algunas preguntas para empezar</p></section>")
    # el tema de cada tarjeta se pinta encima de la pregunta con CSS (::before)
    st.html("<style>" + "".join(
        f".st-key-ej{i} button::before {{ content: '{tema}'; }}"
        for i, (tema, _) in enumerate(EJEMPLOS)) + "</style>")
    with st.container(key="ejemplos"):
        columnas = st.columns(2, gap="small")
        for i, (_tema, ejemplo) in enumerate(EJEMPLOS):
            if columnas[i % 2].button(ejemplo, key=f"ej{i}", width="stretch"):
                st.session_state.pregunta_pendiente = ejemplo


def turno(numero, pregunta, cuerpo, nombre_filtro=None, entendida=None):
    """Dibuja una pregunta y, debajo, la respuesta y su margen. `cuerpo` rellena las columnas."""
    with st.container(key=f"turno_{numero}"):
        etiqueta = (f"<span class='turno-filtro'>Solo guías de: {html.escape(nombre_filtro)}</span>"
                    if nombre_filtro else "")
        if entendida:                       # la memoria ha completado la pregunta
            etiqueta += (f"<p class='turno-entendida'>Entendida como: "
                         f"{html.escape(entendida)}</p>")
        st.html(f"<p class='turno-pregunta' id='t{numero}'>{html.escape(pregunta)}</p>{etiqueta}")
        # una sola columna centrada, del ancho de la caja de pregunta: la respuesta y,
        # debajo, las guías consultadas
        columna = st.container()
        cuerpo(columna, columna)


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
            evidencia = html_evidencia(resultado)
            if evidencia:
                st.html(evidencia)
            if resultado.get("abstencion"):
                st.html(html_abstencion(resultado, mensaje.get("filtro")))
            else:
                partes = resultado.get("partes") or {"guias": resultado["respuesta"]}
                st.markdown(con_citas(partes["guias"], id_turno, total),
                            unsafe_allow_html=True)
                if partes.get("sugerencia"):
                    st.html(html_sugerencia(partes["sugerencia"]))
                st.html(html_pie(resultado))
            for extra in (html_traza(resultado), html_contexto(resultado)):
                if extra:
                    st.html(extra)
        margen = html_margen(resultado, id_turno)
        if margen:
            derecha.html(margen)

    entendida = (mensaje.get("resultado") or {}).get("pregunta_entendida")
    turno(numero, mensaje["pregunta"], cuerpo, mensaje.get("filtro"), entendida)


# ------------------------------------------------------------------ la página
cabecera()
tipo_necesidad, nombre_necesidad = barra_lateral()

if not st.session_state.mensajes:
    portada()

for numero, mensaje in enumerate(st.session_state.mensajes, start=1):
    pintar_mensaje(numero, mensaje)

# Aviso de privacidad y de IA justo encima de la caja de pregunta (riesgo R1, AI Act art. 50)
st.html("<p style='font-size:0.78rem;opacity:0.7;text-align:center;margin:0'>"
        "Hablas con un asistente de IA que responde solo con las guías del proyecto. "
        "<b>No escribas nombres, apellidos ni otros datos personales del alumnado</b>: "
        + ("con «No guardar mis consultas» activado, tus preguntas no se guardan. "
           if st.session_state.get("privado") else
           "las consultas se guardan 90 días sin datos personales para mejorar el servicio. ")
        + "Más información en «Aviso de privacidad», en la barra lateral.</p>")
pregunta = st.chat_input("Escribe tu pregunta (sin datos personales)", max_chars=1000)
if not pregunta:
    pregunta = st.session_state.pop("pregunta_pendiente", None)

def demasiadas_preguntas():
    """Límite por docente: como mucho MAX_PREGUNTAS_MINUTO preguntas en 60 s."""
    ahora = time.time()
    recientes = [t for t in st.session_state.get("marcas", []) if ahora - t < 60]
    st.session_state.marcas = recientes
    if len(recientes) >= MAX_PREGUNTAS_MINUTO:
        return int(60 - (ahora - recientes[0])) + 1
    recientes.append(ahora)
    return 0


if pregunta and pregunta.strip() and (espera := demasiadas_preguntas()):
    st.toast(f"Has hecho muchas preguntas seguidas. Espera {espera} s y vuelve a intentarlo.")
    pregunta = None

if pregunta and pregunta.strip():
    pregunta = pregunta.strip()
    numero = len(st.session_state.mensajes) + 1

    def esperando(izquierda, _derecha):
        izquierda.html("<p class='esperando'><span>Buscando en las guías y redactando "
                       "la respuesta…</span></p>")

    if not st.session_state.mensajes:      # que la portada no se quede debajo
        st.html("<style>.portada, .st-key-ejemplos { display: none; }</style>")
    turno(numero, pregunta, esperando, nombre_necesidad)
    mensaje = {"pregunta": pregunta}
    try:
        # memoria: las preguntas y respuestas anteriores, para entender «¿y en secundaria?»
        historial = [(m["pregunta"], m["resultado"]["respuesta"])
                     for m in st.session_state.mensajes
                     if "resultado" in m and not m["resultado"].get("abstencion")]
        mensaje["resultado"] = responder(pregunta, tipo_necesidad=tipo_necesidad,
                                         historial=historial,
                                         sesion_id=st.session_state.sesion_id,
                                         guardar=not st.session_state.get("privado"))
        # el buscador local de respaldo no filtra: solo se marca si el filtro se aplicó
        if mensaje["resultado"].get("tipo_necesidad"):
            mensaje["filtro"] = nombre_necesidad
    except Exception as error:
        mensaje["error"] = str(error).rstrip(".")
    st.session_state.mensajes.append(mensaje)
    guardar_conversacion()
    st.rerun()
