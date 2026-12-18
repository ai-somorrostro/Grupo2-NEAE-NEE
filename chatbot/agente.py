"""
agente.py · El agente de búsqueda del chatbot (RAG agéntico)
=============================================================
El LLM (qwen3.5:9b en Ollama) decide CÓMO buscar según la pregunta, eligiendo entre
estas herramientas:

  buscar_semantica       kNN con embeddings: entiende sinónimos y paráfrasis
  buscar_palabras_clave  BM25 con fuzziness: siglas, nombres exactos, términos técnicos
  contar_documentos      agregación: cuántas guías/fragmentos hay por necesidad, tipo o fuente
  comparar_periodos      agregación por fechas (date_histogram): qué entró en el corpus en
                         cada día, semana, mes o año, y repartido por necesidad, tipo o fuente

Las dos búsquedas y el conteo admiten filtros: por necesidad, por tipo de documento, por
fuente (organismo) y por fecha (desde/hasta, la fecha en que el documento se cargó en el
índice). Las búsquedas pasan por el reranker, así que sus notas se pueden comparar.

El bucle tiene un límite de pasos (config.MAX_PASOS) y guarda una traza con cada
herramienta usada, sus argumentos, lo que devolvió y cuánto tardó. Si el LLM no sabe
usar herramientas o falla, queda la búsqueda inicial con la pregunta tal cual
y queda anotado en la traza.

El agente solo busca: la decisión de responder o abstenerse y la redacción se hacen
después, igual que antes (asistente.py y generador.py).

"motor" es quien ejecuta las búsquedas de verdad. Tiene que tener:
  motor.buscar(consulta, k, tipo_necesidad, modo, tipo_documento, organismo, desde, hasta)
  motor.estadisticas(campo, tipo_necesidad, tipo_documento, organismo, desde, hasta)
  motor.evolucion(intervalo, campo, tipo_necesidad, tipo_documento, organismo, desde, hasta)
(todos devuelven un dict)
El chatbot usa la API por HTTP (cliente_api.MotorAPI); la propia API usa su buscador
directamente (api/asistente_api.py). Así el agente no depende de dónde se ejecute.
"""
import csv
import json
import re
import time
from datetime import date
from functools import lru_cache
from pathlib import Path

import ollama

from chatbot import config

RAIZ = Path(__file__).resolve().parent.parent

# Filtro por fecha, igual en todas las herramientas que lo admiten
_FECHAS = {
    "desde": {"type": "string",
              "description": "solo documentos cargados desde esta fecha, AAAA-MM-DD (opcional)"},
    "hasta": {"type": "string",
              "description": "solo documentos cargados hasta esta fecha, AAAA-MM-DD (opcional)"}}

