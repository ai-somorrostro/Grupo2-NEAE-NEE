"""
asistente.py · La función principal del chatbot
===============================================
responder(pregunta) une todas las piezas. El frontend (Streamlit) y la API solo
llaman a esta función, así que no necesitan saber cómo funciona por dentro.
 
Versión 2: búsqueda híbrida (30 candidatos) -> reranker (los 5 mejores) -> LLM.
Más adelante (paso 5) el agente decidirá qué búsqueda hacer.
"""
import time
 
from chatbot import buscador, config, reranker
from chatbot.generador import generar_respuesta, reformular
 
NO_ENCONTRADO = "No encuentro esa información en los documentos disponibles."
 
 
def precargar():
    """
    Carga los modelos (pplx, vectores y reranker) y hace una consulta de calentamiento.
    Sin esto, la PRIMERA pregunta tarda ~50 s porque carga todo en ese momento.
    El frontend la llama una sola vez al arrancar.
    """
    buscador.buscar_semantica("calentamiento", k=1)
    reranker.reordenar("calentamiento", buscador.buscar_palabras_clave("calentamiento", k=1))
 
 
def responder(pregunta):
    inicio = time.time()
    tiempos = {}
 
    t = time.time()
    busquedas = reformular(pregunta)            # la pregunta original + 3 reformulaciones
    tiempos["reformular_s"] = round(time.time() - t, 2)
 
    t = time.time()
    candidatos = {}                             # chunk_id -> fragmento (sin repetidos)
    for busqueda in busquedas:
        for f in buscador.buscar_hibrida(busqueda, k=config.CANDIDATOS // 2):
            candidatos.setdefault(f["chunk_id"], f)
    candidatos = list(candidatos.values())
    tiempos["busqueda_s"] = round(time.time() - t, 2)
 
    t = time.time()
    ordenados = reranker.reordenar(pregunta, candidatos)
    tiempos["reranker_s"] = round(time.time() - t, 2)
 
    if reranker.hay_respuesta(ordenados):
        fragmentos = reranker.elegir(ordenados)
        t = time.time()
        respuesta = generar_respuesta(pregunta, fragmentos)
        tiempos["llm_s"] = round(time.time() - t, 2)
        abstencion = False
    else:
        # Ni el mejor fragmento responde: no llamamos al LLM (más rápido y no se inventa nada)
        fragmentos = ordenados[:3]          # los enseñamos igual, para que se vea por qué
        respuesta = NO_ENCONTRADO
        abstencion = True
 
    return {
        "pregunta": pregunta,
        "busquedas": busquedas,
        "respuesta": respuesta,
        "abstencion": abstencion,
        "mejor_nota_reranker": ordenados[0]["puntuacion_reranker"] if ordenados else None,
        "fragmentos": fragmentos,
        "tiempos": tiempos,
        "tiempo_s": round(time.time() - inicio, 2),
    }
 
 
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
    print(f"\nTiempos: {resultado['tiempos']}  · total {resultado['tiempo_s']} s")
 