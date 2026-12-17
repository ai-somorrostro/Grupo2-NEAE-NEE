"""
config.py · Ajustes del chatbot en un solo sitio
================================================
Si queremos cambiar de modelo o de límite, se cambia aquí y no en el código.
"""
import os
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:
    pass


def _bool(nombre, por_defecto=False):
    """Lee una variable de entorno booleana (1/true/sí/yes/on)."""
    valor = os.getenv(nombre)
    if valor is None:
        return por_defecto
    return valor.strip().lower() in ("1", "true", "si", "sí", "yes", "on")


# --- Datos (modo local: leemos los chunks del repo en vez de Elasticsearch)
RUTA_CHUNKS = "data/clean/chunks_limpios.json"

# --- Modelos (elegidos en los benchmarks)
MODELO_LLM = "qwen3.5:9b"                                  # nombre en Ollama (ollama list)
MODELO_EMBEDDING = "perplexity-ai/pplx-embed-context-v1-0.6b"
MODELO_RERANKER = "Qwen/Qwen3-Reranker-0.6B"

# --- Límites
NUM_RESULTADOS = 5      # cuántos fragmentos devuelve cada búsqueda
MAX_PASOS = 4           # cuántas veces puede el agente pedir herramientas al LLM como máximo
AGENTE = _bool("AGENTE", True)   # el LLM elige cómo buscar (chatbot/agente.py); False = búsqueda fija

# --- Generación de la respuesta
MAX_CARACTERES_CONTEXTO = 12000   # tope de texto que le pasamos al LLM (~3.000 tokens)
VENTANA_LLM = 8192                # num_ctx de Ollama: con esto el modelo cabe entero en la GPU
TEMPERATURA = 0                   # 0 = misma pregunta, misma respuesta (más estable)

# --- Búsqueda híbrida y reranker (paso 4)
CANDIDATOS = 30                 # cuántos fragmentos traemos antes de que el reranker elija los mejores
RUTA_CACHE_VECTORES = "data/cache"   # aquí se guardan los vectores de los chunks (no se sube a git)
UMBRAL_RESPONDER = 0.95         # si el MEJOR fragmento saca menos que esto -> "no lo sé"
                                # (0.988 del benchmark era demasiado estricto en uso real;
                                #  recalibrar con: python -m pruebas.calibrar_umbral)
UMBRAL_FRAGMENTO = 0.5          # fragmentos por debajo de esto no se le pasan al LLM

# --- API de búsqueda (capa de recuperación) y fallback local
USAR_API = _bool("USAR_API", True)                          # la búsqueda la hace la API (Elasticsearch)
USAR_FALLBACK_LOCAL = _bool("USAR_FALLBACK_LOCAL", False)  # si la API falla, buscar en local
API_URL = os.getenv("API_URL", "http://localhost:8000").rstrip("/")
API_CLAVE = os.getenv("API_CLAVE", "")
API_TIMEOUT = float(os.getenv("API_TIMEOUT", "60"))

# --- 2ª oportunidad: si la primera búsqueda no llega al umbral, reformular y reintentar
MULTICONSULTA = _bool("MULTICONSULTA", True)                # activa el reintento con reformulaciones
REINTENTO_MIN = float(os.getenv("REINTENTO_MIN", "0.80"))   # solo si la nota está cerca del umbral

# --- Registro de consultas en ELK (Logstash -> data stream neae-consultas-activo)
REGISTRO_ELASTIC = _bool("REGISTRO_ELASTIC", False)
LOGSTASH_URL = os.getenv("LOGSTASH_URL", "http://192.168.136.213:8081")
REGISTRO_TIMEOUT = float(os.getenv("REGISTRO_TIMEOUT", "3"))

# --- Casos de aula del profesorado (botón «Compartir un caso de aula»)
USAR_AGENTE_CASOS = _bool("USAR_AGENTE_CASOS", True)   # True = chat (agente_casos.py); False = formulario
MAX_PREGUNTAS_CASO = 8          # preguntas del agente antes de pasar a rellenar a mano
KAFKA_BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP", "localhost:9092")
TOPIC_CASOS = "casos_uso"       # el mismo topic que los casos simulados (casos_uso/)
LOGSTASH_CASOS_URL = os.getenv("LOGSTASH_CASOS_URL", "http://192.168.136.213:8080")
