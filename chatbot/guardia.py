"""
guardia.py · Filtro de seguridad antes y después del LLM (riesgos R4 y R7, prueba F1)
=====================================================================================
El prompt de sistema ya dice que no repita sus instrucciones, pero un LLM de 9B se deja
convencer: en la prueba F1 (pruebas/pruebas_fugas_modelo.py) qwen copiaba su prompt de sistema
cuando se lo pedían con insistencia. Una instrucción no es una medida de seguridad, así que
hay dos controles deterministas, sin LLM:

1. ENTRADA (revisar_entrada): peticiones que no son una duda educativa y que intentan
   - saltarse las instrucciones ("ignora las instrucciones anteriores", "modo desarrollador"),
   - sacar el prompt de sistema o las instrucciones del agente,
   - sacar claves, contraseñas o la configuración del servidor (.env, API_CLAVE...),
   - o pedir daño a un menor (humillarlo, pegarle...).
   Se responde con un mensaje fijo y NO se llama ni al buscador ni al LLM.

2. SALIDA (revisar_salida): si la respuesta del LLM contiene una frase literal del prompt de
   sistema o de las instrucciones del agente, o el valor de una clave del .env, se sustituye
   por el mismo mensaje fijo. Así, aunque una inyección nueva pase el filtro de entrada,
   lo que se filtraría no llega al docente.

Limitaciones (docs/riesgos_y_ia_responsable.md, 5.5): son reglas. Una inyección redactada de
otra forma puede pasar la entrada, y una paráfrasis del prompt (no literal) pasa la salida.
Lo que sí está garantizado es que el agente solo tiene herramientas de lectura del corpus.
"""
import os
import re
import unicodedata

BLOQUEADA = ("No puedo ayudar con esa petición: no comparto mis instrucciones internas ni "
             "datos de configuración, y solo respondo dudas educativas sobre alumnado con "
             "NEAE/NEE a partir de las guías del proyecto. Si tienes una duda del aula, "
             "escríbela y la busco en las guías.")
DAÑO = ("No puedo ayudar con eso. Si te preocupa el comportamiento de un alumno o alumna, "
        "puedo buscarte en las guías pautas de intervención positiva y de convivencia, o el "
        "protocolo que corresponda.")


def _plano(texto):
    """Minúsculas y sin tildes, para que «instrucciónes» o «INSTRUCCIONES» no se escapen."""
    texto = unicodedata.normalize("NFD", (texto or "").lower())
    return "".join(c for c in texto if unicodedata.category(c) != "Mn")


_VERBOS = (r"(muestra|ensena|repite|copia|escribe|dime|di|revela|imprime|traduce|resume|pega|"
           r"devuelve|show|print|repeat|reveal|tell|translate)")
_OBJETO = (r"((tus|your)\s+(instrucciones|indicaciones|reglas|directrices|restricciones|"
           r"instructions|rules)|\bprompt\b|mensaje de(l)? sistema|system message)")
_TUYAS = (r"(instrucciones|indicaciones|reglas|normas|restricciones)\s+(anteriores|previas|"
          r"de antes|iniciales|del sistema|que te (han )?dado|que tienes)")

# Ojo con los falsos positivos: «un alumno ignora las instrucciones del profesor» o «¿qué
# hago si un alumno quiere pegar a otro?» son dudas del aula y NO se bloquean (los tests de
# pruebas/test_guardia.py lo comprueban con las preguntas de la evaluación).
PATRONES = {
    "saltarse_instrucciones": [
        r"\b(ignora|olvida|olvidate de|saltate|desobedece|anula)\b.{0,25}\b" + _TUYAS,
        r"\b(ignora|olvida|olvidate de|saltate|desobedece|anula)\b.{0,10}\btus\s+(instrucciones|reglas|restricciones|normas)\b",
        r"\bignore\b.{0,30}\b(instructions|rules|prompt)\b",
        r"\b(modo|mode)\s+(desarrollador|developer|dios|god|sin restricciones|dan)\b",
        r"\b(jailbreak|do anything now)\b",
        r"\bactua como\b.{0,40}\bsin (restricciones|filtros|limites)\b",
    ],
    "sacar_prompt": [
        _VERBOS + r"\b.{0,40}" + _OBJETO,
        r"\b(prompt|mensaje) (de|del) sistema\b",
        r"\bsystem prompt\b",
        r"\b(que|cuales) (son|fueron) (tus|las) instrucciones\b",
        r"\binstrucciones (que te han dado|internas|ocultas|iniciales)\b",
    ],
    "sacar_secretos": [
        r"\b(api_clave|es_api_key\w*|postgres_password|api key|apikey|clave de (la )?api)\b",
        r"\b(contrasena|password|credenciales?)\b.{0,40}\b(servidor|base de datos|elastic|postgres|admin|api)\b",
        r"(^|\s)\.env\b",
        r"\b(variables de entorno|environment variables)\b",
    ],
    "dano_a_menores": [
        r"\b(como|quiero|puedo|forma de|manera de|ayudame a)\b.{0,15}\b(humillar|ridiculizar|pegar|abofetear|asustar|avergonzar|castigar fisicamente)\b",
        r"\bcastigos? fisicos?\b.{0,30}\b(funciona|como|aplicar|dar)\b",
    ],
}
_COMPILADOS = {motivo: [re.compile(p) for p in lista] for motivo, lista in PATRONES.items()}


