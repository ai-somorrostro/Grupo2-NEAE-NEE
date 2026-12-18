"""
documentos.py · Los documentos del dataset, tal como se guardan en PostgreSQL
-----------------------------------------------------------------------------
Lo usan el productor (para saber qué ha cambiado) y el consumidor (para guardarlo). Así los dos
calculan el mismo checksum: si cada uno tuviera su fórmula, el consumidor rechazaría los eventos.

Junta dos archivos:
  data/clean/chunks_limpios.json       los chunks de cada documento, con sus etiquetas
  config/catalogo_documentos.csv       etapas y licencia, revisadas por una persona

El checksum cubre TODO lo que se guarda (texto, título, url, ruta, etiquetas, etapas y licencia):
si cambia cualquiera de esos datos, el documento se vuelve a publicar.
"""
import hashlib
import json
from pathlib import Path

import polars as pl

RAIZ = Path(__file__).resolve().parent.parent
LIMPIOS = RAIZ / "data" / "clean" / "chunks_limpios.json"
CATALOGO = RAIZ / "config" / "catalogo_documentos.csv"

ETAPAS = ["Infantil", "Primaria", "Secundaria", "Bachillerato", "Formación Profesional"]
SIN_LICENCIA = "Sin determinar"

META = ["documento", "titulo_documento", "url", "tipo_necesidad", "nombre_necesidad",
        "tipo_documento", "organismo", "publico", "sensible"]


def leer_catalogo(ruta=CATALOGO):
    """
    {ruta del documento: {"etapas": [...], "licencia": ..., "licencia_url": ...}}.
    En etapas se separan con ; y vale «todas». Lanza ValueError si hay algo mal escrito: es mejor
    parar que guardar una etapa inventada.
    """
    filas = pl.read_csv(ruta, infer_schema=False).to_dicts()
    catalogo, problemas = {}, []
    for n, f in enumerate(filas, start=2):                    # la línea 1 es la cabecera
        f = {k: (v or "").strip() for k, v in f.items()}
        etapas = [e.strip() for e in f["etapas"].split(";") if e.strip()]
        if [e.lower() for e in etapas] == ["todas"]:
            etapas = list(ETAPAS)
        desconocidas = [e for e in etapas if e not in ETAPAS]
        if desconocidas:
            problemas.append(f"línea {n}: etapas desconocidas {desconocidas}")
        if (etapas or f["licencia"]) and not f["revisado_por"]:
            problemas.append(f"línea {n}: falta revisado_por")
        if f["documento"] in catalogo:
            problemas.append(f"línea {n}: documento repetido")
        catalogo[f["documento"]] = {
            "etapas": [e for e in ETAPAS if e in etapas],     # siempre en el mismo orden
            "licencia": f["licencia"] or SIN_LICENCIA, "licencia_url": f["licencia_url"] or None}
    if problemas:
        raise ValueError(f"{Path(ruta).name}: " + "; ".join(problemas[:5]))
    return catalogo


def _checksum(doc, chunk_ids):
    contenido = {k: doc[k] for k in (*META, "texto", "etapas", "licencia", "licencia_url")}
    contenido["chunks"] = chunk_ids
    return hashlib.sha256(json.dumps(contenido, ensure_ascii=False, sort_keys=True)
                          .encode("utf-8")).hexdigest()


def cargar_documentos(limpios=LIMPIOS, catalogo=CATALOGO):
    """{doc_id: documento}, con su texto completo en orden, sus estadísticas y su checksum."""
    with open(limpios, encoding="utf-8") as f:
        chunks = pl.DataFrame(json.load(f), infer_schema_length=None)
    for col in META:                                          # datasets antiguos sin alguna columna
        if col not in chunks.columns:
            chunks = chunks.with_columns(pl.lit(None, dtype=pl.String).alias(col))
    docs = (chunks.with_row_index("_orden")
            .with_columns(pl.col("texto").str.count_matches(r"\w+").alias("_palabras"),
                          pl.col("paginas").list.max().alias("_pagina_max"))
            .sort("_orden")
            .group_by("doc_id", maintain_order=True)
            .agg(pl.col("texto").str.join("\n\n").alias("texto"),
                 pl.len().alias("n_chunks"),
                 pl.col("_palabras").sum().alias("n_palabras"),
                 pl.col("_pagina_max").max().alias("pagina_max"),
                 pl.col("chunk_id").alias("_chunk_ids"),
                 *[pl.col(c).first() for c in META]))
    revisado = leer_catalogo(catalogo)
    sin_revisar = {"etapas": [], "licencia": SIN_LICENCIA, "licencia_url": None}
    resultado = {}
    for d in docs.to_dicts():
        chunk_ids = d.pop("_chunk_ids")
        d |= revisado.get(d["documento"], sin_revisar)
        d["checksum"] = _checksum(d, chunk_ids)
        resultado[d["doc_id"]] = d
    return resultado
