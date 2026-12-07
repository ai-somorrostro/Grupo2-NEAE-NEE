"""Comprueba que las preguntas de abstención NO tienen respuesta en el corpus.

Para cada pregunta de benchmark/reranker/preguntas_abstencion.json busca sus
'terminos_ausentes' en data/clean/chunks_limpios.json. Si algún término aparece
en algún chunk, la pregunta no vale (sí hay respuesta) y se avisa.

Uso:  python benchmark/comprobar_abstencion.py
"""
import json
import re
import unicodedata
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CHUNKS = RAIZ / "data" / "clean" / "chunks_limpios.json"
PREGUNTAS = RAIZ / "benchmark" / "reranker" / "preguntas_abstencion.json"


def normalizar(texto):
    """Minúsculas y sin tildes, para que 'Convalidación' y 'convalidacion' cuenten igual."""
    texto = unicodedata.normalize("NFKD", texto.lower())
    return texto.encode("ascii", "ignore").decode()


chunks = json.loads(CHUNKS.read_text(encoding="utf-8"))
textos = [normalizar(c.get("texto") or "") for c in chunks]
preguntas = json.loads(PREGUNTAS.read_text(encoding="utf-8"))["preguntas"]

malas = 0
for p in preguntas:
    for termino in p["terminos_ausentes"]:
        patron = re.compile(r"\b" + re.escape(normalizar(termino)) + r"\b")
        n = sum(1 for t in textos if patron.search(t))
        if n > 0:
            malas += 1
            print(f"OJO  {p['id']}: '{termino}' sale en {n} chunks -> esta pregunta sí tiene respuesta")

print(f"\n{len(preguntas)} preguntas revisadas sobre {len(chunks)} chunks. Con problemas: {malas}")
