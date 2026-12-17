"""
config.py · Configuración de la API (se lee del .env de la raíz del repo).

Variables:
  ES_URL, ES_CA_CERT, ES_INDICE   las mismas que usa el 06
  ES_API_KEY_API     API key de SOLO LECTURA para la API (si no está, usa ES_API_KEY, la del 06)
  API_CLAVE          clave que deben mandar los clientes en la cabecera X-API-Key (obligatoria)
  API_ORIGENES       orígenes permitidos para CORS, separados por comas (el dominio del frontend)
  RERANKER_MODELO    repo de Hugging Face del reranker (por defecto Qwen/Qwen3-Reranker-0.6B)
  RERANKER_UMBRAL    puntuación mínima del mejor fragmento para decir que hay respuesta (0.988)
  CANDIDATOS         cuántos fragmentos trae Elasticsearch antes del reranker (20)
  LIMITE_PREGUNTAR   peticiones a /preguntar por usuario y minuto (10; 0 = sin límite)
  LIMITE_BUSCAR      peticiones a /buscar, /estadisticas y /evolucion por usuario y minuto (120)
  LIMITE_GLOBAL_FACTOR  límite por clave+IP sumando todos los usuarios = factor × el anterior (5)
"""
import os
from dataclasses import dataclass
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent

try:
    from dotenv import load_dotenv
    load_dotenv(RAIZ / ".env")
except ImportError:
    pass


def _lista(valor):
    return [v.strip() for v in (valor or "").split(",") if v.strip()]


@dataclass(frozen=True)
class Config:
    es_nodos: tuple
    es_api_key: str
    es_ca_cert: str
    es_indice: str
    api_clave: str
    api_origenes: tuple
    reranker_modelo: str
    reranker_umbral: float
    candidatos: int
    limite_preguntar: int = 10
    limite_buscar: int = 120
    limite_global_factor: int = 5


def cargar_config():
    return Config(
        es_nodos=tuple(_lista(os.getenv("ES_URL", "http://localhost:9200"))),
        es_api_key=os.getenv("ES_API_KEY_API") or os.getenv("ES_API_KEY", ""),
        es_ca_cert=os.getenv("ES_CA_CERT", ""),
        es_indice=os.getenv("ES_INDICE", "neae-chunks"),
        api_clave=os.getenv("API_CLAVE", ""),
        api_origenes=tuple(_lista(os.getenv("API_ORIGENES", ""))),
        reranker_modelo=os.getenv("RERANKER_MODELO", "Qwen/Qwen3-Reranker-0.6B"),
        reranker_umbral=float(os.getenv("RERANKER_UMBRAL", "0.988")),
        candidatos=int(os.getenv("CANDIDATOS", "20")),
        limite_preguntar=int(os.getenv("LIMITE_PREGUNTAR", "10")),
        limite_buscar=int(os.getenv("LIMITE_BUSCAR", "120")),
        limite_global_factor=int(os.getenv("LIMITE_GLOBAL_FACTOR", "5")),
    )