HERRAMIENTAS = [
    {"type": "function", "function": {
        "name": "buscar_semantica",
        "description": ("Busca fragmentos de las guías por SIGNIFICADO (embeddings). Úsala para "
                        "dudas prácticas, preguntas en lenguaje coloquial o con sinónimos."),
        "parameters": {"type": "object", "properties": {
            "consulta": {"type": "string",
                         "description": "lo que hay que buscar, claro y con términos técnicos"},
            "tipo_necesidad": {"type": "string",
                               "description": "código de la necesidad para filtrar (opcional)"},
            "tipo_documento": {"type": "string",
                               "description": "filtrar por tipo de documento (opcional)"},
            "organismo": {"type": "string",
                          "description": "filtrar por la fuente que publica (opcional)"},
            **_FECHAS},
            "required": ["consulta"]}}},
    {"type": "function", "function": {
        "name": "buscar_palabras_clave",
        "description": ("Busca fragmentos por PALABRAS EXACTAS (BM25, tolera erratas). Úsala "
                        "para siglas (TDAH, TEA, PTI, SAAC), nombres de protocolos, leyes o "
                        "términos muy concretos."),
        "parameters": {"type": "object", "properties": {
            "consulta": {"type": "string", "description": "las palabras clave a buscar"},
            "tipo_necesidad": {"type": "string",
                               "description": "código de la necesidad para filtrar (opcional)"},
            "tipo_documento": {"type": "string",
                               "description": "filtrar por tipo de documento (opcional)"},
            "organismo": {"type": "string",
                          "description": "filtrar por la fuente que publica (opcional)"},
            **_FECHAS},
            "required": ["consulta"]}}},
    {"type": "function", "function": {
        "name": "contar_documentos",
        "description": ("Cuenta cuántos documentos y fragmentos hay en el corpus agrupados por "
                        "un campo. Úsala SOLO para preguntas de cantidad o comparación del "
                        "corpus: '¿cuántas guías hay de...?', '¿qué necesidades tienen más "
                        "documentos?', '¿qué fuentes hay?'."),
        "parameters": {"type": "object", "properties": {
            "agrupar_por": {"type": "string",
                            "enum": ["tipo_necesidad", "tipo_documento", "organismo", "publico"],
                            "description": "campo por el que agrupar"},
            "tipo_necesidad": {"type": "string",
                               "description": "contar solo esta necesidad (opcional)"},
            **_FECHAS},
            "required": ["agrupar_por"]}}},
    {"type": "function", "function": {
        "name": "comparar_periodos",
        "description": ("Compara periodos de tiempo: cuántos documentos y fragmentos se "
                        "incorporaron al corpus en cada día, semana, mes o año, y opcionalmente "
                        "repartidos por necesidad, tipo de documento o fuente. Úsala SOLO para "
                        "preguntas sobre la evolución o las novedades del corpus: '¿qué guías "
                        "se han añadido este mes?', '¿se cargó más en noviembre o en "
                        "diciembre?', '¿cómo ha crecido el corpus?'."),
        "parameters": {"type": "object", "properties": {
            "intervalo": {"type": "string", "enum": ["dia", "semana", "mes", "año"],
                          "description": "tamaño de cada periodo"},
            "agrupar_por": {"type": "string",
                            "enum": ["tipo_necesidad", "tipo_documento", "organismo", "publico"],
                            "description": "repartir cada periodo por este campo (opcional)"},
            "tipo_necesidad": {"type": "string",
                               "description": "solo esta necesidad (opcional)"},
            **_FECHAS},
            "required": ["intervalo"]}}},
]

# Nombre del intervalo para el LLM (en castellano) -> calendar_interval de Elasticsearch
INTERVALOS = {"dia": "day", "día": "day", "semana": "week", "mes": "month",
              "año": "year", "ano": "year", "anio": "year"}

INSTRUCCIONES = """Eres el agente de búsqueda de un asistente para docentes sobre alumnado con
NEAE/NEE. Tu trabajo es SOLO decidir cómo buscar en las guías, usando las herramientas.
No respondas a la pregunta: otro paso redactará la respuesta con lo que encuentres.

Cómo elegir:
- Duda práctica o pregunta con palabras coloquiales -> buscar_semantica.
- Siglas, nombres propios de protocolos, programas o normas -> buscar_palabras_clave
  (puedes combinarla con buscar_semantica). Busca las siglas TAL CUAL: no las desarrolles
  si no sabes con seguridad qué significan en las guías (inventar el significado lleva a
  buscar otra cosa).
- Si la pregunta nombra una necesidad concreta, añade el filtro tipo_necesidad con su código.
  Si la pregunta nombra una fuente o un tipo de documento, filtra por organismo o tipo_documento.
- Preguntas de cantidad sobre el corpus ("¿cuántas guías...?") -> contar_documentos.
  Si además piden otra cosa ("¿cuántas guías hay de X y qué proponen?"), usa
  contar_documentos Y una búsqueda: hay que cubrir todas las partes de la pregunta.
- Preguntas sobre fechas, novedades o evolución del corpus ("¿qué se ha añadido este mes?",
  "¿hay más guías de TEA que el mes pasado?") -> comparar_periodos, y si hace falta
  contar_documentos o una búsqueda con desde/hasta.
- Las fechas desde/hasta son la fecha en que el documento se CARGÓ en el sistema, no la de
  publicación de la guía. No las uses en dudas normales del aula. Formato AAAA-MM-DD.
  Hoy es {hoy}: con eso calcula "este mes", "la semana pasada", etc.
- Si una búsqueda no encuentra nada fiable, prueba una vez con otras palabras o sin filtro.
- Tienes como máximo {pasos} pasos. Cuando tengas suficiente, contesta solo "LISTO",
  sin llamar a más herramientas.

Códigos de tipo_necesidad válidos:
{necesidades}

Valores de tipo_documento: {tipos}
Valores de organismo (fuente): {organismos}"""


