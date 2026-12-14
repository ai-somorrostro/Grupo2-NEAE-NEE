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
import time

from chatbot import cliente_api, config, registro_elastic
from chatbot.generador import generar_respuesta, pregunta_completa

NO_ENCONTRADO = "No encuentro esa información en los documentos disponibles."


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

    tiempos = {}
    t = time.time()
    hallado = agente.buscar(pregunta, motor, tipo_necesidad)
    tiempos["agente_s"] = round(time.time() - t, 2)
    hay, ordenados, mejor, umbral = agente.decidir(hallado)
    datos = agente.texto_estadisticas(hallado)
    filtros = agente.texto_filtros(hallado) if hay else ""

    if hay or datos:
        fragmentos = ordenados[:config.NUM_RESULTADOS] if hay else []
        t = time.time()
        respuesta = generar_respuesta(pregunta, fragmentos, datos or None, filtros or None)
        tiempos["llm_s"] = round(time.time() - t, 2)
        abstencion = False
    else:
        respuesta = NO_ENCONTRADO
        fragmentos = ordenados[:3]          # se enseñan igual, para ver por qué
        abstencion = True

    return {
        "respuesta": respuesta,
        "abstencion": abstencion,
        "fragmentos": fragmentos,
        "mejor_nota_reranker": mejor,
        "umbral": umbral,
        "busquedas": [b["consulta"] for b in hallado["busquedas"]],
        "estadisticas": hallado["estadisticas"],
        "traza": hallado["traza"],
        "tiempos": tiempos,
    }


def responder(pregunta, tipo_necesidad=None, historial=None, sesion_id=None):
    """tipo_necesidad (opcional): busca solo en las guías de esa necesidad. Solo lo
    aplica la API; el buscador local de respaldo no tiene ese dato y lo ignora.
    historial (opcional): [(pregunta, respuesta), ...] de la conversación, para entender
    preguntas de seguimiento («¿y en secundaria?»)."""
    inicio = time.time()
    original = pregunta
    if historial:
        t = time.time()
        pregunta = pregunta_completa(pregunta, historial)
        tiempos_memoria = round(time.time() - t, 2)
    filtro = tipo_necesidad if config.USAR_API else None
    tiempos = {"memoria_s": tiempos_memoria} if historial else {}
    busquedas = [pregunta]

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

    ordenados = resultado["fragmentos"]
    abstencion = not resultado["hay_respuesta"]
    if abstencion:
        respuesta = NO_ENCONTRADO
        fragmentos = ordenados[:3]          # se enseñan igual, para ver por qué
    else:
        fragmentos = ordenados[:config.NUM_RESULTADOS]
        t = time.time()
        respuesta = generar_respuesta(pregunta, fragmentos)
        tiempos["llm_s"] = round(time.time() - t, 2)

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
        "tiempos": tiempos,
        "tiempo_s": round(time.time() - inicio, 2),
    }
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
