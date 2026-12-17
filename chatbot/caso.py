"""
caso.py · Esquema único de un caso de aula del profesorado
==========================================================
`Caso` dice qué campos tiene un caso y qué valores se admiten. Lo usan el formulario, el
agente (chatbot/agente_casos.py) y el esquema que se le pasa al LLM, así que si cambia un
campo o un desplegable se cambia solo aquí (o en los archivos de los que salen los valores:
config/diccionario_necesidades.csv y ETAPAS de scripts/05_generar_casos.py).
"""
import csv
import importlib.util
import re
import unicodedata
from datetime import date
from pathlib import Path
from typing import Annotated, Literal, Optional

from pydantic import (BaseModel, ConfigDict, Field, StringConstraints, ValidationError,
                      create_model)

RAIZ = Path(__file__).resolve().parents[1]

# El 05 comprueba y guarda los casos (su nombre empieza por un número: no se puede importar)
_spec = importlib.util.spec_from_file_location("generador_casos",
                                               RAIZ / "scripts" / "05_generar_casos.py")
casos = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(casos)

ETAPAS = casos.ETAPAS
with open(RAIZ / "config" / "diccionario_necesidades.csv", encoding="utf-8") as _f:
    _FILAS = list(csv.DictReader(_f))
NECESIDADES = {f["tipo_necesidad"]: f["nombre"] for f in _FILAS}


# ------------------------------------------------------------------ el modelo
Texto = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Lista = Annotated[list[Texto], Field(min_length=1)]


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Problema(_Base):
    descripcion: Texto = Field(description="Qué pasaba en el aula")
    sintomas: Lista = Field(description="Qué observaba el docente y qué le costaba al alumno o "
                                        "alumna, un elemento por idea")


class Solucion(_Base):
    descripcion: Texto = Field(description="Qué hizo el docente, en general")
    medidas: Lista = Field(description="Medidas concretas que aplicó, un elemento por medida")


class Caso(_Base):
    tipo_necesidad: Literal[tuple(NECESIDADES)] = Field(description="Necesidad educativa")
    etapa: Literal[tuple(ETAPAS)] = Field(description="Etapa educativa")
    curso: Texto = Field(description="Curso, sin el grupo. Por ejemplo, 3º de Primaria")
    titulo: Texto = Field(description="Título corto del caso")
    problema: Problema
    solucion: Solucion
    resultado: Texto = Field(description="Qué resultado tuvo lo que hizo")


# Los campos en el orden en que se preguntan. El título va al final: casi nunca hace falta pedirlo.
CAMPOS = ["tipo_necesidad", "etapa", "curso", "problema.descripcion", "problema.sintomas",
          "solucion.descripcion", "solucion.medidas", "resultado", "titulo"]
LISTAS = {"problema.sintomas", "solucion.medidas"}


# ------------------------------------------------------------------ datos a medias
def leer(datos, campo):
    """El valor de un campo ("problema.sintomas") en un caso a medias, o None."""
    for parte in campo.split("."):
        if not isinstance(datos, dict):     # el LLM puede poner un texto donde va un objeto
            return None
        datos = datos.get(parte)
    return datos


def poner(datos, campo, valor):
    *padres, ultimo = campo.split(".")
    for parte in padres:
        datos = datos.setdefault(parte, {})
    datos[ultimo] = valor


def campos_que_faltan(datos):
    """Los campos que Pydantic no da por buenos, en el orden en que se preguntan."""
    # sin los grupos, Pydantic diría "falta problema" en vez de qué parte falta
    try:
        Caso.model_validate({"problema": {}, "solucion": {}, **datos})
        return []
    except ValidationError as error:
        malos = {".".join(str(p) for p in e["loc"][:2 if e["loc"][0] in ("problema", "solucion") else 1])
                 for e in error.errors()}
    return [c for c in CAMPOS if c in malos]


def _parcial(modelo):
    """El mismo modelo con todo opcional. Con el esquema completo, el LLM se vería obligado a
    inventar los datos que el docente no ha dicho."""
    campos = {}
    for nombre, campo in modelo.model_fields.items():
        tipo = campo.annotation
        if isinstance(tipo, type) and issubclass(tipo, BaseModel):
            tipo = _parcial(tipo)
        elif nombre in {c.split(".")[-1] for c in LISTAS}:
            tipo = list[str]
        campos[nombre] = (Optional[tipo], Field(default=None, description=campo.description))
    return create_model(f"{modelo.__name__}Parcial", __base__=_Base, **campos)


CasoParcial = _parcial(Caso)