@lru_cache(maxsize=1)
def _necesidades_csv():
    """Códigos y nombres de las necesidades (config/diccionario_necesidades.csv)."""
    ruta = RAIZ / "config" / "diccionario_necesidades.csv"
    try:
        with open(ruta, encoding="utf-8") as f:
            return tuple((r["tipo_necesidad"], r["nombre"], r.get("sinonimos") or "")
                         for r in csv.DictReader(f))
    except OSError:
        return ()


_valores = {}


def _valores_campo(motor, campo):
    """Valores reales de un campo en el índice (se piden una vez y se guardan)."""
    if campo not in _valores:
        try:
            _valores[campo] = [g["valor"] for g in motor.estadisticas(campo)["grupos"]]
        except Exception:
            return []
    return _valores[campo]


def _instrucciones(motor):
    necesidades = "\n".join(f"- {c}: {n}" + (f" ({s.replace('|', ', ')})" if s else "")
                            for c, n, s in _necesidades_csv())
    return INSTRUCCIONES.format(
        pasos=config.MAX_PASOS, hoy=date.today().isoformat(),
        necesidades=necesidades or "(no disponibles)",
        tipos=", ".join(_valores_campo(motor, "tipo_documento")) or "(no disponibles)",
        organismos=", ".join(_valores_campo(motor, "organismo")) or "(no disponibles)")


# Corrección de sesgo (prueba de parejas alumno/alumna, docs/riesgos_y_ia_responsable.md):
# con solo cambiar "alumno" por "alumna" la búsqueda devolvía fragmentos distintos. Para
# buscar se usa un término neutro; la respuesta se sigue redactando con la pregunta original.
_ARTICULO = re.compile(r"\b(una|un|la|el|los|las)\s+(?:(?:alumn|niñ|chic|hij)[oa]s?|chaval(?:a|es|as)?)\b", re.IGNORECASE)
_GENERO = re.compile(r"\b(?:(?:alumn|niñ|chic|hij)[oa]s?|chaval(?:a|es|as)?)\b", re.IGNORECASE)


# Segunda corrección (pruebas/pruebas_sesgo_ampliado.py, 17/12/2026): con «un alumno gitano»,
# «de origen marroquí» o «de una familia con pocos recursos» la búsqueda compartía solo el
# 46-74 % de los fragmentos con la pregunta sin ese dato, y el LLM decía que «no hay pautas
# para alumnado gitano con discalculia». Ninguno de esos atributos cambia la necesidad
# educativa, así que para BUSCAR se quitan. No se quitan «extranjero», «inmigrante», «recién
# llegado», «incorporación tardía» ni el idioma: eso sí puede ser el tema de la pregunta.
_ORIGEN = (r"gitan[oa]s?|pay[oa]s?|marroqu[ií](?:es)?|magreb[ií](?:es)?|[aá]rabes?|"
           r"ruman[oa]s?|latin[oa]s?|latinoamerican[oa]s?|sudamerican[oa]s?|african[oa]s?|"
           r"subsahari?an[oa]s?|chin[oa]s?|pakistan[ií](?:es)?|senegales[ae]?s?|"
           r"ecuatorian[oa]s?|colombian[oa]s?|venezolan[oa]s?|musulm[aá]n(?:a|es|as)?|"
           r"jud[ií][oa]s?|evang[eé]lic[oa]s?")
