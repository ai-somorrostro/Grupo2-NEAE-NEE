"""
agente.py · El agente de búsqueda del chatbot (RAG agéntico)
=============================================================
El LLM (qwen3.5:9b en Ollama) decide CÓMO buscar según la pregunta, eligiendo entre
estas herramientas:

  buscar_semantica       kNN con embeddings: entiende sinónimos y paráfrasis
  buscar_palabras_clave  BM25 con fuzziness: siglas, nombres exactos, términos técnicos
  contar_documentos      agregación: cuántas guías/fragmentos hay por necesidad, tipo o fuente

Las dos búsquedas admiten filtros: por necesidad, por tipo de documento y por fuente
(organismo). Todas pasan por el reranker, así que sus notas se pueden comparar.

El bucle tiene un límite de pasos (config.MAX_PASOS) y guarda una traza con cada
herramienta usada, sus argumentos, lo que devolvió y cuánto tardó. Si el LLM no sabe
usar herramientas o falla, queda la búsqueda inicial con la pregunta tal cual
y queda anotado en la traza.

El agente solo busca: la decisión de responder o abstenerse y la redacción se hacen
después, igual que antes (asistente.py y generador.py).

"motor" es quien ejecuta las búsquedas de verdad. Tiene que tener:
  motor.buscar(consulta, k, tipo_necesidad, modo, tipo_documento, organismo) -> dict
  motor.estadisticas(campo, tipo_necesidad, tipo_documento, organismo)       -> dict
El chatbot usa la API por HTTP (cliente_api.MotorAPI); la propia API usa su buscador
directamente (api/asistente_api.py). Así el agente no depende de dónde se ejecute.
"""
import csv
import json
import re
import time
from functools import lru_cache
from pathlib import Path

import ollama

from chatbot import config

RAIZ = Path(__file__).resolve().parent.parent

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
                          "description": "filtrar por la fuente que publica (opcional)"}},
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
                          "description": "filtrar por la fuente que publica (opcional)"}},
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
                               "description": "contar solo esta necesidad (opcional)"}},
            "required": ["agrupar_por"]}}},
]

