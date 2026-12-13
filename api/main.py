"""
main.py · API de búsqueda del RAG NEAE (FastAPI).

Recibe la pregunta de un docente y devuelve los fragmentos que la responden y si hay
respuesta en el corpus. NO genera la respuesta: eso lo hace el modelo de respuesta,
que recibe estos fragmentos.

Endpoints:
  GET  /salud         modelos cargados, Elasticsearch accesible y nº de chunks (sin clave)
  POST /buscar        pregunta -> fragmentos + hay_respuesta            (X-API-Key)
  GET  /necesidades   tipos de necesidad del índice y sus chunks         (X-API-Key)
  GET  /docs          documentación interactiva (la genera FastAPI)

Arranque (en el clúster, con el venv activo, desde la raíz del repo):
  uvicorn main:crear_app --factory --app-dir api --host 0.0.0.0 --port 8000
"""
import logging
import secrets
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Security
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field

from config import cargar_config

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("api")
# Menos ruido: cada petición a Elastic y cada /salud del healthcheck (cada 30 s) dejaban una línea
logging.getLogger("elastic_transport").setLevel(logging.WARNING)


class SinSalud(logging.Filter):
    """Quita del log de accesos las llamadas a /salud (las hace el healthcheck de Docker)."""
    def filter(self, registro):
        return "/salud" not in registro.getMessage()


logging.getLogger("uvicorn.access").addFilter(SinSalud())


# ---------------------------------------------------------------- modelos de datos
class Pregunta(BaseModel):
    pregunta: str = Field(..., min_length=3, max_length=1000,
                          examples=["¿Qué adaptaciones hay para un alumno con TDAH?"])
    k: int = Field(5, ge=1, le=20, description="cuántos fragmentos devolver")
    tipo_necesidad: Optional[str] = Field(None, pattern=r"^[a-z0-9_]{1,40}$",
                                          description="filtra por necesidad (ver /necesidades)")


class Fragmento(BaseModel):
    chunk_id: str
    doc_id: Optional[str] = None
    titulo_documento: Optional[str] = None
    url: Optional[str] = None
    tipo_necesidad: Optional[str] = None
    nombre_necesidad: Optional[str] = None
    tipo_documento: Optional[str] = None
    organismo: Optional[str] = None
    publico: Optional[str] = None
    sensible: Optional[str] = None
    secciones: Optional[str] = None
    paginas: Optional[list[int]] = None
    texto: Optional[str] = None
    texto_contexto: Optional[str] = None
    anterior: Optional[str] = None
    siguiente: Optional[str] = None
    puntuacion_vector: float
    puntuacion_reranker: float


class Resultado(BaseModel):
    hay_respuesta: bool
    puntuacion_max: Optional[float]
    umbral: float
    fragmentos: list[Fragmento]
    ms: dict[str, int]


# ---------------------------------------------------------------- aplicación
def crear_app(buscador=None, cfg=None):
    """buscador y cfg se pueden pasar ya hechos (pruebas); si no, se cargan al arrancar."""
    cfg = cfg or cargar_config()
    if not cfg.api_clave:
        raise RuntimeError("Falta API_CLAVE en el .env: la API no arranca sin clave")

    @asynccontextmanager
    async def ciclo(app):
        if buscador is not None:
            app.state.buscador = buscador
        else:
            from buscador import Buscador
            log.info("Cargando modelos y conectando con Elasticsearch...")
            app.state.buscador = Buscador.desde_config(cfg)
            log.info("Listo: índice %s", cfg.es_indice)
        yield

    app = FastAPI(title="API de búsqueda NEAE",
                  description="Recuperación de fragmentos para el chatbot NEAE "
                              "(pplx-embed-context + Elasticsearch + Qwen3-Reranker).",
                  version="1.0.0", lifespan=ciclo)
    if cfg.api_origenes:
        app.add_middleware(CORSMiddleware, allow_origins=list(cfg.api_origenes),
                           allow_methods=["GET", "POST"], allow_headers=["X-API-Key", "Content-Type"])

    cabecera = APIKeyHeader(name="X-API-Key", auto_error=False)

    def comprobar_clave(clave: Optional[str] = Security(cabecera)):
        if not clave or not secrets.compare_digest(clave, cfg.api_clave):
            raise HTTPException(status_code=401, detail="Falta la cabecera X-API-Key o no es válida")

    def elastic_caido(e):
        log.exception("Error de Elasticsearch: %s", e)    # el detalle va al log, no al cliente
        return HTTPException(status_code=503, detail="El buscador no está disponible ahora mismo")

    @app.get("/salud")
    def salud():
        b = app.state.buscador
        try:
            chunks = b.documentos_en_indice()
        except Exception as e:
            raise elastic_caido(e)
        return {"estado": "ok", "indice": cfg.es_indice, "chunks": chunks,
                "reranker": cfg.reranker_modelo, "umbral": cfg.reranker_umbral}

    @app.post("/buscar", response_model=Resultado, dependencies=[Depends(comprobar_clave)])
    def buscar(p: Pregunta):
        try:
            return app.state.buscador.buscar(p.pregunta.strip(), p.k, p.tipo_necesidad)
        except HTTPException:
            raise
        except Exception as e:
            if type(e).__module__.startswith(("elasticsearch", "elastic_transport")):
                raise elastic_caido(e)
            raise

    @app.get("/necesidades", dependencies=[Depends(comprobar_clave)])
    def necesidades():
        try:
            return app.state.buscador.necesidades()
        except Exception as e:
            raise elastic_caido(e)

    return app