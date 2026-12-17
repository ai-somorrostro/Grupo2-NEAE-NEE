"""
dialogo_casos.py · La ventana «Compartir un caso de aula»
=========================================================
- campos_del_caso(): los campos del caso, para el formulario y para «Corregir».
- dialogo_agente(): el chat que recoge el caso. Aquí solo se pinta; las decisiones están en
  chatbot/agente_casos.py. El estado va en st.session_state.caso, uno por usuario.
"""
import html

import streamlit as st

from chatbot import agente_casos as agente
from chatbot import config
from chatbot.caso import ETAPAS, NECESIDADES, CAMPOS, campos_que_faltan, leer


def _lineas(texto):
    """Una medida, síntoma o dificultad por línea (se quitan guiones y viñetas del principio)."""
    return [linea.strip().lstrip("-•*·").strip() for linea in (texto or "").splitlines()
            if linea.strip().lstrip("-•*·").strip()]


def campos_del_caso(datos=None, faltan=()):
    """Pinta los campos del caso (con `datos` ya puestos, si los hay) y devuelve lo escrito.
    Los que están en `faltan` se marcan."""
    def rotulo(texto, campo):
        return f"{texto} :orange[**· falta**]" if campo in faltan else texto

    def valor(campo):
        v = leer(datos or {}, campo)
        return "\n".join(v) if isinstance(v, list) else v or ""

    def indice(opciones, campo):
        v = leer(datos or {}, campo)
        return opciones.index(v) if v in opciones else None

    necesidades, etapas = list(NECESIDADES), list(ETAPAS)
    uno, dos, tres = st.columns([1.4, 1, 1])
    tipo = uno.selectbox(rotulo("Necesidad", "tipo_necesidad"), necesidades,
                         format_func=NECESIDADES.get, index=indice(necesidades, "tipo_necesidad"),
                         placeholder="Elige una necesidad")
    etapa = dos.selectbox(rotulo("Etapa", "etapa"), etapas, format_func=ETAPAS.get,
                          index=indice(etapas, "etapa"), placeholder="Elige la etapa")
    curso = tres.text_input(rotulo("Curso", "curso"), valor("curso"),
                            placeholder="Por ejemplo, 3º de Primaria")
    titulo = st.text_input(rotulo("Título del caso", "titulo"), valor("titulo"),
                           placeholder="Por ejemplo, Anticipar los cambios de rutina en el aula de 2º")

    st.html("<p class='dialogo-seccion'>El problema</p>")
    problema = st.text_area(rotulo("Qué pasaba en el aula", "problema.descripcion"),
                            valor("problema.descripcion"), height=90)
    uno, dos = st.columns(2)
    sintomas = uno.text_area(rotulo("Qué observabas (uno por línea)", "problema.sintomas"),
                             valor("problema.sintomas"), height=110,
                             placeholder="Se bloqueaba al cambiar de actividad\n"
                                         "Se tapaba los oídos con el ruido")
    dificultades = dos.text_area(rotulo("Dificultades (una por línea)", "problema.dificultades"),
                                 valor("problema.dificultades"), height=110,
                                 placeholder="Seguir las instrucciones orales\nTrabajar en grupo")

    st.html("<p class='dialogo-seccion'>La solución</p>")
    solucion = st.text_area(rotulo("Qué hiciste", "solucion.descripcion"),
                            valor("solucion.descripcion"), height=90)
    medidas = st.text_area(rotulo("Medidas concretas (una por línea)", "solucion.medidas"),
                           valor("solucion.medidas"), height=110,
                           placeholder="Agenda visual con pictogramas\n"
                                       "Avisar cinco minutos antes de cada cambio")
    resultado = st.text_area(rotulo("Qué resultado tuvo", "resultado"), valor("resultado"), height=80)
    return {
        "tipo_necesidad": tipo, "etapa": etapa, "curso": curso.strip(), "titulo": titulo.strip(),
        "problema": {"descripcion": problema.strip(), "sintomas": _lineas(sintomas),
                     "dificultades": _lineas(dificultades)},
        "solucion": {"descripcion": solucion.strip(), "medidas": _lineas(medidas)},
        "resultado": resultado.strip(),
    }


# ------------------------------------------------------------------ el chat
def _html_mensaje(rol, texto):
    return f"<p class='caso-mensaje caso-{rol}'>{html.escape(texto)}</p>"


def _html_resumen(conv):
    filas = []
    for campo in CAMPOS:
        valor = leer(conv.datos, campo)
        if campo == "tipo_necesidad":
            valor = NECESIDADES[valor]
        elif campo == "etapa":
            valor = ETAPAS[valor]
        texto = ("<ul>" + "".join(f"<li>{html.escape(v)}</li>" for v in valor) + "</ul>"
                 if isinstance(valor, list) else html.escape(valor))
        filas.append(f"<dt>{agente.ETIQUETAS[campo]}</dt><dd>{texto}</dd>")
    return f"<dl class='caso-resumen'>{''.join(filas)}</dl>"


def _seguir():
    st.rerun(scope="fragment")      # repinta la ventana sin cerrarla