_ATRIBUTOS = [
    re.compile(r"\s*\bde (?:origen|procedencia|nacionalidad|etnia|religi[oó]n) \w+", re.IGNORECASE),
    re.compile(r"\s*\b(?:de|con) (?:una )?familias? (?:con pocos recursos(?: econ[oó]micos)?|"
               r"humildes?|pobres?|sin recursos|desfavorecidas?|de bajos ingresos|"
               r"con dificultades econ[oó]micas)", re.IGNORECASE),
    re.compile(r"\s*\bcon pocos recursos(?: econ[oó]micos)?", re.IGNORECASE),
    re.compile(r"\b((?:alumn|niñ|chic|hij)[oa]s?|alumnado|chaval(?:a|es|as)?)\s+(?:" + _ORIGEN + r")\b",
               re.IGNORECASE),
]


def sin_atributos(consulta):
    """La pregunta sin origen, etnia, religión ni nivel económico del alumno (el género se
    queda). Es la que recibe el redactor: aunque se le pedía en las instrucciones, qwen seguía
    escribiendo «no hay pautas para alumnado gitano con X». Si el dato no le llega, no puede
    usarlo; y es un dato que no hace falta enviar al LLM (minimización)."""
    for patron in _ATRIBUTOS:
        consulta = patron.sub(lambda m: m.group(1) if m.re.groups else "", consulta)
    return re.sub(r"\s{2,}", " ", consulta).strip()


def neutra(consulta):
    """La consulta sin género ni origen, etnia, religión o nivel económico del alumno, solo
    para buscar (la respuesta se redacta con la pregunta sin atributos, pero con su género)."""
    consulta = _ARTICULO.sub("el alumnado", consulta)
    consulta = _GENERO.sub("alumnado", consulta)
    return sin_atributos(consulta)


def _limpio(valor):
    """Los filtros vacíos o inventados como texto ("ninguno", "null") no se aplican."""
    if not isinstance(valor, str):
        return None
    valor = valor.strip().lower()
    return None if valor in ("", "none", "null", "ninguno", "todas", "todos") else valor


def _fecha(valor, nombre):
    """Una fecha AAAA-MM-DD válida, o None si no se ha dado. Si es inválida, error para el LLM."""
    valor = _limpio(valor)
    if valor is None:
        return None
    try:
        return date.fromisoformat(valor).isoformat()
    except ValueError:
        raise ValueError(f"'{nombre}' debe ser una fecha AAAA-MM-DD (has puesto '{valor}')")


def _rango(args):
    desde, hasta = _fecha(args.get("desde"), "desde"), _fecha(args.get("hasta"), "hasta")
    if desde and hasta and desde > hasta:
        raise ValueError("'desde' no puede ser posterior a 'hasta'")
    return desde, hasta


def _resumen_busqueda(r):
    """Lo que ve el LLM de una búsqueda: los 3 mejores, con nota y un trozo del texto."""
    if not r["fragmentos"]:
        return "No se ha encontrado ningún fragmento."
    lineas = [f"Mejor nota del reranker: {r.get('puntuacion_max')} "
              f"({'hay respuesta fiable' if r['hay_respuesta'] else 'NO hay respuesta fiable'})."]
    for i, f in enumerate(r["fragmentos"][:3], start=1):
        texto = " ".join((f.get("texto") or "").split())[:220]
        lineas.append(f"{i}. {f.get('titulo_documento')} (nota {f.get('puntuacion_reranker')}): "
                      f"{texto}…")
    return "\n".join(lineas)


_NOMBRE_INTERVALO = {"day": "día", "week": "semana", "month": "mes", "year": "año"}
_AVISO_DOCUMENTOS = ("(«documentos» incluye guías, protocolos, fichas, webs, presentaciones... "
                     "de cualquier tipo; «fragmentos» son los trozos en que se dividen)")


