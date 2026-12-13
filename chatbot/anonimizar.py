"""
anonimizar.py · Quita datos personales de las consultas antes de guardarlas (riesgo R1)
======================================================================================
Un docente puede escribir el nombre de un alumno, su email, su DNI o un teléfono. Las
consultas se guardan en Elasticsearch (historial y dashboards), así que antes se cambian
esos datos por marcadores: [PERSONA], [EMAIL], [DNI], [TELEFONO], [FECHA], [AULA].

Es un filtro local con reglas (sin enviar nada fuera). No es perfecto: no detecta
referencias indirectas ("el único niño en silla de ruedas de 3º B"). Por eso la interfaz
avisa también al docente de que no escriba datos personales.

Solo afecta a lo que se GUARDA: el chatbot sigue usando la pregunta tal cual para buscar.
"""
import re

# Palabras tras las que suele ir el nombre de un menor o de una persona
_PISTAS = (r"alumn[oa]s?|niñ[oa]s?|chaval(?:a|es)?|chic[oa]s?|hij[oa]s?|estudiantes?|"
           r"compañer[oa]s?|madre|padre|tutor(?:a)?|profe(?:sor)?(?:a)?|se llama|llamad[oa]|"
           r"nombre(?: es)?|ikasle(?:a)?")
_NOMBRE = r"[A-ZÁÉÍÓÚÑ][a-záéíóúñü]+(?:\s+(?:de\s+(?:la\s+)?)?[A-ZÁÉÍÓÚÑ][a-záéíóúñü]+){0,3}"

# Siglas y palabras con mayúscula que NO son nombres (para no borrar "alumno TDAH")
_NO_NOMBRES = {"tdah", "tea", "neae", "nee", "pti", "saac", "tdl", "tel", "tca", "dea",
               "altas", "capacidades", "primaria", "secundaria", "eso", "bachillerato",
               "infantil", "fp", "ikasle", "lenguaje", "educación", "síndrome", "down",
               "asperger", "dislexia", "discalculia", "disgrafía",
               "que", "con", "de", "del", "en", "y", "el", "la", "los", "las", "un", "una",
               "no", "si", "muy", "también", "porque", "cuando", "pero"}

_REGLAS = [
    ("[EMAIL]", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    ("[DNI]", re.compile(r"\b(?:[XYZxyz]-?\d{7}|\d{8})-?[A-Za-z]\b")),
    ("[TELEFONO]", re.compile(r"(?<!\d)(?:\+34\s?)?[6789]\d{2}[\s.-]?\d{3}[\s.-]?\d{3}(?!\d)")),
    ("[FECHA]", re.compile(r"\b\d{1,2}[/-]\d{1,2}[/-](?:19|20)\d{2}\b")),
    # curso y grupo concretos ("3º B", "2ºA") ayudan a identificar a un alumno
    ("[AULA]", re.compile(r"\b\d\s?[º°ª]\s?(?:de\s+)?(?:ESO|eso|primaria|Primaria)?\s?[A-F]\b")),
]


def _cambiar_nombre(m):
    nombre = m.group("nombre")
    if nombre.split()[0].lower() in _NO_NOMBRES:
        return m.group(0)
    return m.group(0).replace(nombre, "[PERSONA]")


# Solo la pista ignora mayúsculas: el nombre TIENE que empezar por mayúscula
_RE_NOMBRE = re.compile(rf"\b(?i:{_PISTAS})\b[,:]?\s+(?i:que\s+se\s+llama\s+)?(?P<nombre>{_NOMBRE})")


def anonimizar(texto):
    """Devuelve el texto con los datos personales cambiados por marcadores."""
    if not texto:
        return texto
    for marcador, regla in _REGLAS:
        texto = regla.sub(marcador, texto)
    return _RE_NOMBRE.sub(_cambiar_nombre, texto)


def nombres(texto):
    """Nombres que el filtro ha detectado en un texto (para quitarlos también de otros
    textos donde salen sin pista, como la respuesta del LLM o las búsquedas del agente)."""
    encontrados = []
    for m in _RE_NOMBRE.finditer(texto or ""):
        if m.group("nombre").split()[0].lower() not in _NO_NOMBRES:
            encontrados.append(m.group("nombre"))
    return encontrados


def anonimizar_consulta(pregunta, otros):
    """Anonimiza la pregunta y cambia los nombres que haya en ella también en `otros`."""
    detectados = sorted(set(nombres(pregunta)), key=len, reverse=True)

    def limpio(texto):
        if not texto:
            return texto
        for nombre in detectados:
            texto = texto.replace(nombre, "[PERSONA]")
        return anonimizar(texto)
    return anonimizar(pregunta), [limpio(t) for t in otros]