def _cancelar():
    st.session_state.pop("caso", None)
    st.rerun()                      # repinta la página entera: la ventana se cierra


def _botonera():
    """Fila de botones: «Cancelar» a la izquierda, como texto, y lo que hace avanzar a la derecha."""
    fila = st.container(horizontal=True, horizontal_alignment="distribute",
                        vertical_alignment="center", key="caso_botones")
    izquierda = fila.container(width="content")
    derecha = fila.container(horizontal=True, horizontal_alignment="right", width="content")
    return izquierda, derecha


def _charla(conv):
    mensajes = st.container(key="caso_charla")
    for rol, texto in conv.mensajes:
        mensajes.html(_html_mensaje(rol, texto))
    texto = st.chat_input("Escribe aquí (sin nombres ni datos personales)", key="caso_entrada",
                          max_chars=3000)
    izquierda, derecha = _botonera()
    if izquierda.button("Cancelar", key="caso_cancelar", type="tertiary"):
        _cancelar()
    if derecha.button("Rellenar a mano", key="caso_a_mano", icon=":material/edit_note:"):
        agente.rellenar_a_mano(conv)
        _seguir()
    if texto:
        with mensajes, st.spinner("Leyendo el caso…"):
            agente.procesar_mensaje(conv, texto)
        _seguir()


def _corregir(conv):
    if conv.aviso:
        st.warning(conv.aviso)
    with st.form("caso_corregir", border=False, enter_to_submit=False):
        datos = campos_del_caso(conv.datos, campos_que_faltan(conv.datos))
        izquierda, derecha = _botonera()
        cancelar = izquierda.form_submit_button("Cancelar", type="tertiary")
        guardar = derecha.form_submit_button("Ver el resumen", type="primary")
    if cancelar:
        _cancelar()
    if guardar:
        agente.corregir(conv, datos)
        _seguir()


def _resumen(conv):
    st.html("<p class='dialogo-intro'>Esto es lo que se va a enviar. Los nombres y otros datos "
            "personales se han cambiado por marcas como [PERSONA], pero <strong>comprueba que no "
            "quede nada que permita reconocer al alumno o alumna</strong>.</p>")
    st.html(_html_resumen(conv))
    conv.anonimo = st.checkbox("Confirmo que el caso es anónimo: no incluye nombres ni datos que "
                               "permitan reconocer al alumno o alumna", value=conv.anonimo,
                               key=f"caso_anonimo_{len(conv.traza)}")   # otra si se corrige
    izquierda, derecha = _botonera()
    if izquierda.button("Cancelar", key="caso_cancelar", type="tertiary"):
        _cancelar()
    if derecha.button("Corregir", key="caso_corregir_boton", icon=":material/edit:"):
        agente.rellenar_a_mano(conv, "")
        _seguir()
    if derecha.button("Enviar", key="caso_enviar", type="primary", icon=":material/send:",
                      disabled=not conv.anonimo):
        with st.spinner("Enviando el caso…"):
            agente.enviar(conv)
        _seguir()


def _error(conv):
    st.error("No se ha podido enviar el caso: el servicio que los recibe no responde. No se ha "
             "perdido nada de lo que has escrito; vuelve a intentarlo dentro de un momento. "
             f"Si sigue fallando, avisa con este código: {conv.caso_id[:8]}.")
    izquierda, derecha = _botonera()
    if izquierda.button("Cancelar", key="caso_cancelar", type="tertiary"):
        _cancelar()
    if derecha.button("Reintentar", key="caso_reintentar", type="primary", icon=":material/refresh:"):
        with st.spinner("Enviando el caso…"):
            agente.enviar(conv)
        _seguir()


def _enviado(modo_prueba):
    st.success("Caso correcto. En el modo de prueba no se envía ni se guarda." if modo_prueba else
               "Gracias. El caso se ha enviado y se guardará con los casos de uso del proyecto.")
    _izquierda, derecha = _botonera()
    if derecha.button("Cerrar", key="caso_cerrar"):
        _cancelar()


@st.dialog("Compartir un caso de aula", width="large")
def dialogo_agente(modo_prueba=False):
    if "caso" not in st.session_state:
        st.session_state.caso = agente.Conversacion()
    conv = st.session_state.caso
    if conv.fase in ("charla", "corregir"):
        st.html("<p class='dialogo-intro'>Hablas con un asistente de IA que prepara el caso contigo. "
                f"Te hará como mucho {config.MAX_PREGUNTAS_CASO} preguntas y no se envía nada hasta "
                "que lo confirmes. <strong>No escribas nombres ni datos que permitan reconocer al "
                "alumno o alumna.</strong></p>")
    if conv.prioritario:
        st.warning("Parece una situación de riesgo. Esto no es un canal de urgencias y nadie recibe "
                   "un aviso: habla ya con la dirección u orientación y sigue el protocolo de tu "
                   "centro. Si hay peligro inmediato, llama al 112.")
    if conv.fase == "charla":
        _charla(conv)
    elif conv.fase == "corregir":
        _corregir(conv)
    elif conv.fase == "resumen":
        _resumen(conv)
    elif conv.fase == "error":
        _error(conv)
    else:
        _enviado(modo_prueba)
