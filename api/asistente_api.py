"""
asistente_api.py · El asistente completo dentro de la API (POST /preguntar)
===========================================================================
Reutiliza el agente y el generador del chatbot (chatbot/agente.py y chatbot/asistente.py),
pero en vez de llamar a la API por HTTP, el agente usa directamente el buscador que la API
ya tiene cargado (mismos modelos, misma GPU, sin una petición de más).

El LLM está en Ollama (OLLAMA_HOST, por defecto http://localhost:11434).
"""
import sys
import time

from config import RAIZ

if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))          # para poder importar el paquete chatbot/

from chatbot.asistente import resolver_con_agente  # noqa: E402
from chatbot.cliente_api import _mapear  # noqa: E402


class MotorDirecto:
    """Adapta el Buscador de la API a lo que necesita el agente."""

    def __init__(self, buscador):
        self.buscador = buscador

    def buscar(self, consulta, k=5, tipo_necesidad=None, modo="semantica",
               tipo_documento=None, organismo=None, desde=None, hasta=None):
        r = self.buscador.buscar(consulta, k, tipo_necesidad, modo=modo,
                                 tipo_documento=tipo_documento, organismo=organismo,
                                 desde=desde, hasta=hasta)
        return {**r, "fragmentos": [_mapear(f) for f in r["fragmentos"]]}

    def estadisticas(self, campo, tipo_necesidad=None, tipo_documento=None, organismo=None,
                     desde=None, hasta=None):
        return self.buscador.estadisticas(campo, tipo_necesidad, tipo_documento, organismo,
                                          desde, hasta)

    def evolucion(self, intervalo="month", campo=None, tipo_necesidad=None, tipo_documento=None,
                  organismo=None, desde=None, hasta=None):
        return self.buscador.evolucion(intervalo, campo, tipo_necesidad, tipo_documento,
                                       organismo, desde, hasta)


def responder_con_buscador(buscador, pregunta, tipo_necesidad=None):
    inicio = time.time()
    r = resolver_con_agente(pregunta, MotorDirecto(buscador), tipo_necesidad)
    fuentes = [{"numero": i, "titulo_documento": f.get("titulo_documento"),
                "documento": f.get("documento"), "chunk_id": f.get("chunk_id"),
                "puntuacion_reranker": f.get("puntuacion_reranker"),
                "fecha": f.get("fecha"),
                "fragmento": (f.get("texto") or "")[:600]}
               for i, f in enumerate(r["fragmentos"], start=1)]
    return {"pregunta": pregunta, "respuesta": r["respuesta"], "abstencion": r["abstencion"],
            "mejor_nota_reranker": r["mejor_nota_reranker"], "umbral": r["umbral"],
            "fuentes": fuentes, "estadisticas": r["estadisticas"], "traza": r["traza"],
            # explicabilidad: qué parte sale de las guías, si la información basta y el
            # contexto exacto que recibió el LLM
            "partes": r.get("partes"), "evidencia": r.get("evidencia"),
            "contexto": r.get("contexto"), "bloqueada": r.get("bloqueada"),
            "saneado": r.get("saneado"),
            "tiempos": r["tiempos"], "tiempo_s": round(time.time() - inicio, 2)}