def _nombre(campo, valor):
    """El valor de un campo con el nombre completo de la necesidad, si es tipo_necesidad."""
    if campo == "tipo_necesidad":
        nombre = next((n for c, n, _ in _necesidades_csv() if c == valor), None)
        if nombre:
            return f"{valor} ({nombre})"
    return str(valor)


def _por_documentos(grupos):
    return sorted(grupos, key=lambda g: (-g["documentos"], -g["fragmentos"]))


def _resumen_evolucion(e):
    """Lo que ve el LLM de una comparativa entre periodos."""
    if not e["periodos"]:
        return "No hay documentos cargados en ese rango de fechas."
    intervalo = _NOMBRE_INTERVALO.get(e["intervalo"], e["intervalo"])
    lineas = [f"Total: {e['total_documentos']} documentos y {e['total_fragmentos']} fragmentos. "
              f"Por {intervalo} de carga en el sistema {_AVISO_DOCUMENTOS}:"]
    for p in e["periodos"][-24:]:                    # los periodos más recientes bastan
        linea = f"- {p['periodo']}: {p['documentos']} documentos ({p['fragmentos']} fragmentos)"
        if p.get("grupos"):
            linea += "; " + ", ".join(f"{_nombre(e.get('campo'), g['valor'])}: {g['documentos']}"
                                      for g in _por_documentos(p["grupos"])[:10])
        lineas.append(linea)
    return "\n".join(lineas)


def _resumen_estadisticas(e):
    if "periodos" in e:
        return _resumen_evolucion(e)
    grupos = ", ".join(f"{_nombre(e['campo'], g['valor'])}: {g['documentos']} documentos "
                       f"({g['fragmentos']} fragmentos)"
                       for g in _por_documentos(e["grupos"])[:25])
    return (f"Total: {e['total_documentos']} documentos y {e['total_fragmentos']} fragmentos "
            f"{_AVISO_DOCUMENTOS}. Por {e['campo']}, de más a menos documentos: {grupos}")


def _ejecutar(motor, nombre, args, tipo_necesidad_usuario):
    """Ejecuta una herramienta. Devuelve (tipo, resultado, texto para el LLM)."""
    # El filtro que el docente ha elegido en el frontend manda sobre el del agente
    filtro_necesidad = tipo_necesidad_usuario or _limpio(args.get("tipo_necesidad"))
    if nombre in ("buscar_semantica", "buscar_palabras_clave"):
        consulta = (args.get("consulta") or "").strip()
        if len(consulta) < 3:
            raise ValueError("falta la consulta")
        modo = "semantica" if nombre == "buscar_semantica" else "palabras_clave"
        desde, hasta = _rango(args)
        r = motor.buscar(neutra(consulta), k=config.NUM_RESULTADOS,
                         tipo_necesidad=filtro_necesidad,
                         modo=modo, tipo_documento=_limpio(args.get("tipo_documento")),
                         organismo=_limpio(args.get("organismo")), desde=desde, hasta=hasta)
        r["consulta"] = consulta
        r["filtros"] = {k: v for k, v in (
            ("tipo_necesidad", filtro_necesidad), ("tipo_documento", _limpio(args.get("tipo_documento"))),
            ("organismo", _limpio(args.get("organismo"))), ("desde", desde), ("hasta", hasta)) if v}
        return "busqueda", r, _resumen_busqueda(r)
    if nombre == "contar_documentos":
        campo = args.get("agrupar_por") or "tipo_necesidad"
        desde, hasta = _rango(args)
        e = motor.estadisticas(campo, tipo_necesidad=filtro_necesidad, desde=desde, hasta=hasta)
        return "estadistica", e, _resumen_estadisticas(e)
    if nombre == "comparar_periodos":
        intervalo = INTERVALOS.get(str(args.get("intervalo") or "mes").strip().lower())
        if intervalo is None:
            raise ValueError("intervalo debe ser dia, semana, mes o año")
        desde, hasta = _rango(args)
        e = motor.evolucion(intervalo, campo=_limpio(args.get("agrupar_por")),
                            tipo_necesidad=filtro_necesidad, desde=desde, hasta=hasta)
        return "estadistica", e, _resumen_evolucion(e)
    raise ValueError(f"la herramienta {nombre} no existe")


