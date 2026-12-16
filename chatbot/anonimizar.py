"""
anonimizar.py · Quita datos personales de las consultas antes de guardarlas (riesgo R1)
======================================================================================
Un docente puede escribir el nombre de un alumno, su email, su DNI o un teléfono. Las
consultas se guardan en Elasticsearch (historial y dashboards), así que antes se cambian
esos datos por marcadores: [PERSONA], [EMAIL], [DNI], [TELEFONO], [FECHA], [AULA].

Es un filtro local con reglas (sin enviar nada fuera). No es perfecto: no detecta
referencias indirectas ("el único niño en silla de ruedas de 3º B"). Por eso la interfaz
avisa también al docente de que no escriba datos personales.

Los nombres se detectan de dos maneras: por la palabra de delante ("mi alumno Iker") y con una
lista de nombres frecuentes en Euskadi ("Ane se bloquea"). Un nombre poco común y sin pista se
escapa; en los casos de aula el LLM señala además los nombres que ve (chatbot/agente_casos.py).

Solo afecta a lo que se GUARDA: el chatbot sigue usando la pregunta tal cual para buscar.
"""
import re

# Palabras tras las que suele ir el nombre de un menor o de una persona
_PISTAS = (r"alumn[oa]s?|niñ[oa]s?|chaval(?:a|es)?|chic[oa]s?|hij[oa]s?|estudiantes?|"
           r"compañer[oa]s?|madre|padre|tutor(?:a)?|profe(?:sor)?(?:a)?|se llama|llamad[oa]|"
           r"nombre(?: es)?|ikasle(?:a)?")
_NOMBRE = r"[A-ZÁÉÍÓÚÑ][a-záéíóúñü]+(?:\s+(?:de\s+(?:la\s+)?)?[A-ZÁÉÍÓÚÑ][a-záéíóúñü]+){0,3}"

# "la madre de Ane": solo con familiares ("profesora de Lengua" no es un nombre)
_FAMILIA = r"madre|padre|aita|ama|hij[oa]|herman[oa]|abuel[oa]|famili(?:a|ares)"

# Nombres frecuentes, para detectarlos sin pista. Se dejan fuera los que también son palabras
# corrientes (Luz, Sol, Paz, Alba, Mar, Rosa...) porque borrarían texto que no es un nombre.
_NOMBRES_COMUNES = """Ane Nahia Irati June Laia Uxue Maialen Leire Ainhoa Amaia Nerea Miren Itziar
Garazi Ainara Naroa Maddi Haizea Izaro Malen Olatz Oihane Eider Saioa Nekane Arantxa Edurne Idoia
Jon Iker Unai Mikel Ander Julen Markel Aitor Asier Gorka Eneko Xabier Beñat Oier Ibai Aimar Ekaitz
Kepa Koldo Iñaki Iñigo Imanol Gaizka Joseba Andoni Josu Patxi Peio Egoitz Urko Aritz Hodei Danel
María Lucía Paula Carla Sara Marta Laura Elena Andrea Claudia Noelia Cristina Patricia Raquel
Beatriz Silvia Sandra Carmen Ana Isabel Teresa Valeria Daniela Sofía Julia Irene Natalia Alejandra
Pablo Hugo Álvaro Adrián Diego Javier Carlos Sergio Alejandro Daniel David Marcos Mario Jorge Raúl
Rubén Iván Óscar Víctor Manuel José Juan Antonio Luis Miguel Pedro Alberto Fernando Nicolás Gonzalo
Mohamed Ahmed Youssef Fátima Aicha Omar Yasmin Samira""".split()

# Siglas y palabras con mayúscula que NO son nombres (para no borrar "alumno TDAH")
_NO_NOMBRES = {"tdah", "tea", "neae", "nee", "pti", "saac", "tdl", "tel", "tca", "dea",
               "altas", "capacidades", "primaria", "secundaria", "eso", "bachillerato",
               "infantil", "fp", "ikasle", "lenguaje", "educación", "síndrome", "down",
               "asperger", "dislexia", "discalculia", "disgrafía",
               "que", "con", "de", "del", "en", "y", "el", "la", "los", "las", "un", "una",
               "no", "si", "muy", "también", "porque", "cuando", "pero"}

