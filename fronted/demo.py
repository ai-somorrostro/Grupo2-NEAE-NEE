"""
demo.py · Modo de prueba de la página, con respuestas de ejemplo
================================================================
Sirve para ver cómo queda la página sin tener la API de búsqueda ni Ollama.
Usa el código real del chatbot (chatbot/asistente.py, las citas, la abstención...);
solo se sustituyen las dos llamadas a la red:
    - la API de búsqueda (chatbot.cliente_api)  -> fragmentos de ejemplo
    - Ollama (ollama.chat)                      -> respuestas de ejemplo
    - el envío de los casos de aula             -> no se envía ni se guarda nada

Arrancar (con el .venv activado):
    cd fronted
    streamlit run demo.py

Las guías y respuestas de aquí son DE EJEMPLO: no salen de los documentos del proyecto.
Temas con respuesta: dislexia, TCA, TEA, adaptar un examen y TDAH.
Cualquier otra pregunta muestra el caso "no encuentro esa información".
"""
import json
import os
import re
import runpy
import sys
import time
from pathlib import Path

CARPETA = Path(__file__).resolve().parent
sys.path.insert(0, str(CARPETA.parent))
os.environ["NEAE_MODO_PRUEBA"] = "1"           # la página muestra la etiqueta "Modo de prueba"

import ollama  # noqa: E402
from chatbot import caso as caso_esquema  # noqa: E402
from chatbot import agente_casos, cliente_api, config, envio_casos  # noqa: E402

ESPERA = 1.2      # segundos de espera simulada, para ver el estado "Buscando…"


def _frag(titulo, texto):
    return {"chunk_id": titulo, "doc_id": titulo, "titulo_documento": f"{titulo} (ejemplo)",
            "documento": "", "texto": texto, "puntuacion_reranker": 0.99}


