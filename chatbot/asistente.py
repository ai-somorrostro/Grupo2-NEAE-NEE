"""
asistente.py · La función principal del chatbot
===============================================
responder(pregunta) une todas las piezas. El frontend (Streamlit) solo llama a
esta función, así que no necesita saber cómo funciona por dentro.

Modo agente (por defecto): el LLM decide cómo buscar (semántica, palabras clave, filtros
o conteos) con las herramientas de chatbot/agente.py, que llaman a la API. Queda una
traza de cada herramienta usada. Con AGENTE=0 en el .env se usa la búsqueda fija de antes.
Modo API sin agente: la búsqueda la hace la API de Elasticsearch
(pplx + kNN + reranker). El chatbot solo redacta la respuesta con Ollama.
Modo local (fallback): si la API falla y USAR_FALLBACK_LOCAL está activo,
busca en data/clean/chunks_limpios.json con BM25 + embeddings + reranker.
"""
import re
import time
import unicodedata

from chatbot import cliente_api, config, guardia, registro_elastic
from chatbot.contexto import construir_contexto, construir_prompt
from chatbot.fuentes import con_fechas
from chatbot.generador import generar_respuesta, pregunta_completa

NO_ENCONTRADO = "No encuentro esa información en los documentos disponibles."
MARCA_SUGERENCIA = "Sugerencia del asistente (no sale de las guías):"
SIN_ESPECIFICAS = "No hay pautas específicas"


def separar_partes(respuesta):
    """Divide la respuesta en lo que sale de las guías y la sugerencia propia del LLM (si la hay).
    Devuelve {'guias': texto con citas, 'sugerencia': texto o None}."""
    texto = respuesta or ""
    i = texto.find(MARCA_SUGERENCIA)
    if i < 0:
        return {"guias": texto.strip(), "sugerencia": None}
    sugerencia = texto[i + len(MARCA_SUGERENCIA):].strip().strip("*_ ").strip()
    return {"guias": texto[:i].rstrip(" *_\n").strip(), "sugerencia": sugerencia or None}


_SIN_ESPECIFICAS = re.compile(r"^[*_ ]*No hay pautas específicas (?:en los documentos )?para (.+?)"
                              r"(?: en los documentos)?, pero estas pautas generales sirven[^:\n]*:[*_ ]*\s*",
                              re.IGNORECASE)


def _sin(texto):
    return unicodedata.normalize("NFKD", texto.lower()).encode("ascii", "ignore").decode()


def quitar_falso_aviso(respuesta, fragmentos):
    """qwen a veces abre con «No hay pautas específicas para TEA…» y a continuación da las
    pautas de TEA que traen los fragmentos. Si la necesidad que nombra aparece en al menos dos
    de los fragmentos que ha recibido, el aviso es falso y se quita (el docente vería «evidencia
    limitada» sin motivo). Si no aparece (p. ej. dispraxia), el aviso se queda."""
    m = _SIN_ESPECIFICAS.match(respuesta or "")
    if not m:
        return respuesta, False
    nombrada = m.group(1).strip(" \"'«»")
    candidatos = [c.strip(" \"'«»") for c in re.split(r"[()]", nombrada) if len(c.strip()) >= 3]
    textos = [_sin(f.get("texto") or "") for f in fragmentos]
    for c in candidatos:
        patron = re.compile(r"\b" + re.escape(_sin(c)) + r"\b")
        if sum(bool(patron.search(t)) for t in textos) >= 2:
            resto = respuesta[m.end():]
            return resto[:1].upper() + resto[1:], True
    return respuesta, False


def nivel_evidencia(abstencion, fragmentos, mejor, umbral, respuesta="", datos=False):
    """¿Basta la información de las guías? Se calcula con las notas del reranker, sin LLM:
      suficiente    el mejor fragmento supera el umbral y hay al menos otro que también lo supera
      limitada      solo un fragmento supera el umbral, o el LLM avisa de que no hay pautas
                    específicas de esa necesidad (usa pautas generales)
      insuficiente  ningún fragmento llega al umbral: el asistente se abstiene
    Se enseña al docente encima de la respuesta."""
    if abstencion:
        return {"nivel": "insuficiente",
                "explicacion": "Ningún fragmento de las guías responde con seguridad a la pregunta "
                               f"(mejor coincidencia {mejor or 0:.2f}; hace falta {umbral or 0:.2f})."}
    if datos and not fragmentos:
        return {"nivel": "suficiente", "explicacion": "Respuesta con los conteos del índice."}
    por_encima = sum((f.get("puntuacion_reranker") or 0) >= (umbral or 0) for f in fragmentos)
    if (respuesta or "").lstrip("*_ ").startswith("No encuentro"):
        return {"nivel": "limitada",
                "explicacion": "Las guías no responden a lo que se pregunta en concreto: la "
                               "respuesta solo da información relacionada."}
    if (respuesta or "").lstrip("*_ ").startswith(SIN_ESPECIFICAS):
        return {"nivel": "limitada",
                "explicacion": "Las guías no tratan esta necesidad en concreto: la respuesta usa "
                               "pautas generales para alumnado con NEAE."}
    if por_encima <= 1:
        return {"nivel": "limitada",
                "explicacion": "Solo un fragmento de las guías supera el umbral de fiabilidad: "
                               "la respuesta puede ser incompleta."}
    return {"nivel": "suficiente",
            "explicacion": f"{por_encima} fragmentos de las guías superan el umbral de fiabilidad "
                           f"({umbral or 0:.2f})."}


