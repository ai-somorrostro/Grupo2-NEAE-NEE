"""
registro_elastic.py · Guarda cada consulta del chatbot en ELK
=============================================================
Envía un documento a Logstash (:8081) para que acabe en el data stream
neae-consultas-activo. Se hace en un hilo aparte para no bloquear ni romper
el chat si Logstash no está disponible.

Antes de enviarla se quitan los datos personales (nombres, emails, DNI, teléfonos...)
de la pregunta, la respuesta y las búsquedas: chatbot/anonimizar.py (riesgo R1).
"""
import logging
import threading
from datetime import datetime, timezone

import requests

from chatbot import config
from chatbot.anonimizar import anonimizar_consulta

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
    busquedas = list(resultado.get("busquedas") or [])
    pregunta, otros = anonimizar_consulta(
        resultado.get("pregunta"),
        [resultado.get("respuesta"), resultado.get("pregunta_entendida")] + busquedas)
    respuesta, entendida, busquedas = otros[0], otros[1], otros[2:]
    return {
        "@timestamp": datetime.now(timezone.utc).isoformat(),
        "pregunta": pregunta,
        "pregunta_entendida": entendida,
        "respuesta": respuesta,
        "abstencion": bool(resultado.get("abstencion")),
        "busquedas": busquedas,
        "tipo_necesidad": resultado.get("tipo_necesidad"),
        # herramientas que usó el agente, en orden (para ver en Kibana cómo busca)
        "herramientas": [p.get("herramienta") for p in resultado.get("traza") or []],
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
