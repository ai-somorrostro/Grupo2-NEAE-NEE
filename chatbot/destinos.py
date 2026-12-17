"""
destinos.py · A qué destino va cada caso
========================================
Son etiquetas para filtrar los casos en Kibana: todos van al mismo topic de Kafka y nadie
recibe un aviso. Lo decide esta tabla, nunca el LLM.
"""
import re

from chatbot.caso import _clave

PRIORITARIO = "revision_prioritaria"
DESTINOS = {
    "bienestar_y_conducta": ["salud_mental", "regulacion_emocional", "conducta", "enfermedad"],
    "sensorial_y_motora": ["discapacidad_auditiva", "discapacidad_visual", "discapacidad_motora",
                           "sordoceguera"],
    "aprendizaje_y_lenguaje": ["dislexia", "discalculia", "disortografia", "dea", "dga", "cil",
                               "tel", "dispraxia"],
    "neurodesarrollo": ["tdah", "tea", "tourette", "discapacidad_intelectual"],
    "general": ["altas_capacidades", "pas", "general"],
}
_POR_NECESIDAD = {n: destino for destino, lista in DESTINOS.items() for n in lista}

# Palabras que hacen prioritario un caso, sea cual sea la necesidad (sin tildes; también euskera).
# Ante la duda, prioritario: es mejor que salte de más ("no hay autolesiones") que de menos.
_URGENTE = re.compile("|".join([
    r"\bauto ?lesi", r"\bauto ?agre", r"\bsuici", r"\bsuizid", r"\bsobredosis",
    r"\bquit\w+ la vida", r"\bmatar(?:se|me)\b", r"\bmorir(?:se|me)?\b",
    r"\b(?:no )?(?:quier|queri)\w* (?:vivir|desaparecer)",
    r"\bhac\w+ dano", r"\bdanarse\b", r"\bse corta(?:ba)? (?:en|los|las|con)\b",
    r"\bcortes en (?:los|las|el|la)\b", r"\bmaltrat", r"\babus(?:o|os|a|an|ar|aba|aban|aron)\b",
    r"\bviol(?:encia|acion|aron|ada|ado)\b", r"\bagre(?:d|sion)\w*",
    r"\b(?:le|la|lo) (?:pega|pegan|pegaba|pegaban|pegaron)\b", r"\bpaliza", r"\bacos(?:o|a|an|ar|aba|aban|ador\w*)\b", r"\bbullying",
    r"\bdesproteccion", r"\bnegligencia", r"\bdesampar", r"\banorexi", r"\bbulimi",
    r"\b(?:dejo|ha dejado|dejaba) de comer", r"\bamenaz",
    # euskera
    r"buruaz beste", r"bere burua(?:ri)? min", r"\bautolesio", r"\bhil nahi", r"tratu txar",
    r"\babusu", r"\bjazarpen", r"\bindarkeri", r"\bbortxa",
]))


def es_prioritario(*textos):
    return any(_URGENTE.search(_clave(t)) for t in textos if t)


def elegir_destino(tipo_necesidad, prioritario=False):
    if prioritario:
        return PRIORITARIO
    return _POR_NECESIDAD.get(tipo_necesidad, "general")