# Cada tema: palabras que lo activan, fragmentos que "devuelve la API" y respuesta del "LLM".
TEMAS = [
    {
        "tipo": "dislexia",
        "claves": ["dislexia"],
        "fragmentos": [
            _frag("Guía sobre dificultades específicas de aprendizaje",
                  "La dislexia es una dificultad específica del aprendizaje de la lectura, de "
                  "origen neurobiológico, que no se explica por falta de capacidad ni de "
                  "escolarización. Afecta sobre todo a la precisión y fluidez lectora y a la "
                  "ortografía."),
            _frag("Protocolo de detección temprana en Educación Primaria",
                  "Indicadores en primaria: lectura lenta y con esfuerzo, omisiones, sustituciones "
                  "o inversiones de letras, dificultad para relacionar sonidos y letras, y "
                  "rechazo a leer en voz alta. Ante varios indicadores mantenidos, el tutor lo "
                  "comunica al servicio de orientación."),
        ],
        "respuesta": (
            "La **dislexia** es una dificultad específica del aprendizaje de la lectura, de origen "
            "neurobiológico, que no se debe a falta de capacidad ni de escolarización [1].\n\n"
            "En primaria, estos indicadores pueden hacer sospechar [2]:\n"
            "- Lectura lenta y con mucho esfuerzo.\n"
            "- Omisiones, sustituciones o inversiones de letras.\n"
            "- Dificultad para relacionar sonidos y letras.\n"
            "- Rechazo a leer en voz alta.\n\n"
            "Si observas varios de ellos de forma mantenida, comunícalo al servicio de "
            "orientación para que valore el caso [2].\n\n"
            "Sugerencia del asistente (no sale de las guías): anota durante unas semanas "
            "cuándo aparecen las dificultades; te servirá en la reunión con orientación."),
    },
    {
        "tipo": "salud_mental",
        "claves": ["tca", "alimentari", "anorexia", "bulimia"],
        "fragmentos": [
            _frag("Guía de prevención de trastornos de la conducta alimentaria",
                  "Signos de alerta: cambios bruscos de peso, saltarse comidas o esconder comida, "
                  "preocupación excesiva por la figura, ejercicio físico compulsivo y aislamiento "
                  "en los momentos de comer."),
            _frag("Protocolo de actuación ante sospecha de TCA en el centro",
                  "Ante la sospecha, el profesorado no debe abordar el tema del peso delante del "
                  "grupo. Debe informar a orientación, que contactará con la familia y, si "
                  "procede, con los servicios sanitarios."),
        ],
        "respuesta": (
            "Los principales **signos de alerta** de un posible trastorno de la conducta "
            "alimentaria son [1]:\n"
            "- Cambios bruscos de peso.\n"
            "- Saltarse comidas o esconder comida.\n"
            "- Preocupación excesiva por la figura.\n"
            "- Ejercicio físico compulsivo.\n"
            "- Aislamiento en los momentos de comer.\n\n"
            "Si sospechas un caso, no hables del peso delante del grupo: informa al servicio de "
            "orientación, que se pondrá en contacto con la familia [2]."),
    },
    {
        "tipo": "tea",
        "claves": ["tea", "autis"],
        "fragmentos": [
            _frag("Guía de respuesta educativa al alumnado con TEA",
                  "Pautas de aula: anticipar los cambios de rutina, usar apoyos visuales "
                  "(agendas, pictogramas), dar instrucciones cortas y concretas y ofrecer un "
                  "espacio tranquilo para regularse."),
            _frag("Orientaciones para la inclusión del alumnado con TEA en el aula ordinaria",
                  "Conviene trabajar con el grupo la comprensión de las diferencias y asignar "
                  "compañeros de referencia en recreos y trabajos en equipo."),
        ],
        "respuesta": (
            "Para el alumnado con **TEA** se recomiendan estas pautas en el aula:\n"
            "- Anticipar los cambios de rutina y usar apoyos visuales, como agendas o "
            "pictogramas [1].\n"
            "- Dar instrucciones cortas y concretas [1].\n"
            "- Ofrecer un espacio tranquilo donde pueda regularse [1].\n"
            "- Asignar compañeros de referencia en el recreo y en los trabajos en equipo [2].\n\n"
            "También ayuda trabajar con todo el grupo la comprensión de las diferencias [2]."),
    },
    {
        "tipo": "discapacidad_intelectual",
        "claves": ["examen", "evaluaci", "discapacidad intelectual"],
        "fragmentos": [
            _frag("Guía de adaptaciones en la evaluación",
                  "Adaptaciones de formato: enunciados cortos con una sola instrucción, letra "
                  "más grande, apoyos visuales, preguntas de respuesta cerrada y más tiempo. "
                  "Se puede fraccionar el examen en varias sesiones."),
            _frag("Orientaciones para el alumnado con discapacidad intelectual",
                  "La evaluación debe tomar como referencia los objetivos de su adaptación "
                  "curricular individual, no los del grupo."),
        ],
        "respuesta": (
            "Para adaptar un examen a un alumno con **discapacidad intelectual** puedes:\n"
            "1. Usar enunciados cortos, con una sola instrucción cada uno [1].\n"
            "2. Aumentar el tamaño de letra y añadir apoyos visuales [1].\n"
            "3. Preferir preguntas de respuesta cerrada y dar más tiempo [1].\n"
            "4. Dividir el examen en varias sesiones si se cansa [1].\n\n"
            "Además, evalúa según los objetivos de su adaptación curricular individual, no "
            "según los del grupo [2]."),
    },
    {
        "tipo": "tdah",
        "claves": ["tdah", "hiperactiv", "atencion", "atención", "quieto"],
        "fragmentos": [
            _frag("Guía de intervención con alumnado con TDAH",
                  "Ubicar al alumno cerca del profesor y lejos de distracciones, fragmentar "
                  "las tareas largas, permitir pausas de movimiento y reforzar de inmediato las "
                  "conductas adecuadas."),
        ],
        "respuesta": (
            "Con el alumnado con **TDAH** funcionan estas medidas [1]:\n"
            "- Sentarlo cerca de ti y lejos de ventanas o puertas.\n"
            "- Dividir las tareas largas en partes cortas.\n"
            "- Permitir pequeñas pausas de movimiento (repartir material, borrar la pizarra).\n"
            "- Reforzar enseguida las conductas adecuadas."),
    },
]

NADA = [_frag("Guía general de atención a la diversidad",
              "Principios generales de la atención a la diversidad en los centros educativos.")]


