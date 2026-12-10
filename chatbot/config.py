"""
config.py · Ajustes del chatbot en un solo sitio
Si queremos cambiar de modelo o de límite, se cambia aquí y no en el código.
"""

# --- Datos (versión de prueba: leemos los chunks del repo en vez de Elasticsearch)
RUTA_CHUNKS = "data/clean/chunks_limpios.json"

# --- Modelos (elegidos en los benchmarks)
MODELO_LLM = "qwen3.5:9b"                                  # nombre en Ollama (ollama list)
MODELO_EMBEDDING = "perplexity-ai/pplx-embed-context-v1-0.6b"
MODELO_RERANKER = "Qwen/Qwen3-Reranker-0.6B"

# --- Límites
NUM_RESULTADOS = 5      # cuántos fragmentos devuelve cada búsqueda
MAX_PASOS = 4           # cuántas búsquedas puede hacer el agente como máximo