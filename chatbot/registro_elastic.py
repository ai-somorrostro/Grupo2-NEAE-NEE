"""
registro_elastic.py · Guarda cada consulta del chatbot en ELK
=============================================================
Envía un documento a Logstash (:8081) para que acabe en el data stream
neae-consultas-activo. Se hace en un hilo aparte para no bloquear ni romper
el chat si Logstash no está disponible.
"""
import logging
import threading
from datetime import datetime, timezone

import requests

from chatbot import config

log = logging.getLogger(__name__)


def _fuentes(fragmentos):
    return [
        {
            "chunk_id": f.get("chunk_id"),
            "doc_id": f.get("doc_id"),
            "titulo_documento": f.get("titulo_documento"),
            "documento": f.get("documento"),
            "puntuacion_reranker": f.get("puntuacion_reranker"),
        }
        for f in (fragmentos or [])
    ]


def _documento(resultado, sesion_id=None):
    total = resultado.get("tiempo_s")
    return {
        "@timestamp": datetime.now(timezone.utc).isoformat(),
        "pregunta": resultado.get("pregunta"),
        "respuesta": resultado.get("respuesta"),
        "abstencion": bool(resultado.get("abstencion")),
        "busquedas": resultado.get("busquedas", []),
        "mejor_nota_reranker": resultado.get("mejor_nota_reranker"),
        "umbral": resultado.get("umbral"),
        "tiempo_total_s": total,
        "tiempo_respuesta_ms": int(total * 1000) if total is not None else None,
        "tiempos": resultado.get("tiempos", {}),
        "modelo": config.MODELO_LLM,
        "sesion_id": sesion_id,
        "fuentes": _fuentes(resultado.get("fragmentos")),
    }


def _enviar(documento):
    try:
        respuesta = requests.post(config.LOGSTASH_URL, json=documento,
                                  timeout=config.REGISTRO_TIMEOUT)
        respuesta.raise_for_status()
    except requests.RequestException as e:
        log.warning("No se pudo registrar la consulta en ELK: %s", e)


def registrar(resultado, sesion_id=None):
    """Envía la consulta a Logstash en segundo plano si el registro está activo."""
    if not config.REGISTRO_ELASTIC:
        return
    documento = _documento(resultado, sesion_id)
    threading.Thread(target=_enviar, args=(documento,), daemon=True).start()
