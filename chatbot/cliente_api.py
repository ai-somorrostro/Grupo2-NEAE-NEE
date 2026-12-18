"""
cliente_api.py · Habla con la API de búsqueda del proyecto (FastAPI).
================================================
La API recibe la pregunta, busca en Elasticsearch con pplx, reordena con el
reranker y devuelve los fragmentos y si hay respuesta. El chatbot solo redacta
la respuesta final a partir de esos fragmentos.
"""
import contextvars

import requests

from chatbot import config

# Identificador anónimo del docente (el sesion_id del frontend). Se manda en la cabecera
# X-Usuario para que la API aplique el límite de peticiones a cada docente por separado.
USUARIO = contextvars.ContextVar("usuario_api", default=None)


def _cabeceras():
    cabeceras = {"X-API-Key": config.API_CLAVE}
    if USUARIO.get():
        cabeceras["X-Usuario"] = USUARIO.get()
    return cabeceras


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


def buscar(pregunta, k=5, tipo_necesidad=None, modo="semantica", tipo_documento=None,
           organismo=None, desde=None, hasta=None):
    """Pregunta a la API y devuelve hay_respuesta, puntuacion_max, umbral, fragmentos y ms.
    modo: semantica (kNN), palabras_clave (BM25) o hibrida. Filtros opcionales
    (desde/hasta: fecha de carga en el índice, AAAA-MM-DD)."""
    if not config.API_CLAVE:
        raise ErrorAPI("Falta API_CLAVE en el .env: la API rechazaría la petición")
    cuerpo = {"pregunta": pregunta, "k": k, "modo": modo}
    for campo, valor in (("tipo_necesidad", tipo_necesidad), ("tipo_documento", tipo_documento),
                         ("organismo", organismo), ("desde", desde), ("hasta", hasta)):
        if valor:
            cuerpo[campo] = valor
    try:
        r = requests.post(f"{config.API_URL}/buscar", json=cuerpo, headers=_cabeceras(),
                          timeout=config.API_TIMEOUT)
    except requests.RequestException as e:
        raise ErrorAPI(f"Fallo al llamar a la API: {e}") from e

    if r.status_code == 401:
        raise ErrorAPI("La API ha rechazado la clave (revisa API_CLAVE en el .env)")
    if r.status_code == 429:
        raise ErrorAPI("Has hecho muchas preguntas seguidas: espera un minuto")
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


def _get(ruta, parametros):
    """GET a la API con la clave; devuelve el JSON o lanza ErrorAPI."""
    try:
        r = requests.get(f"{config.API_URL}{ruta}", params=parametros,
                         headers=_cabeceras(), timeout=config.API_TIMEOUT)
    except requests.RequestException as e:
        raise ErrorAPI(f"Fallo al llamar a la API: {e}") from e
    if r.status_code != 200:
        raise ErrorAPI(f"La API devolvió {r.status_code}: {r.text[:200]}")
    return r.json()


def _sin_vacios(**parametros):
    return {k: v for k, v in parametros.items() if v}


def estadisticas(campo="tipo_necesidad", tipo_necesidad=None, tipo_documento=None,
                 organismo=None, desde=None, hasta=None):
    """Conteos del índice por campo (GET /estadisticas)."""
    return _get("/estadisticas", _sin_vacios(
        campo=campo, tipo_necesidad=tipo_necesidad, tipo_documento=tipo_documento,
        organismo=organismo, desde=desde, hasta=hasta))


def evolucion(intervalo="month", campo=None, tipo_necesidad=None, tipo_documento=None,
              organismo=None, desde=None, hasta=None):
    """Comparativa entre periodos: lo cargado por día/semana/mes/año (GET /evolucion)."""
    return _get("/evolucion", _sin_vacios(
        intervalo=intervalo, campo=campo, tipo_necesidad=tipo_necesidad,
        tipo_documento=tipo_documento, organismo=organismo, desde=desde, hasta=hasta))


class MotorAPI:
    """Lo que necesita el agente (chatbot/agente.py) para buscar, usando la API por HTTP."""

    def buscar(self, consulta, k=5, tipo_necesidad=None, modo="semantica",
               tipo_documento=None, organismo=None, desde=None, hasta=None):
        return buscar(consulta, k, tipo_necesidad, modo, tipo_documento, organismo, desde, hasta)

    def estadisticas(self, campo, tipo_necesidad=None, tipo_documento=None, organismo=None,
                     desde=None, hasta=None):
        return estadisticas(campo, tipo_necesidad, tipo_documento, organismo, desde, hasta)

    def evolucion(self, intervalo="month", campo=None, tipo_necesidad=None, tipo_documento=None,
                  organismo=None, desde=None, hasta=None):
        return evolucion(intervalo, campo, tipo_necesidad, tipo_documento, organismo, desde, hasta)
