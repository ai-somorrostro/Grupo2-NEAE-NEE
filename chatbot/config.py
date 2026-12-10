"""
config.py · Ajustes del chatbot en un solo sitio
================================================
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
 