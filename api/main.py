"""
main.py · API de búsqueda del RAG NEAE (FastAPI).

Recibe la pregunta de un docente y devuelve los fragmentos que la responden y si hay
respuesta en el corpus (/buscar), o la respuesta completa del asistente (/preguntar).

Endpoints:
  GET  /salud         modelos cargados, Elasticsearch accesible y nº de chunks (sin clave)
  POST /buscar        pregunta -> fragmentos + hay_respuesta            (X-API-Key)
                      modo semantica / palabras_clave / hibrida y filtros
  GET  /necesidades   tipos de necesidad del índice y sus chunks         (X-API-Key)
  GET  /estadisticas  conteos por necesidad, tipo de documento o fuente  (X-API-Key)
                      (con desde/hasta: solo lo cargado en ese rango de fechas)
  GET  /evolucion     comparativa entre periodos: lo cargado por día,    (X-API-Key)
                      semana, mes o año, opcionalmente repartido por un campo
  POST /preguntar     el asistente completo: agente + LLM -> respuesta,  (X-API-Key)
                      fuentes y traza de las herramientas usadas
  GET  /docs          documentación interactiva (la genera FastAPI)

Límite de peticiones (api/limite.py): /preguntar 10 por usuario y minuto, el resto 120;
al pasarse, 429 con Retry-After. El usuario se identifica con la cabecera X-Usuario.

Arranque (en el clúster, con el venv activo, desde la raíz del repo):
  uvicorn main:crear_app --factory --app-dir api --host 0.0.0.0 --port 8000
"""
import logging
import secrets
from contextlib import asynccontextmanager
from datetime import date
from typing import Literal, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Security
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field

from config import cargar_config
from limite import LimitePeticiones, identificador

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
    modo: Literal["semantica", "palabras_clave", "hibrida"] = Field(
        "semantica", description="semantica (kNN), palabras_clave (BM25) o hibrida (las dos)")
    tipo_documento: Optional[str] = Field(None, pattern=r"^[a-z0-9_]{1,40}$",
                                          description="filtra por tipo: guia, protocolo, ficha...")
    organismo: Optional[str] = Field(None, pattern=r"^[a-z0-9_]{1,40}$",
                                     description="filtra por la fuente (organismo que la publica)")
    desde: Optional[date] = Field(None, description="cargados en el índice desde esta fecha")
    hasta: Optional[date] = Field(None, description="cargados en el índice hasta esta fecha")


