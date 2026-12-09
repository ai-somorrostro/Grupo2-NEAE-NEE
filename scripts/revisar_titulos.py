"""
Revisión de títulos de los documentos (herramienta, no forma parte del flujo diario).

El título de cada documento sale del nombre del archivo (lo pone el 03). Muchos nombres no sirven
como título: capturas de pantalla, códigos de publicación, siglas sueltas, copias "(1)"...
Ese título va dentro del embedding ("title: ... | text: ...") y es lo que el RAG mostrará al citar.

Este script lista los documentos incluidos, marca los títulos sospechosos y propone uno:
  - el título que Docling detectó dentro del documento (data/interim/*.json), si lo hay
  - si no, el primer apartado de sus chunks

Salida: data/reports/titulos_revision.csv
    doc_id, documento, tipo_necesidad, titulo_actual, motivos, propuesta, titulo
La columna "titulo" se rellena a mano (solo en los que haga falta). Si ya existe
config/titulos.csv, se conservan los títulos que ya estén escritos ahí.

Uso:
    python scripts/revisar_titulos.py              # todos los documentos
    python scripts/revisar_titulos.py --sospechosos # solo los marcados
"""
import argparse
import json
import re
from pathlib import Path

import polars as pl

RAIZ = Path(__file__).resolve().parent.parent
INVENTARIO = RAIZ / "data" / "reports" / "inventario.csv"
CONVERSION = RAIZ / "data" / "reports" / "conversion.csv"
INTERIM = RAIZ / "data" / "interim"
CHUNKS = RAIZ / "data" / "clean" / "chunks_limpios.json"
TITULOS = RAIZ / "config" / "titulos.csv"
SALIDA = RAIZ / "data" / "reports" / "titulos_revision.csv"

MIN_PALABRAS = 3          # "TEA", "CIL", "PAS"... no dicen de qué trata el documento
MAX_PROPUESTA = 120       # caracteres; un "título" más largo suele ser un párrafo

EUSKERA = {"eta", "irakasle", "irakasleak", "ikasle", "ikasleak", "ikastetxe", "ikastetxeak",
           "gida", "gidaliburua", "hezkuntza", "berezi", "premia", "premiak", "inklusiboa",
           "eskola", "protokoloa", "protokolo", "familientzat", "laguntza", "plana"}

def palabras(t):
    """Palabras de verdad: separa también por _ y -, y no cuenta números ni letras sueltas."""
    return [w for w in re.split(r"[\W_]+", t) if len(w) > 1 and not w.isdigit()]


MOTIVOS = [  # (motivo, condición sobre el título)
    ("captura", lambda t: re.search(r"screenshot|captura|whatsapp|img[_-]?\d", t, re.I)),
    ("codigo", lambda t: re.search(r"[0-9a-f]{12,}|\d{6,}|^_|_c$|\bc$", t, re.I)),
    ("copia", lambda t: re.search(r"\(\d+\)|\bcopia\b|\bcopy\b|\bok\b|\bfinal\b", t, re.I)),
    ("guiones", lambda t: re.search(r"[_]|\w-\w.*-\w", t)),
    ("euskera", lambda t: EUSKERA & set(palabras(t.lower()))),
    ("poco_descriptivo", lambda t: len(palabras(t)) < MIN_PALABRAS),
]


def motivos_de(titulo):
    return ",".join(m for m, cond in MOTIVOS if cond(titulo))


def documentos():
    """Documentos incluidos y su título actual (igual que lo calcula el 03)."""
    return (pl.read_csv(INVENTARIO, infer_schema_length=0)
            .filter(pl.col("decision") == "incluir")
            .unique(subset="doc_id", keep="first", maintain_order=True)
            .select("doc_id", pl.col("ruta_limpia").alias("documento"), "tipo_necesidad")
            .with_columns(pl.col("documento").map_elements(lambda r: Path(r).stem,
                                                           return_dtype=pl.String)
                          .alias("titulo_actual")))


def titulos_docling():
    """doc_id -> primer texto que Docling marcó como título (o, si no hay, como encabezado)."""
    if not CONVERSION.exists():
        return {}
    propuestas = {}
    conv = pl.read_csv(CONVERSION, infer_schema_length=0).filter(pl.col("estado") != "error")
    for f in conv.iter_rows(named=True):
        ruta = INTERIM / f"{f['archivo_interim']}.json"
        if not ruta.exists():
            continue
        textos = json.loads(ruta.read_text(encoding="utf-8")).get("texts", [])
        for etiqueta in ("title", "section_header"):
            candidato = next((t["text"].strip() for t in textos
                              if t.get("label") == etiqueta and len(t.get("text", "").strip()) > 3),
                             None)
            if candidato:
                propuestas[f["doc_id"]] = candidato[:MAX_PROPUESTA]
                break
    return propuestas


def primeros_apartados():
    """doc_id -> primer apartado (secciones) de sus chunks limpios."""
    if not CHUNKS.exists():
        return {}
    apartados = {}
    for c in json.loads(CHUNKS.read_text(encoding="utf-8")):
        if c["doc_id"] not in apartados and c.get("secciones") and c.get("origen") == "documento":
            apartados[c["doc_id"]] = c["secciones"].split(" > ")[0][:MAX_PROPUESTA]
    return apartados


def ya_escritos():
    """Títulos que ya se rellenaron a mano en config/titulos.csv (no se pierden)."""
    if not TITULOS.exists():
        return {}
    t = pl.read_csv(TITULOS, infer_schema_length=0).drop_nulls("titulo")
    return dict(zip(t["doc_id"], t["titulo"]))


def main(solo_sospechosos=False):
    docling, apartados, escritos = titulos_docling(), primeros_apartados(), ya_escritos()
    df = documentos().with_columns(
        pl.col("titulo_actual").map_elements(motivos_de, return_dtype=pl.String).alias("motivos"),
        pl.col("doc_id").map_elements(lambda d: docling.get(d) or apartados.get(d) or "",
                                      return_dtype=pl.String).alias("propuesta"),
        pl.col("doc_id").map_elements(lambda d: escritos.get(d, ""),
                                      return_dtype=pl.String).alias("titulo"),
    ).sort(["motivos", "documento"], descending=[True, False])

    sospechosos = df.filter(pl.col("motivos") != "")
    salida = sospechosos if solo_sospechosos else df
    SALIDA.parent.mkdir(parents=True, exist_ok=True)
    salida.write_csv(SALIDA)

    print(f"{df.height} documentos · {sospechosos.height} con título sospechoso · "
          f"{len(escritos)} ya corregidos a mano")
    print(f"Con propuesta automática: {df.filter(pl.col('propuesta') != '').height} "
          f"(Docling: {len(docling)}, primer apartado: {len(apartados)})\n")
    conteo = (sospechosos.select(pl.col("motivos").str.split(",")).explode("motivos")
              .group_by("motivos").len().sort("len", descending=True))
    for m, n in conteo.iter_rows():
        print(f"  {m:<17} {n}")
    print()
    with pl.Config(tbl_rows=200, fmt_str_lengths=60, tbl_hide_dataframe_shape=True):
        print(sospechosos.select("titulo_actual", "motivos", "propuesta"))
    print(f"\n✓ {SALIDA.relative_to(RAIZ)}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Lista los títulos de documento que conviene corregir")
    p.add_argument("--sospechosos", action="store_true", help="guardar solo los marcados")
    main(p.parse_args().sospechosos)