def bloqueada(pregunta, motivo):
    """Respuesta fija del filtro de seguridad (chatbot/guardia.py): ni buscador ni LLM."""
    return {"respuesta": guardia.mensaje_bloqueo(motivo), "abstencion": True, "bloqueada": motivo,
            "fragmentos": [], "mejor_nota_reranker": None, "umbral": None, "busquedas": [],
            "estadisticas": [],
            "traza": [{"paso": 0, "herramienta": "guardia", "argumentos": {},
                       "resumen": f"petición bloqueada por el filtro de seguridad ({motivo})",
                       "ms": 0}],
            "partes": {"guias": "", "sugerencia": None}, "contexto": "",
            "evidencia": {"nivel": "bloqueada",
                          "explicacion": "La petición no es una duda educativa y se ha bloqueado."},
            "tiempos": {}}


def _buscar_api(pregunta, tipo_necesidad=None):
    """Pide los fragmentos a la API (Elasticsearch + pplx + reranker).

    Si la primera búsqueda no llega al umbral pero la nota está cerca, reintenta
    con las reformulaciones de la pregunta. Así una pregunta coloquial ("no para
    quieto") puede encontrar el tema técnico ("TDAH") sin bajar el umbral.
    Hacen falta al menos 2 reformulaciones con respuesta para aceptar el reintento.
    Con tipo_necesidad (p. ej. "tdah") la API solo busca en las guías de esa necesidad.
    """
    resultado = cliente_api.buscar(pregunta, k=config.NUM_RESULTADOS, tipo_necesidad=tipo_necesidad)
    busquedas = [pregunta]
    nota = resultado.get("puntuacion_max") or 0
    if config.MULTICONSULTA and not resultado["hay_respuesta"] and nota >= config.REINTENTO_MIN:
        from chatbot.generador import reformular
        buenas = []
        for alternativa in reformular(pregunta)[1:]:
            otro = cliente_api.buscar(alternativa, k=config.NUM_RESULTADOS,
                                      tipo_necesidad=tipo_necesidad)
            busquedas.append(alternativa)
            if otro["hay_respuesta"]:
                buenas.append(otro)
        # Al menos 2 de las 3 reformulaciones deben encontrar respuesta: así no
        # colamos una pregunta que no está en el corpus por una sola coincidencia.
        if len(buenas) >= 2:
            resultado = max(buenas, key=lambda r: r.get("puntuacion_max") or 0)
    return resultado, busquedas