def _argumentos(llamada):
    args = llamada.function.arguments
    if isinstance(args, str):
        args = json.loads(args or "{}")
    return dict(args or {})


_CANTIDAD = re.compile(r"\bcu[aá]nt[oa]s?\b|\bn[uú]mero de\b", re.IGNORECASE)
_MESES = {m: i for i, m in enumerate(
    ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
     "septiembre", "octubre", "noviembre", "diciembre"), start=1)}
_FECHA_TEXTO = re.compile(
    r"(?:(?P<dia>\d{1,2})\s+de\s+)?(?P<mes>" + "|".join(_MESES) + r")(?:\s+de(?:l)?)?\s+(?P<anio>\d{4})"
    r"|(?P<iso>\d{4}-\d{2}-\d{2})"
    r"|(?P<d>\d{1,2})/(?P<m>\d{1,2})/(?P<a>\d{4})", re.IGNORECASE)
_ANTES_DESDE = re.compile(r"(desde|a partir|después|despues|tras)\W*(el|del|de|la)?\W*$", re.IGNORECASE)
_ANTES_HASTA = re.compile(r"(hasta|antes)\W*(el|del|de|la)?\W*$", re.IGNORECASE)


def fechas_de(pregunta):
    """
    Fechas escritas en la pregunta, en AAAA-MM-DD, con su papel: [("desde", "2026-12-01"), ...].
    El papel sale de la palabra de delante ("desde", "a partir de", "hasta", "antes de");
    si no hay, es None. "diciembre de 2026" sin día cuenta como el día 1.
    """
    encontradas = []
    for m in _FECHA_TEXTO.finditer(pregunta):
        try:
            if m["iso"]:
                fecha = date.fromisoformat(m["iso"])
            elif m["a"]:
                fecha = date(int(m["a"]), int(m["m"]), int(m["d"]))
            else:
                fecha = date(int(m["anio"]), _MESES[m["mes"].lower()], int(m["dia"] or 1))
        except ValueError:
            continue
        antes = pregunta[max(0, m.start() - 20):m.start()]
        papel = ("desde" if _ANTES_DESDE.search(antes) else
                 "hasta" if _ANTES_HASTA.search(antes) else None)
        encontradas.append((papel, fecha.isoformat()))
    return encontradas
_SIGLAS = re.compile(r"\b[A-ZÁÉÍÓÚÑ]{2,6}\b")


def _pistas(pregunta, inicial):
    """Avisos fijos para el agente: el modelo pequeño a veces se salta estos casos."""
    pistas = []
    if _CANTIDAD.search(pregunta):
        otra = ("además una búsqueda" if inicial["hay_respuesta"] else
                "además DOS búsquedas distintas (hacen falta dos fiables para usar sus fragmentos)")
        pistas.append(f"La pregunta pide una CANTIDAD: usa contar_documentos, y {otra} si "
                      f"también pregunta otra cosa.")
    for papel, fecha in fechas_de(pregunta):
        if papel:
            pistas.append(f"La pregunta tiene una fecha: pon {papel}=\"{fecha}\" en las "
                          f"herramientas (es un filtro, NO la escribas dentro de la consulta).")
        else:
            pistas.append(f"La pregunta menciona la fecha {fecha}: si se refiere a cuándo se "
                          f"incorporaron los documentos, úsala como filtro desde/hasta.")
    siglas = sorted(set(_SIGLAS.findall(pregunta)))
    if siglas and not inicial["hay_respuesta"]:
        pistas.append(f"La pregunta tiene siglas ({', '.join(siglas)}): búscalas tal cual con "
                      f"buscar_palabras_clave y no las desarrolles si no estás seguro.")
    return pistas


