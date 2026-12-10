"""
buscador.py · Las búsquedas del chatbot
=======================================
VERSIÓN DE PRUEBA: busca en data/clean/chunks_limpios.json, sin Elasticsearch.
  - buscar_palabras_clave: BM25 (cuenta palabras)
  - buscar_semantica:      embeddings pplx (entiende el significado y los sinónimos)
  - buscar_hibrida:        mezcla las dos con RRF
 
Cuando Alain conecte Elasticsearch, cambiará lo de dentro de estas funciones,
pero tienen que seguir recibiendo y devolviendo lo mismo (el "contrato"):
    cada resultado es un diccionario con:
    chunk_id, titulo_documento, documento, texto, texto_contexto, puntuacion
"""
import hashlib
import json
import re
import unicodedata
from pathlib import Path
 
import numpy as np
from rank_bm25 import BM25Okapi
 
from chatbot import config
 
# Palabras vacías: salen en todas las preguntas y no dicen de qué trata ("un", "con", "necesita"...)
PALABRAS_VACIAS = set("""
a al algo algun alguna alguno algunos ante como con cual cuales cuando de del desde donde
durante e el ella ellas ellos en entre era es esa ese eso esta este esto estos estas fue ha
han hay la las le les lo los mas me mi mis muy ni no nos o os para pero poco por porque que
quien se ser si sin sobre son su sus tambien te tiene tengo tienen todo todos tu un una unas
uno unos y ya yo puedo puede pueden debo debe hacer hago necesita necesito quiero alumno
alumna alumnos alumnas alumnado nino nina ninos ninas estudiante
""".split())
 
 
def normalizar(texto):
    """Minúsculas, sin tildes, solo palabras y sin palabras vacías."""
    texto = unicodedata.normalize("NFD", texto.lower())
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn")   # quita tildes
    return [p for p in re.findall(r"\w+", texto) if p not in PALABRAS_VACIAS]
 
 
# Se hace UNA vez, al importar el archivo (son ~2.900 chunks, tarda un par de segundos)
with open(config.RUTA_CHUNKS, encoding="utf-8") as f:
    CHUNKS = json.load(f)
BM25 = BM25Okapi([normalizar(c["texto"]) for c in CHUNKS])
 
 
def _resultado(i, nota):
    """El formato común de un resultado (el "contrato")."""
    c = CHUNKS[i]
    return {
        "chunk_id": c["chunk_id"],
        "titulo_documento": c["titulo_documento"],
        "documento": c["documento"],
        "texto": c["texto"],
        "texto_contexto": c["texto_contexto"],   # texto + títulos de sección: lo usa el reranker
        "puntuacion": round(float(nota), 4),
    }
 
 
# ------------------------------------------------------------------ 1. palabras clave
def buscar_palabras_clave(consulta, k=config.NUM_RESULTADOS):
    """Devuelve los k chunks que mejor coinciden por palabras con la consulta."""
    notas = BM25.get_scores(normalizar(consulta))
    mejores = np.argsort(notas)[::-1][:k]
    return [_resultado(i, notas[i]) for i in mejores]
 
 
# ------------------------------------------------------------------ 2. por significado
_embedding = None    # el modelo y los vectores se cargan la primera vez que se usan
_vectores = None
 
 
def _preparar_semantica():
    """Carga pplx y los vectores de todos los chunks (de la caché si ya se calcularon)."""
    global _embedding, _vectores
    if _embedding is not None:
        return
    from chatbot.modelos import Embedding        # aquí y no arriba: así BM25 funciona sin torch
 
    _embedding = Embedding()
    # La "huella" cambia si cambian los chunks: entonces se recalculan los vectores
    huella = hashlib.sha256(
        "".join(c["chunk_id"] + c["texto_contexto"] for c in CHUNKS).encode("utf-8")
    ).hexdigest()[:12]
    ruta = Path(config.RUTA_CACHE_VECTORES) / f"pplx_{huella}.npy"
    if ruta.exists():
        _vectores = np.load(ruta)
    else:
        print("Calculando los vectores de todos los chunks (solo la primera vez)...")
        _vectores = _embedding.codificar_chunks(CHUNKS)
        ruta.parent.mkdir(parents=True, exist_ok=True)
        np.save(ruta, _vectores)
 
 
def buscar_semantica(consulta, k=config.NUM_RESULTADOS):
    """Devuelve los k chunks con el significado más parecido (similitud del coseno, 0 a 1)."""
    _preparar_semantica()
    similitudes = _vectores @ _embedding.codificar_pregunta(consulta)
    mejores = np.argsort(similitudes)[::-1][:k]
    return [_resultado(i, similitudes[i]) for i in mejores]
 
 
# ------------------------------------------------------------------ 3. híbrida
def buscar_hibrida(consulta, k=config.NUM_RESULTADOS):
    """
    Junta BM25 y embeddings con RRF (Reciprocal Rank Fusion):
    cada chunk suma 1 / (60 + posición) en cada lista donde aparece.
    No mira las notas (que tienen escalas distintas), solo las posiciones.
    Elasticsearch tiene esto mismo ya hecho ("rrf"), así que Alain podrá usarlo.
    """
    listas = [buscar_palabras_clave(consulta, k=config.CANDIDATOS),
              buscar_semantica(consulta, k=config.CANDIDATOS)]
    puntos, por_id = {}, {}
    for lista in listas:
        for posicion, r in enumerate(lista, start=1):
            puntos[r["chunk_id"]] = puntos.get(r["chunk_id"], 0) + 1 / (60 + posicion)
            por_id[r["chunk_id"]] = r
    mejores = sorted(puntos, key=puntos.get, reverse=True)[:k]
    return [{**por_id[cid], "puntuacion": round(puntos[cid], 4)} for cid in mejores]
 