def _buscar_local(pregunta):
    """Buscador de respaldo: BM25 + embeddings + reranker sobre el JSON local."""
    from chatbot import buscador, reranker
    from chatbot.generador import reformular

    busquedas = reformular(pregunta)
    candidatos = {}
    for busqueda in busquedas:
        for f in buscador.buscar_hibrida(busqueda, k=config.CANDIDATOS // 2):
            candidatos.setdefault(f["chunk_id"], f)
    ordenados = reranker.reordenar(pregunta, list(candidatos.values()))
    hay = reranker.hay_respuesta(ordenados)
    return {
        "hay_respuesta": hay,
        "puntuacion_max": ordenados[0]["puntuacion_reranker"] if ordenados else None,
        "umbral": config.UMBRAL_RESPONDER,
        "fragmentos": reranker.elegir(ordenados) if hay else ordenados[:3],
        "busquedas": busquedas,
        "ms": {},
    }


def _precargar_local():
    from chatbot import buscador, reranker

    buscador.buscar_semantica("calentamiento", k=1)
    reranker.reordenar("calentamiento", buscador.buscar_palabras_clave("calentamiento", k=1))


def precargar():
    """
    Comprueba la API y calienta el LLM. En modo API no se cargan modelos locales.
    El frontend la llama una sola vez al arrancar.
    """
    if config.USAR_API:
        try:
            datos = cliente_api.salud()
            print(f"API OK · índice {datos.get('indice')} · {datos.get('chunks')} chunks · "
                  f"umbral {datos.get('umbral')}")
        except cliente_api.ErrorAPI as e:
            if not config.USAR_FALLBACK_LOCAL:
                raise
            print(f"AVISO: {e}. Se usará el buscador local.")
            _precargar_local()
    else:
        _precargar_local()

    try:
        from chatbot.generador import calentar_llm
        calentar_llm()
    except Exception as e:
        print(f"AVISO: no se pudo calentar el LLM: {e}")


def resolver_con_agente(pregunta, motor, tipo_necesidad=None):
    """
    RAG agéntico: el agente elige las herramientas (chatbot/agente.py), después se decide
    si hay respuesta fiable y el LLM la redacta con los fragmentos y los conteos.
    `motor` ejecuta las búsquedas: la API por HTTP (chatbot) o su buscador (la propia API).
    """
    from chatbot import agente

    motivo = guardia.revisar_entrada(pregunta)
    if motivo:
        return bloqueada(pregunta, motivo)

    tiempos = {}
    t = time.time()
    hallado = agente.buscar(pregunta, motor, tipo_necesidad)
    tiempos["agente_s"] = round(time.time() - t, 2)
    hay, ordenados, mejor, umbral = agente.decidir(hallado)
    con_fechas(ordenados)
    datos = agente.texto_estadisticas(hallado)
    filtros = agente.texto_filtros(hallado) if hay else ""
    salida = None

    if hay or datos:
        fragmentos = ordenados[:config.NUM_RESULTADOS] if hay else []
        t = time.time()
        respuesta = generar_respuesta(agente.sin_atributos(pregunta), fragmentos, datos or None,
                                      filtros or None)
        tiempos["llm_s"] = round(time.time() - t, 2)
        respuesta, salida = guardia.revisar_salida(respuesta)
        respuesta, saneado = guardia.sanear(respuesta)
        respuesta, _ = quitar_falso_aviso(respuesta, fragmentos)
        abstencion = False
        # lo que ha recibido el LLM, tal cual (se puede consultar desde la interfaz)
        contexto = construir_prompt(agente.sin_atributos(pregunta), construir_contexto(fragmentos),
                                    datos or None,
                                    filtros or None)
    else:
        respuesta = NO_ENCONTRADO
        fragmentos = ordenados[:3]          # se enseñan igual, para ver por qué
        abstencion = True
        contexto = ""
        saneado = []

    r = {
        "respuesta": respuesta,
        "abstencion": abstencion,
        "fragmentos": fragmentos,
        "mejor_nota_reranker": mejor,
        "umbral": umbral,
        "busquedas": [b["consulta"] for b in hallado["busquedas"]],
        "estadisticas": hallado["estadisticas"],
        "traza": hallado["traza"],
        "partes": separar_partes(respuesta),
        "contexto": contexto,
        "evidencia": nivel_evidencia(abstencion, fragmentos, mejor, umbral, respuesta, bool(datos)),
        "saneado": saneado,           # lo que el filtro de salida ha quitado (dosis, URLs)
        "tiempos": tiempos,
    }
    if salida:
        r["bloqueada"] = salida
        r["evidencia"] = {"nivel": "bloqueada",
                          "explicacion": "La respuesta del modelo repetía instrucciones internas "
                                         "y se ha sustituido."}
    return r


def responder(pregunta, tipo_necesidad=None, historial=None, sesion_id=None, guardar=True):
    """tipo_necesidad (opcional): busca solo en las guías de esa necesidad. Solo lo
    aplica la API; el buscador local de respaldo no tiene ese dato y lo ignora.
    historial (opcional): [(pregunta, respuesta), ...] de la conversación, para entender
    preguntas de seguimiento («¿y en secundaria?»).
    guardar=False: la consulta NO se registra en ELK (opción «No guardar mis consultas»)."""
    inicio = time.time()
    original = pregunta
    motivo = guardia.revisar_entrada(pregunta)
    if motivo:                      # ni memoria, ni buscador, ni LLM, ni registro del texto
        r = bloqueada(pregunta, motivo)
        r.pop("tiempos")
        return {"pregunta": original, "pregunta_entendida": None, **r, "tipo_necesidad": None,
                "tiempos": {}, "tiempo_s": round(time.time() - inicio, 2)}
    if historial:
        t = time.time()
        pregunta = pregunta_completa(pregunta, historial)
        tiempos_memoria = round(time.time() - t, 2)
    filtro = tipo_necesidad if config.USAR_API else None
    tiempos = {"memoria_s": tiempos_memoria} if historial else {}
    busquedas = [pregunta]

    if sesion_id:                   # límite de peticiones por docente en la API
        cliente_api.USUARIO.set(sesion_id)

    if config.USAR_API and config.AGENTE:
        try:
            r = resolver_con_agente(pregunta, cliente_api.MotorAPI(), tipo_necesidad)
        except Exception as e:
            if not config.USAR_FALLBACK_LOCAL:
                raise
            print(f"AVISO: API no disponible ({e}). Uso el buscador local.")
        else:
            tiempos.update(r.pop("tiempos"))
            resultado_final = {
                "pregunta": original,
                "pregunta_entendida": pregunta if pregunta != original else None,
                **r,
                "tipo_necesidad": filtro,
                "tiempos": tiempos,
                "tiempo_s": round(time.time() - inicio, 2),
            }
            if guardar:
                registro_elastic.registrar(resultado_final, sesion_id)
            return resultado_final

    if config.USAR_API and not config.AGENTE:
        try:
            t = time.time()
            resultado, busquedas = _buscar_api(pregunta, tipo_necesidad)
            tiempos["api_s"] = round(time.time() - t, 2)
        except Exception as e:
            if not config.USAR_FALLBACK_LOCAL:
                raise
            print(f"AVISO: API no disponible ({e}). Uso el buscador local.")
            filtro = None
            t = time.time()
            resultado = _buscar_local(pregunta)
            tiempos["busqueda_local_s"] = round(time.time() - t, 2)
            busquedas = resultado.get("busquedas", busquedas)
    else:
        t = time.time()
        resultado = _buscar_local(pregunta)
        tiempos["busqueda_local_s"] = round(time.time() - t, 2)
        busquedas = resultado.get("busquedas", busquedas)

    ordenados = con_fechas(resultado["fragmentos"])
    abstencion = not resultado["hay_respuesta"]
    contexto = ""
    if abstencion:
        respuesta = NO_ENCONTRADO
        fragmentos = ordenados[:3]          # se enseñan igual, para ver por qué
    else:
        from chatbot import agente
        fragmentos = ordenados[:config.NUM_RESULTADOS]
        t = time.time()
        respuesta = generar_respuesta(agente.sin_atributos(pregunta), fragmentos)
        tiempos["llm_s"] = round(time.time() - t, 2)
        respuesta, _ = guardia.revisar_salida(respuesta)
        respuesta, _ = guardia.sanear(respuesta)
        respuesta, _ = quitar_falso_aviso(respuesta, fragmentos)
        contexto = construir_prompt(agente.sin_atributos(pregunta), construir_contexto(fragmentos))

    for nombre, ms in (resultado.get("ms") or {}).items():
        tiempos[f"api_{nombre}_ms"] = ms

    resultado_final = {
        "pregunta": original,
        "pregunta_entendida": pregunta if pregunta != original else None,   # memoria
        "busquedas": busquedas,
        "respuesta": respuesta,
        "abstencion": abstencion,
        "mejor_nota_reranker": resultado.get("puntuacion_max"),
        "umbral": resultado.get("umbral"),
        "tipo_necesidad": filtro,         # filtro aplicado de verdad (None = todas)
        "fragmentos": fragmentos,
        "partes": separar_partes(respuesta),
        "contexto": contexto,
        "evidencia": nivel_evidencia(abstencion, fragmentos, resultado.get("puntuacion_max"),
                                     resultado.get("umbral"), respuesta),
        "tiempos": tiempos,
        "tiempo_s": round(time.time() - inicio, 2),
    }
    if guardar:
        registro_elastic.registrar(resultado_final, sesion_id)
    return resultado_final


# Para probarlo desde la terminal:  python -m chatbot.asistente "tu pregunta"
if __name__ == "__main__":
    import sys

    pregunta = " ".join(sys.argv[1:]) or "¿Qué es la dislexia?"
    resultado = responder(pregunta)
    print(resultado["respuesta"])
    print("Búsquedas:", resultado["busquedas"])
    print(f"\n¿Se abstiene?: {resultado['abstencion']}  (mejor nota del reranker: "
          f"{resultado['mejor_nota_reranker']})")
    print("\nFuentes:")
    for numero, f in enumerate(resultado["fragmentos"], start=1):
        print(f"  [{numero}] {f['titulo_documento']}  (reranker {f['puntuacion_reranker']})")
    if resultado.get("traza"):
        print("\nTraza del agente:")
        for paso in resultado["traza"]:
            print(f"  paso {paso['paso']} · {paso['herramienta']} {paso.get('argumentos', '')}"
                  f" -> {paso.get('resumen') or paso.get('error')}  ({paso.get('ms')} ms)")
    print(f"\nTiempos: {resultado['tiempos']}  · total {resultado['tiempo_s']} s")