class PreguntaAsistente(BaseModel):
    pregunta: str = Field(..., min_length=3, max_length=1000,
                          examples=["¿Cuántas guías hay sobre TDAH y qué pautas dan para el aula?"])
    tipo_necesidad: Optional[str] = Field(None, pattern=r"^[a-z0-9_]{1,40}$",
                                          description="limita la búsqueda a una necesidad")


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

    # Límite de peticiones (api/limite.py): por usuario (X-Usuario) y, además, global por clave+IP
    limites = {
        "preguntar": (LimitePeticiones(cfg.limite_preguntar),
                      LimitePeticiones(cfg.limite_preguntar * cfg.limite_global_factor)),
        "buscar": (LimitePeticiones(cfg.limite_buscar),
                   LimitePeticiones(cfg.limite_buscar * cfg.limite_global_factor)),
    }

    def limitar(tipo):
        def dependencia(request: Request, clave: Optional[str] = Security(cabecera)):
            ip = request.client.host if request.client else ""
            usuario = request.headers.get("X-Usuario")
            por_usuario, global_ = limites[tipo]
            for limite, quien in ((por_usuario, identificador(clave, ip, usuario)),
                                  (global_, identificador(clave, ip))):
                ok, espera = limite.permitir(quien)
                if not ok:
                    log.warning("Límite de peticiones superado en /%s (espera %s s)", tipo, espera)
                    raise HTTPException(status_code=429, headers={"Retry-After": str(espera)},
                                        detail=f"Demasiadas peticiones seguidas. Espera {espera} s "
                                               "y vuelve a intentarlo.")
        return dependencia

    def elastic_caido(e):
        log.exception("Error de Elasticsearch: %s", e)    # el detalle va al log, no al cliente
        return HTTPException(status_code=503, detail="El buscador no está disponible ahora mismo")

    def comprobar_rango(desde, hasta):
        if desde and hasta and desde > hasta:
            raise HTTPException(status_code=422, detail="'desde' no puede ser posterior a 'hasta'")

    def iso(fecha):
        return fecha.isoformat() if fecha else None

    @app.get("/salud")
    def salud():
        b = app.state.buscador
        try:
            chunks = b.documentos_en_indice()
        except Exception as e:
            raise elastic_caido(e)
        return {"estado": "ok", "indice": cfg.es_indice, "chunks": chunks,
                "reranker": cfg.reranker_modelo, "umbral": cfg.reranker_umbral}

    @app.post("/buscar", response_model=Resultado,
              dependencies=[Depends(comprobar_clave), Depends(limitar("buscar"))])
    def buscar(p: Pregunta):
        comprobar_rango(p.desde, p.hasta)
        try:
            return app.state.buscador.buscar(
                p.pregunta.strip(), p.k, p.tipo_necesidad, modo=p.modo,
                tipo_documento=p.tipo_documento, organismo=p.organismo,
                desde=iso(p.desde), hasta=iso(p.hasta))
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

    @app.get("/estadisticas", dependencies=[Depends(comprobar_clave), Depends(limitar("buscar"))])
    def estadisticas(
            campo: Literal["tipo_necesidad", "tipo_documento", "organismo", "publico",
                           "origen"] = "tipo_necesidad",
            tipo_necesidad: Optional[str] = Query(None, pattern=r"^[a-z0-9_]{1,40}$"),
            tipo_documento: Optional[str] = Query(None, pattern=r"^[a-z0-9_]{1,40}$"),
            organismo: Optional[str] = Query(None, pattern=r"^[a-z0-9_]{1,40}$"),
            desde: Optional[date] = Query(None, description="cargados desde esta fecha"),
            hasta: Optional[date] = Query(None, description="cargados hasta esta fecha")):
        """Agregación: fragmentos y documentos distintos por cada valor de `campo`."""
        comprobar_rango(desde, hasta)
        try:
            return app.state.buscador.estadisticas(campo, tipo_necesidad, tipo_documento,
                                                   organismo, iso(desde), iso(hasta))
        except Exception as e:
            raise elastic_caido(e)

    @app.get("/evolucion", dependencies=[Depends(comprobar_clave), Depends(limitar("buscar"))])
    def evolucion(
            intervalo: Literal["day", "week", "month", "year"] = "month",
            campo: Optional[Literal["tipo_necesidad", "tipo_documento", "organismo", "publico",
                                    "origen"]] = None,
            tipo_necesidad: Optional[str] = Query(None, pattern=r"^[a-z0-9_]{1,40}$"),
            tipo_documento: Optional[str] = Query(None, pattern=r"^[a-z0-9_]{1,40}$"),
            organismo: Optional[str] = Query(None, pattern=r"^[a-z0-9_]{1,40}$"),
            desde: Optional[date] = Query(None, description="cargados desde esta fecha"),
            hasta: Optional[date] = Query(None, description="cargados hasta esta fecha")):
        """
        Comparativa entre periodos (date_histogram sobre la fecha de carga en el índice):
        fragmentos y documentos distintos por periodo y, con `campo`, repartidos por él.
        """
        comprobar_rango(desde, hasta)
        try:
            return app.state.buscador.evolucion(intervalo, campo, tipo_necesidad, tipo_documento,
                                                organismo, iso(desde), iso(hasta))
        except Exception as e:
            raise elastic_caido(e)

    @app.post("/preguntar",
              dependencies=[Depends(comprobar_clave), Depends(limitar("preguntar"))])
    def preguntar(p: PreguntaAsistente):
        """
        El asistente completo. El agente (LLM local en Ollama) decide qué herramientas usar
        (búsqueda semántica, por palabras clave, con filtros o conteos), con un máximo de
        pasos; después redacta la respuesta citando las fuentes. Devuelve la respuesta, si
        se abstiene, las fuentes con sus puntuaciones y la traza de cada herramienta usada.
        """
        from asistente_api import responder_con_buscador
        try:
            r = responder_con_buscador(app.state.buscador, p.pregunta.strip(), p.tipo_necesidad)
        except Exception as e:
            if type(e).__module__.startswith(("elasticsearch", "elastic_transport")):
                raise elastic_caido(e)
            if type(e).__module__.startswith(("ollama", "httpx")):
                log.exception("Error del LLM: %s", e)
                raise HTTPException(status_code=503, detail="El modelo de lenguaje no responde")
            raise
        log.info("preguntar · %s pasos · abstencion=%s · bloqueada=%s · %.1f s · %s",
                 len(r["traza"]), r["abstencion"], r.get("bloqueada"), r["tiempo_s"],
                 [t["herramienta"] for t in r["traza"]])
        return r

    return app