_REGLAS = [
    ("[EMAIL]", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    ("[DNI]", re.compile(r"\b(?:[XYZxyz]-?\d{7}-?[A-Za-z]|\d{2}\.?\d{3}\.?\d{3}(?:-?[A-Za-z]|\s[A-Z]))\b")),
    ("[TELEFONO]", re.compile(r"(?<!\d)(?:(?:\+|00)34[\s.-]?)?[6789]\d{2}[\s.-]?"
                              r"(?:\d{3}[\s.-]?\d{3}|\d{2}[\s.-]?\d{2}[\s.-]?\d{2})(?!\d)")),
    ("[FECHA]", re.compile(r"\b\d{1,2}[/-]\d{1,2}[/-](?:19|20)?\d{2}\b")),
    ("[FECHA]", re.compile(r"\b\d{1,2}\s+de\s+(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|"
                           r"septiembre|octubre|noviembre|diciembre)\s+del?\s+(?:19|20)\d{2}\b", re.I)),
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


_COMUNES = "|".join(_NOMBRES_COMUNES)
_RE_FAMILIA = re.compile(rf"\b(?i:{_FAMILIA})\s+de\s+(?P<nombre>{_NOMBRE})")
# "Ane", "Ane López" (con mayúscula) y "mi alumno jon" (en minúscula, solo tras una pista)
_RE_COMUN = re.compile(rf"\b(?P<nombre>(?:{_COMUNES})(?:\s+(?:de\s+(?:la\s+)?)?"
                       rf"[A-ZÁÉÍÓÚÑ][a-záéíóúñü]+){{0,3}})(?!\w)")
_RE_MINUSCULA = re.compile(rf"\b(?:{_PISTAS}|(?:{_FAMILIA})\s+de)\s+(?P<nombre>{_COMUNES})(?!\w)", re.I)
_DETECTORES = (_RE_NOMBRE, _RE_FAMILIA, _RE_COMUN, _RE_MINUSCULA)


def anonimizar(texto):
    """Devuelve el texto con los datos personales cambiados por marcadores."""
    if not texto:
        return texto
    for marcador, regla in _REGLAS:
        texto = regla.sub(marcador, texto)
    for detector in _DETECTORES:
        texto = detector.sub(_cambiar_nombre, texto)
    return texto


def nombres(texto):
    """Nombres que el filtro ha detectado en un texto (para quitarlos también de otros
    textos donde salen sin pista, como la respuesta del LLM o las búsquedas del agente)."""
    encontrados = []
    for detector in _DETECTORES:
        for m in detector.finditer(texto or ""):
            nombre = m.group("nombre")
            if nombre.split()[0].lower() not in _NO_NOMBRES and nombre not in encontrados:
                encontrados.append(nombre)
    return encontrados


def es_pista(texto):
    """¿Es una palabra como «alumno» o «madre», y no el nombre de alguien?"""
    return bool(re.fullmatch(rf"(?:{_PISTAS}|{_FAMILIA})", texto, re.I))


_RE_GRUPO = re.compile(r"\b(\d\s?\.?[º°ª](?:\s?(?:de\s+)?(?:ESO|DBH|Primaria|Bachillerato|Infantil))?)"
                       r"\s?[A-F]\b", re.I)


def limpiar(texto, conocidos=()):
    """Para los casos de aula: quita también los nombres ya detectados en otros mensajes
    (`conocidos`, enteros y cada una de sus palabras) y deja el curso sin el grupo:
    "3º B" pasa a "3º" en vez de a [AULA], porque el curso hace falta en el caso."""
    if not texto:
        return texto
    texto = _RE_GRUPO.sub(r"\1", texto)
    piezas = set(conocidos)
    for nombre in conocidos:
        piezas.update(p for p in nombre.split() if len(p) > 2 and p[0].isupper())
    for pieza in sorted(piezas, key=len, reverse=True):
        variantes = {pieza, pieza[0].upper() + pieza[1:]}
        texto = re.sub(rf"(?<!\w)(?:{'|'.join(map(re.escape, variantes))})(?!\w)", "[PERSONA]", texto)
    return anonimizar(texto)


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