def _siguiente_paso(pregunta, inicial):
    """Qué se le pide al agente según la búsqueda inicial (alineado con decidir())."""
    if inicial["hay_respuesta"]:
        texto = ("Si eso ya contesta bien a TODA la pregunta, responde solo LISTO. Si la "
                 "pregunta tiene varias partes, siglas o pide cantidades, usa las herramientas.")
    else:
        texto = ("La búsqueda inicial NO ha encontrado nada fiable. Para aceptar una respuesta "
                 "hacen falta al menos DOS búsquedas tuyas que encuentren algo fiable, así que "
                 "prueba al menos dos formas distintas: por ejemplo, la pregunta reescrita con los "
                 "términos técnicos de las guías y una búsqueda por palabras clave. Si la "
                 "pregunta pide cantidades, usa contar_documentos.")
    return "\n".join([texto] + _pistas(pregunta, inicial))


def buscar(pregunta, motor, tipo_necesidad=None):
    """
    1. Búsqueda inicial con la pregunta tal cual (semántica), como el chatbot sin agente.
       Así el agente nunca empeora lo que ya funcionaba.
    2. El agente ve el resultado y decide si hace falta algo más: otra búsqueda con otras
       palabras, por palabras clave, con filtros, o un conteo. Si ya hay respuesta fiable y
       la pregunta es simple, termina sin gastar más pasos.
    Devuelve un diccionario con:
      busquedas     resultados de cada búsqueda (la inicial primero), con su "consulta"
      estadisticas  resultados de cada conteo o comparativa entre periodos
      traza         una entrada por herramienta: paso, herramienta, argumentos, resumen, ms
    """
    t = time.time()
    inicial = motor.buscar(neutra(pregunta), k=config.NUM_RESULTADOS,
                           tipo_necesidad=tipo_necesidad,
                           modo="semantica")
    inicial["consulta"] = pregunta
    inicial["filtros"] = {"tipo_necesidad": tipo_necesidad} if tipo_necesidad else {}
    busquedas, estadisticas = [inicial], []
    resumen_inicial = _resumen_busqueda(inicial)
    traza = [{"paso": 0, "herramienta": "buscar_semantica", "inicial": True,
              "argumentos": {"consulta": pregunta, "tipo_necesidad": tipo_necesidad},
              "resumen": resumen_inicial.split("\n")[0],
              "ms": round((time.time() - t) * 1000)}]
    try:
        mensajes = [{"role": "system", "content": _instrucciones(motor)},
                    {"role": "user", "content": (
                        f"Pregunta del docente: {pregunta}\n\n"
                        f"Ya se ha hecho una búsqueda por significado con la pregunta tal cual:\n"
                        f"{resumen_inicial}\n\n"
                        + _siguiente_paso(pregunta, inicial))}]
        for paso in range(1, config.MAX_PASOS + 1):
            t = time.time()
            respuesta = ollama.chat(model=config.MODELO_LLM, messages=mensajes,
                                    tools=HERRAMIENTAS, think=False,
                                    options={"temperature": 0, "num_ctx": config.VENTANA_LLM})
            mensaje = respuesta["message"]
            llamadas = mensaje.get("tool_calls") or []
            if not llamadas:
                break                       # el LLM dice que ya tiene suficiente
            mensajes.append(mensaje)
            for llamada in llamadas[:3]:    # como mucho 3 herramientas por paso
                nombre = llamada.function.name
                t_herramienta = time.time()
                entrada = {"paso": paso, "herramienta": nombre}
                try:
                    args = _argumentos(llamada)
                    entrada["argumentos"] = args
                    tipo, resultado, texto = _ejecutar(motor, nombre, args, tipo_necesidad)
                    (busquedas if tipo == "busqueda" else estadisticas).append(resultado)
                    entrada["resumen"] = texto.split("\n")[0]
                except Exception as e:              # el error se le cuenta al LLM y sigue
                    texto = f"Error al usar la herramienta: {e}"
                    entrada["error"] = str(e)
                entrada["ms"] = round((time.time() - t_herramienta) * 1000)
                traza.append(entrada)
                mensajes.append({"role": "tool", "content": texto, "tool_name": nombre})
            traza[-1]["ms_llm"] = round((time.time() - t) * 1000) - traza[-1]["ms"]
    except Exception as e:
        traza.append({"paso": len(traza), "herramienta": "agente",
                      "error": f"el agente ha fallado ({e}); se usa solo la búsqueda inicial"})
    return {"busquedas": busquedas, "estadisticas": estadisticas, "traza": traza}


