"""
buscador.py · Las búsquedas del chatbot
VERSIÓN DE PRUEBA: busca con BM25 (palabras clave) en data/clean/chunks_limpios.json.
Cuando Alain conecte Elasticsearch, cambiará lo de dentro de estas funciones,
pero tienen que seguir recibiendo y devolviendo lo mismo (el "contrato"):
    cada resultado es un diccionario con:
    chunk_id, titulo_documento, documento, texto, puntuacion
"""
import json
import re
import unicodedata

from rank_bm25 import BM25Okapi

from chatbot import config


def normalizar(texto):
    """Minúsculas, sin tildes y solo palabras: 'Dislexia?' y 'dislexia' cuentan igual."""
    texto = unicodedata.normalize("NFD", texto.lower())
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn")   # quita tildes
    return re.findall(r"\w+", texto)


# Se hace UNA vez, al importar el archivo (son ~2.900 chunks, tarda un par de segundos)
with open(config.RUTA_CHUNKS, encoding="utf-8") as f:
    CHUNKS = json.load(f)
BM25 = BM25Okapi([normalizar(c["texto"]) for c in CHUNKS])


def buscar_palabras_clave(consulta, k=config.NUM_RESULTADOS):
    """Devuelve los k chunks que mejor coinciden por palabras con la consulta."""
    notas = BM25.get_scores(normalizar(consulta))
    mejores = sorted(range(len(CHUNKS)), key=lambda i: notas[i], reverse=True)[:k]
    return [
        {
            "chunk_id": CHUNKS[i]["chunk_id"],
            "titulo_documento": CHUNKS[i]["titulo_documento"],
            "documento": CHUNKS[i]["documento"],
            "texto": CHUNKS[i]["texto"],
            "puntuacion": round(float(notas[i]), 2),
        }
        for i in mejores
    ]