def _tema(texto):
    texto = texto.lower()
    for tema in TEMAS:
        # \b: "tea" no debe saltar con "plantear" ni "teatro"
        if any(re.search(r"\b" + re.escape(clave) + r"(?!\w)" if len(clave) <= 4
                         else r"\b" + re.escape(clave), texto) for clave in tema["claves"]):
            return tema
    return None


def buscar(pregunta, k=5, tipo_necesidad=None, *_otros, **_filtros):
    """Sustituye a la API de búsqueda (los filtros del agente se ignoran)."""
    time.sleep(ESPERA / 2)
    tema = _tema(pregunta)
    if tema is not None and tipo_necesidad and tema["tipo"] != tipo_necesidad:
        tema = None             # con el filtro de otra necesidad, la API no lo encontraría
    if tema is None:
        return {"hay_respuesta": False, "puntuacion_max": 0.42, "umbral": config.UMBRAL_RESPONDER,
                "fragmentos": NADA, "ms": {}}
    return {"hay_respuesta": True, "puntuacion_max": 0.99, "umbral": config.UMBRAL_RESPONDER,
            "fragmentos": tema["fragmentos"], "ms": {}}


def extraer_caso(mensaje):
    """Sustituye al LLM del agente de casos: reconoce la necesidad y la etapa si se nombran, y
    toma lo que se contesta a cada pregunta tal cual."""
    contexto, texto = mensaje.rsplit("MENSAJE DEL DOCENTE:\n", 1)
    caso = {campo: caso_esquema.normalizar(campo, texto) for campo in ("tipo_necesidad", "etapa")}
    for campo, trozo in agente_casos.TROZOS.items():
        if campo not in caso and (trozo in contexto or agente_casos.PREGUNTAS[campo] in contexto):
            partes = [p.strip() for p in re.split(r"[\n,;]| y ", texto) if p.strip()]
            caso_esquema.poner(caso, campo, partes if campo in caso_esquema.LISTAS else texto)
    return {"message": {"content": json.dumps({"caso": caso, "nombres_propios": []})}}


def chat(model, messages, **opciones):
    """Sustituye a Ollama: devuelve la respuesta de ejemplo del tema de la pregunta."""
    time.sleep(ESPERA / 2)
    mensaje = messages[-1]["content"]
    if "MENSAJE DEL DOCENTE:" in mensaje:     # agente de casos: extraer los datos
        return extraer_caso(mensaje)
    if "DATOS QUE FALTAN:" in mensaje:          # agente de casos: se usa la pregunta fija
        return {"message": {"content": ""}}
    if "PREGUNTA NUEVA:" in mensaje:          # memoria: completar la pregunta de seguimiento
        antes, nueva = mensaje.split("PREGUNTA NUEVA:", 1)
        nueva = nueva.split('"')[1] if nueva.count('"') >= 2 else nueva.strip()
        tema = _tema(antes)
        if _tema(nueva) or tema is None:
            return {"message": {"content": nueva}}
        return {"message": {"content": f"{nueva.rstrip('?¿ ')} en el caso de {tema['claves'][0].upper()}?"}}
    pregunta = mensaje.rsplit("PREGUNTA:", 1)[-1]
    tema = _tema(pregunta)
    texto = tema["respuesta"] if tema else "No encuentro esa información en los documentos disponibles."
    return {"message": {"content": texto}}


cliente_api.buscar = buscar
def necesidades(timeout=5):
    """Sin API: la página lee la lista de config/diccionario_necesidades.csv."""
    raise cliente_api.ErrorAPI("modo de prueba")


cliente_api.necesidades = necesidades
cliente_api.salud = lambda timeout=5: {"indice": "ejemplo", "chunks": 0, "umbral": config.UMBRAL_RESPONDER}
ollama.chat = chat
envio_casos.enviar_a_kafka = lambda caso: None
envio_casos.registrar_traspaso = lambda traspaso: None
config.API_CLAVE = config.API_CLAVE or "modo-prueba"     # no se envía a ningún sitio
config.AGENTE = False          # el agente necesita herramientas de Ollama: aquí, búsqueda fija
config.REGISTRO_ELASTIC = False

runpy.run_path(str(CARPETA / "app.py"), run_name="__main__")