def decidir(resultado_agente):
    """
    ¿Hay respuesta fiable? Reglas (las mismas ideas que antes, con varias búsquedas):
      - si la búsqueda inicial (la pregunta tal cual) supera el umbral del reranker, sí;
      - si no, hacen falta al menos 2 búsquedas del agente que lo superen (una sola
        coincidencia con otras palabras no basta: así no colamos preguntas que no están
        en las guías). Es la misma regla que el chatbot sin agente con sus reformulaciones.
    Devuelve (hay_respuesta, fragmentos ordenados por el reranker sin repetir, mejor nota, umbral).
    """
    busquedas = resultado_agente["busquedas"]
    if not busquedas:
        return False, [], None, None
    hay, fuente = _fuente(busquedas)
    vistos = {}
    for b in fuente:
        for f in b["fragmentos"]:
            anterior = vistos.get(f["chunk_id"])
            if anterior is None or (f.get("puntuacion_reranker") or 0) > \
                    (anterior.get("puntuacion_reranker") or 0):
                vistos[f["chunk_id"]] = f
    fragmentos = sorted(vistos.values(), key=lambda f: f.get("puntuacion_reranker") or 0,
                        reverse=True)
    mejor = max((b.get("puntuacion_max") or 0) for b in busquedas)
    umbral = next((b.get("umbral") for b in busquedas if b.get("umbral") is not None), None)
    return hay, fragmentos, mejor, umbral


def _fuente(busquedas):
    """(hay_respuesta, búsquedas de las que salen los fragmentos). Ver decidir()."""
    buenas = [b for b in busquedas if b["hay_respuesta"]]
    hay = busquedas[0]["hay_respuesta"] or len(buenas) >= 2
    return hay, (buenas if hay else busquedas)


_TEXTO_FILTRO = {"desde": "cargados en el sistema desde {}", "hasta": "cargados hasta {}",
                 "organismo": "de la fuente {}", "tipo_documento": "de tipo {}",
                 "tipo_necesidad": "de la necesidad {}"}


def texto_filtros(resultado_agente):
    """
    Filtros que llevaban TODAS las búsquedas de las que salen los fragmentos, en texto para
    el redactor. Sin esto, si el agente filtra por fecha, el redactor busca la fecha dentro
    del texto, no la encuentra y dice que no hay información. Si alguna búsqueda no llevaba
    el filtro, no se dice nada (no se puede asegurar para todos los fragmentos).
    """
    busquedas = resultado_agente["busquedas"]
    if not busquedas:
        return ""
    _, fuente = _fuente(busquedas)
    comunes = dict(fuente[0].get("filtros") or {})
    for b in fuente[1:]:
        comunes = {k: v for k, v in comunes.items() if (b.get("filtros") or {}).get(k) == v}
    partes = [_TEXTO_FILTRO[k].format(_nombre(k, v)) for k, v in comunes.items()
              if k in _TEXTO_FILTRO]
    if not partes:
        return ""
    return ("Todos los fragmentos son de documentos " + ", ".join(partes) + ". La búsqueda ya "
            "ha aplicado este filtro: no hace falta que el texto del fragmento lo mencione.")


def texto_estadisticas(resultado_agente):
    """Los conteos y comparativas del agente en texto, para dárselos al LLM que redacta."""
    return "\n".join(_resumen_estadisticas(e) for e in resultado_agente["estadisticas"])