def esquema_llm(modelo):
    """JSON schema para el `format` de Ollama: sin $ref y con todas las claves obligatorias
    (aunque valgan null), para que el LLM se pronuncie sobre cada dato."""
    esquema = modelo.model_json_schema()
    definiciones = esquema.pop("$defs", {})

    def resolver(nodo):
        if isinstance(nodo, list):
            return [resolver(n) for n in nodo]
        if not isinstance(nodo, dict):
            return nodo
        if "$ref" in nodo:
            return resolver(definiciones[nodo["$ref"].rsplit("/", 1)[1]])
        nodo = {k: resolver(v) for k, v in nodo.items() if k not in ("title", "default")
                or isinstance(v, dict)}
        if "properties" in nodo:
            nodo["required"] = list(nodo["properties"])
        return nodo
    return resolver(esquema)


# ------------------------------------------------------------------ valores de los desplegables
def _clave(texto):
    sin_tildes = "".join(c for c in unicodedata.normalize("NFD", str(texto).lower())
                         if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", sin_tildes).strip()


_EUSKERA = {
    "autismoa": "tea", "arreta falta": "tdah", "hiperaktibitatea": "tdah",
    "gaitasun handiak": "altas_capacidades", "adimen gaitasun handiak": "altas_capacidades",
    "ikusmen urritasuna": "discapacidad_visual", "entzumen urritasuna": "discapacidad_auditiva",
    "adimen urritasuna": "discapacidad_intelectual", "urritasun motorra": "discapacidad_motora",
    "osasun mentala": "salud_mental", "antsietatea": "salud_mental", "diskalkulia": "discalculia",
    "disortografia": "disortografia", "dispraxia": "dispraxia", "portaera arazoak": "conducta",
    "gaixotasun kronikoa": "enfermedad", "emozioen erregulazioa": "regulacion_emocional",
}
ALIAS = {
    "tipo_necesidad": {_clave(a): f["tipo_necesidad"] for f in reversed(_FILAS)
                       for a in (*f["sinonimos"].split("|"), f["nombre"], f["tipo_necesidad"])
                       if _clave(a)} | _EUSKERA,
    # "LH" no está: en euskera es Primaria (Lehen Hezkuntza) y también FP (Lanbide Heziketa)
    "etapa": {_clave(e): e for e in ETAPAS} | {_clave(n): e for e, n in ETAPAS.items()} | {
        "educacion infantil": "infantil", "haur hezkuntza": "infantil",
        "educacion primaria": "primaria", "lehen hezkuntza": "primaria",
        "secundaria": "eso", "educacion secundaria": "eso", "dbh": "eso",
        "derrigorrezko bigarren hezkuntza": "eso", "batxilergoa": "bachillerato",
        "formacion profesional": "fp", "lanbide heziketa": "fp", "ciclo formativo": "fp"},
}
_SOLO_EXACTOS = {"once", "general"}        # "tiene once años" no habla de la ONCE


def normalizar(campo, valor):
    """Pasa un sinónimo al valor permitido del desplegable. None si no está claro cuál es."""
    alias, texto = ALIAS[campo], _clave(valor or "")
    if texto in alias:
        return alias[texto]
    encontrados = {v for a, v in alias.items()
                   if a not in _SOLO_EXACTOS and re.search(rf"\b{re.escape(a)}\b", texto)}
    return encontrados.pop() if len(encontrados) == 1 else None


# ------------------------------------------------------------------ el JSON que se envía
def montar_json(caso, **cambios):
    """El JSON de un caso tal como va a Kafka. Lo usan el formulario y el agente; el agente
    añade con `cambios` su origen, el caso_id y el destino."""
    datos = caso.model_dump()
    completo = {
        "chunk_id": None, "doc_id": "casos_uso",
        "origen": "caso_real", "simulado": False,       # así se distingue de los de qwen
        "tipo_documento": "caso_uso", "tipo_necesidad": datos["tipo_necesidad"],
        "nombre_necesidad": NECESIDADES[datos["tipo_necesidad"]],
        "subtipo": None, "publico": "docentes", "sensible": False,
        "etapa": datos["etapa"], "curso": datos["curso"], "titulo": datos["titulo"],
        # los casos simulados separan las dificultades; aquí van con los síntomas, en una sola lista
        "problema": datos["problema"] | {"dificultades": []}, "solucion": datos["solucion"],
        "resultado": datos["resultado"], "fuentes": [], "texto": None,
        "modelo": None, "fecha": date.today().isoformat(),
    }
    completo["texto"] = casos.a_texto(completo)
    return completo | cambios


def motivo_rechazo(caso_json):
    """Las mismas comprobaciones que hará el consumidor (castellano, repetido...), para avisar
    antes de enviar. Devuelve el motivo o None."""
    return casos.guardar_caso(dict(caso_json), casos.leer_casos())


def ya_recibido(caso_id):
    """¿El consumidor ya ha guardado este caso? (Kafka lo recibió aunque no llegó a confirmarlo)"""
    return any(c.get("caso_id") == caso_id for c in casos.leer_casos())
