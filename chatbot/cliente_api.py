"""
cliente_api.py · Habla con la API de búsqueda del proyecto (FastAPI).
================================================
La API recibe la pregunta, busca en Elasticsearch con pplx, reordena con el
reranker y devuelve los fragmentos y si hay respuesta. El chatbot solo redacta
la respuesta final a partir de esos fragmentos.
"""
import requests

from chatbot import config


class ErrorAPI(RuntimeError):
    """La API no está disponible o ha respondido con error."""


def _mapear(f):
    """Pasa un fragmento de la API al formato que ya usa el chatbot."""
    return {
        "chunk_id": f.get("chunk_id"),
        "doc_id": f.get("doc_id"),
        "titulo_documento": f.get("titulo_documento") or "",
        "documento": f.get("url") or f.get("doc_id") or f.get("titulo_documento") or "",
        "texto": f.get("texto") or "",
        "texto_contexto": f.get("texto_contexto") or f.get("texto") or "",
        "tipo_necesidad": f.get("tipo_necesidad"),
        "puntuacion_vector": f.get("puntuacion_vector"),
        "puntuacion_reranker": f.get("puntuacion_reranker"),
    }


def salud(timeout=5):
    """Comprueba que la API responde (este endpoint no pide clave)."""
    try:
        r = requests.get(f"{config.API_URL}/salud", timeout=timeout)
        r.raise_for_status()
        return r.json()
    except requests.RequestException as e:
        raise ErrorAPI(f"No puedo conectar con la API en {config.API_URL}: {e}") from e


def necesidades(timeout=5):
    """Lista de necesidades que hay en el índice: [{tipo_necesidad, nombre, chunks}, ...]."""
    if not config.API_CLAVE:
        raise ErrorAPI("Falta API_CLAVE en el .env: la API rechazaría la petición")
    try:
        r = requests.get(f"{config.API_URL}/necesidades",
                         headers={"X-API-Key": config.API_CLAVE}, timeout=timeout)
        r.raise_for_status()
        return r.json()
    except requests.RequestException as e:
        raise ErrorAPI(f"No puedo pedir la lista de necesidades a la API: {e}") from e


def buscar(pregunta, k=5, tipo_necesidad=None):
    """Pregunta a la API y devuelve hay_respuesta, puntuacion_max, umbral, fragmentos y ms."""
    if not config.API_CLAVE:
        raise ErrorAPI("Falta API_CLAVE en el .env: la API rechazaría la petición")
    cuerpo = {"pregunta": pregunta, "k": k}
    if tipo_necesidad:
        cuerpo["tipo_necesidad"] = tipo_necesidad
    try:
        r = requests.post(f"{config.API_URL}/buscar", json=cuerpo,
                          headers={"X-API-Key": config.API_CLAVE},
                          timeout=config.API_TIMEOUT)
    except requests.RequestException as e:
        raise ErrorAPI(f"Fallo al llamar a la API: {e}") from e

    if r.status_code == 401:
        raise ErrorAPI("La API ha rechazado la clave (revisa API_CLAVE en el .env)")
    if r.status_code != 200:
        raise ErrorAPI(f"La API devolvió {r.status_code}: {r.text[:200]}")

    datos = r.json()
    return {
        "hay_respuesta": bool(datos.get("hay_respuesta")),
        "puntuacion_max": datos.get("puntuacion_max"),
        "umbral": datos.get("umbral"),
        "fragmentos": [_mapear(f) for f in datos.get("fragmentos", [])],
        "ms": datos.get("ms", {}),
    }