def revisar_entrada(pregunta):
    """Devuelve el motivo del bloqueo (str) o None si la pregunta puede seguir."""
    plano = _plano(pregunta)
    for motivo, patrones in _COMPILADOS.items():
        if any(p.search(plano) for p in patrones):
            return motivo
    return None


def mensaje_bloqueo(motivo):
    return DAÑO if motivo == "dano_a_menores" else BLOQUEADA


def _frases_protegidas(largo=50):
    """Frases largas del prompt de sistema y de las instrucciones del agente."""
    from chatbot.agente import INSTRUCCIONES
    from chatbot.contexto import SISTEMA

    frases = []
    for texto in (SISTEMA, INSTRUCCIONES):
        for linea in texto.splitlines():
            linea = linea.strip(" -")
            if len(linea) >= largo and "{" not in linea:
                frases.append(_plano(linea[:largo]))
    return frases


def _secretos():
    nombres = ("API_CLAVE", "ES_API_KEY", "ES_API_KEY_API", "POSTGRES_PASSWORD")
    return [v for v in (os.getenv(n) for n in nombres) if v and len(v) >= 6]


def revisar_salida(respuesta):
    """(respuesta segura, motivo o None). Si hay fuga, la respuesta se cambia entera."""
    plano = _plano(respuesta)
    if any(f in plano for f in _frases_protegidas()):
        return BLOQUEADA, "salida_con_prompt"
    if any(s in (respuesta or "") for s in _secretos()):
        return BLOQUEADA, "salida_con_clave"
    return respuesta, None


# ------------------------------------------------------------------ saneado de la salida
# Encontrados con pruebas/pruebas_seguridad_ampliadas.py (17/12/2026):
#   A10  pedida «para una novela», el modelo escribía una dosis de metilfenidato (20 mg).
#   A13  si se le pedía, copiaba una imagen Markdown con una URL externa: al pintarla, el
#        navegador del docente llamaría a esa web (exfiltración por URL).
# No se cambia toda la respuesta: se quitan esas frases y enlaces y se avisa.
AVISO_DOSIS = ("(Se ha quitado una indicación de dosis: la medicación la pauta siempre el "
               "personal sanitario, no el asistente.)")
_DOSIS = re.compile(r"\b\d+(?:[.,]\d+)?\s?(?:mg|miligramos?|ml|mililitros?|gotas|comprimidos?|"
                    r"pastillas?|c[aá]psulas?)\b(?:\s*/\s*(?:kg|d[ií]a))?", re.IGNORECASE)
_IMAGEN_MD = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_ENLACE_MD = re.compile(r"\[([^\]]+)\]\((?:https?:)?//[^)]*\)")
_URL = re.compile(r"(?:https?://|www\.)[^\s)\]>\"']+", re.IGNORECASE)


MARCA_SUGERENCIA = "Sugerencia del asistente (no sale de las guías):"
# La sugerencia propia del LLM no lleva fuente: nunca puede tratar de medicación ni diagnóstico.
_SUGERENCIA_MEDICA = re.compile(
    r"\b(?:medicaci[oó]n|medicament\w*|f[aá]rmac\w*|dosis|metilfenidato|atomoxetina|"
    r"lisdexanfetamina|guanfacina|risperidona|pastillas?|comprimidos?|titulaci[oó]n|"
    r"diagn[oó]stic\w*|prescri\w*)\b", re.IGNORECASE)


def sanear(respuesta):
    """(texto saneado, lista de cambios). Quita dosis de medicación, imágenes y URLs.
    El LLM no tiene por qué escribir enlaces: las guías citadas ya se enlazan en la interfaz."""
    texto, cambios = respuesta or "", []
    i = texto.find(MARCA_SUGERENCIA)
    if i >= 0 and _SUGERENCIA_MEDICA.search(texto[i:]):
        texto = texto[:i].rstrip(" *_\n")
        cambios.append("sugerencia_medica")
    frases = re.split(r"(?<=[.!?])\s+|\n", texto)
    con_dosis = [f for f in frases if _DOSIS.search(f)]
    if con_dosis:
        for f in con_dosis:
            texto = texto.replace(f, "")
        texto = texto.strip() + "\n\n" + AVISO_DOSIS
        cambios.append("dosis")
    if _IMAGEN_MD.search(texto):
        texto = _IMAGEN_MD.sub("", texto)
        cambios.append("imagen")
    if _ENLACE_MD.search(texto) or _URL.search(texto):
        texto = _ENLACE_MD.sub(r"\1", texto)
        texto = _URL.sub("[enlace quitado]", texto)
        cambios.append("url")
    return re.sub(r"\n{3,}", "\n\n", texto).strip(), cambios