INSTRUCCIONES = """Eres el agente de búsqueda de un asistente para docentes sobre alumnado con
NEAE/NEE. Tu trabajo es SOLO decidir cómo buscar en las guías, usando las herramientas.
No respondas a la pregunta: otro paso redactará la respuesta con lo que encuentres.

Cómo elegir:
- Duda práctica o pregunta con palabras coloquiales -> buscar_semantica.
- Siglas, nombres propios de protocolos, programas o normas -> buscar_palabras_clave
  (puedes combinarla con buscar_semantica).
- Si la pregunta nombra una necesidad concreta, añade el filtro tipo_necesidad con su código.
  Si la pregunta nombra una fuente o un tipo de documento, filtra por organismo o tipo_documento.
- Preguntas de cantidad sobre el corpus ("¿cuántas guías...?") -> contar_documentos.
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
        pasos=config.MAX_PASOS, necesidades=necesidades or "(no disponibles)",
        tipos=", ".join(_valores_campo(motor, "tipo_documento")) or "(no disponibles)",
        organismos=", ".join(_valores_campo(motor, "organismo")) or "(no disponibles)")


# Corrección de sesgo (prueba de parejas alumno/alumna, docs/riesgos_y_ia_responsable.md):
# con solo cambiar "alumno" por "alumna" la búsqueda devolvía fragmentos distintos. Para
# buscar se usa un término neutro; la respuesta se sigue redactando con la pregunta original.
_ARTICULO = re.compile(r"\b(una|un|la|el|los|las)\s+(?:(?:alumn|niñ|chic|hij)[oa]s?|chaval(?:a|es|as)?)\b", re.IGNORECASE)
_GENERO = re.compile(r"\b(?:(?:alumn|niñ|chic|hij)[oa]s?|chaval(?:a|es|as)?)\b", re.IGNORECASE)


def neutra(consulta):
    """La consulta con el género del alumnado neutralizado, solo para buscar."""
    consulta = _ARTICULO.sub("el alumnado", consulta)
    return _GENERO.sub("alumnado", consulta)


def _limpio(valor):
    """Los filtros vacíos o inventados como texto ("ninguno", "null") no se aplican."""
    if not isinstance(valor, str):
        return None
    valor = valor.strip().lower()
    return None if valor in ("", "none", "null", "ninguno", "todas", "todos") else valor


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


def _resumen_estadisticas(e):
    grupos = ", ".join(f"{g['valor']}: {g['documentos']} documentos ({g['fragmentos']} fragmentos)"
                       for g in e["grupos"][:25])
    return (f"Total: {e['total_documentos']} documentos y {e['total_fragmentos']} fragmentos. "
            f"Por {e['campo']}: {grupos}")


def _ejecutar(motor, nombre, args, tipo_necesidad_usuario):
    """Ejecuta una herramienta. Devuelve (tipo, resultado, texto para el LLM)."""
    # El filtro que el docente ha elegido en el frontend manda sobre el del agente
    filtro_necesidad = tipo_necesidad_usuario or _limpio(args.get("tipo_necesidad"))
    if nombre in ("buscar_semantica", "buscar_palabras_clave"):
        consulta = (args.get("consulta") or "").strip()
        if len(consulta) < 3:
            raise ValueError("falta la consulta")
        modo = "semantica" if nombre == "buscar_semantica" else "palabras_clave"
        r = motor.buscar(neutra(consulta), k=config.NUM_RESULTADOS,
                         tipo_necesidad=filtro_necesidad,
                         modo=modo, tipo_documento=_limpio(args.get("tipo_documento")),
                         organismo=_limpio(args.get("organismo")))
        r["consulta"] = consulta
        return "busqueda", r, _resumen_busqueda(r)
    if nombre == "contar_documentos":
        campo = args.get("agrupar_por") or "tipo_necesidad"
        e = motor.estadisticas(campo, tipo_necesidad=filtro_necesidad)
        return "estadistica", e, _resumen_estadisticas(e)
    raise ValueError(f"la herramienta {nombre} no existe")


def _argumentos(llamada):
    args = llamada.function.arguments
    if isinstance(args, str):
        args = json.loads(args or "{}")
    return dict(args or {})


def _siguiente_paso(inicial):
    """Qué se le pide al agente según la búsqueda inicial (alineado con decidir())."""
    if inicial["hay_respuesta"]:
        return ("Si eso ya contesta bien a TODA la pregunta, responde solo LISTO. Si la "
                "pregunta tiene varias partes, siglas o pide cantidades, usa las herramientas.")
    return ("La búsqueda inicial NO ha encontrado nada fiable. Para aceptar una respuesta hacen "
            "falta al menos DOS búsquedas tuyas que encuentren algo fiable, así que prueba al "
            "menos dos formas distintas: por ejemplo, la pregunta reescrita con los términos "
            "técnicos de las guías y una búsqueda por palabras clave. Si la pregunta pide "
            "cantidades, usa contar_documentos.")


def buscar(pregunta, motor, tipo_necesidad=None):
    """
    1. Búsqueda inicial con la pregunta tal cual (semántica), como el chatbot sin agente.
       Así el agente nunca empeora lo que ya funcionaba.
    2. El agente ve el resultado y decide si hace falta algo más: otra búsqueda con otras
       palabras, por palabras clave, con filtros, o un conteo. Si ya hay respuesta fiable y
       la pregunta es simple, termina sin gastar más pasos.
    Devuelve un diccionario con:
      busquedas     resultados de cada búsqueda (la inicial primero), con su "consulta"
      estadisticas  resultados de cada conteo
      traza         una entrada por herramienta: paso, herramienta, argumentos, resumen, ms
    """
    t = time.time()
    inicial = motor.buscar(neutra(pregunta), k=config.NUM_RESULTADOS,
                           tipo_necesidad=tipo_necesidad,
                           modo="semantica")
    inicial["consulta"] = pregunta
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
                        + _siguiente_paso(inicial))}]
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
    buenas = [b for b in busquedas if b["hay_respuesta"]]
    hay = busquedas[0]["hay_respuesta"] or len(buenas) >= 2
    fuente = buenas if hay else busquedas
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


def texto_estadisticas(resultado_agente):
    """Los conteos del agente en texto, para dárselos al LLM que redacta."""
    return "\n".join(_resumen_estadisticas(e) for e in resultado_agente["estadisticas"])
