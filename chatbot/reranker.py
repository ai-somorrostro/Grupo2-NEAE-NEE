"""
reranker.py · Reordena los fragmentos y decide si hay respuesta
===============================================================
El buscador trae muchos candidatos (30) rápido pero con fallos.
El reranker (Qwen3-Reranker-0.6B) lee cada uno junto con la pregunta, que es más lento
pero mucho más fino, y le da una nota de 0 a 1: "¿este fragmento responde a la pregunta?".
 
Además sirve de filtro de "no hay respuesta": si ni el MEJOR fragmento llega al umbral,
el chatbot dice que no lo encuentra en vez de inventarse algo.
"""
from chatbot import config
 
_modelo = None
 
 
def _cargar():
    global _modelo
    if _modelo is None:
        from chatbot.modelos import Reranker
        _modelo = Reranker()
    return _modelo
 
 
def reordenar(pregunta, fragmentos):
    """Añade a cada fragmento su 'puntuacion_reranker' y los devuelve de mejor a peor."""
    notas = _cargar().puntuar(pregunta, [f["texto_contexto"] for f in fragmentos])
    for f, nota in zip(fragmentos, notas):
        f["puntuacion_reranker"] = round(nota, 3)
    return sorted(fragmentos, key=lambda f: f["puntuacion_reranker"], reverse=True)
 
 
def hay_respuesta(fragmentos_ordenados):
    """True si el mejor fragmento supera el umbral calibrado en los benchmarks."""
    return bool(fragmentos_ordenados) and \
        fragmentos_ordenados[0]["puntuacion_reranker"] >= config.UMBRAL_RESPONDER
 
 
def elegir(fragmentos_ordenados, k=config.NUM_RESULTADOS):
    """Los k mejores, quitando los que claramente no sirven."""
    return [f for f in fragmentos_ordenados[:k] if f["puntuacion_reranker"] >= config.UMBRAL_FRAGMENTO]
 