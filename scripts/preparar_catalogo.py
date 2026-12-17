"""
preparar_catalogo.py · Lista de documentos para revisar a mano sus etapas y su licencia
---------------------------------------------------------------------------------------
Crea o actualiza config/catalogo_documentos.csv con una fila por documento del dataset. No
decide nada: escribe pistas en las dos últimas columnas y deja el resto para una persona.

  etapas                 Infantil; Primaria; Secundaria; Bachillerato; Formación Profesional
                         separadas con ; («todas» si vale para todas). Vacío = sin determinar
  licencia, licencia_url la que dice el documento o su web. Vacío = sin determinar
  revisado_por           quién lo ha comprobado (obligatorio si se rellena algo)
  etapas_mencionadas     pista: etapas que se nombran en el texto. Nombrar Primaria no significa
                         que el documento sea para Primaria
  licencia_mencionada    pista: la frase del documento que habla de la licencia

Lo que ya está revisado se conserva. Los documentos que ya no están en el dataset también, por si
vuelven. Los cambios llegan a PostgreSQL en la siguiente ejecución del pipeline.

Uso:  python scripts/preparar_catalogo.py
"""
from pathlib import Path
import json
import re

import polars as pl

RAIZ = Path(__file__).resolve().parent.parent
LIMPIOS = RAIZ / "data" / "clean" / "chunks_limpios.json"
CHUNKS = RAIZ / "data" / "chunks" / "chunks.json"      # aquí siguen los créditos, que el 04 descarta
CATALOGO = RAIZ / "config" / "catalogo_documentos.csv"

REVISADAS = ["etapas", "licencia", "licencia_url", "revisado_por"]
COLUMNAS = ["documento", "titulo", *REVISADAS, "etapas_mencionadas", "licencia_mencionada"]
ETAPAS = {
    "Infantil": r"(?i)\beducaci[oó]n infantil\b|\betapa infantil\b|\bhaur hezkuntza",
    "Primaria": r"(?i)\bprimaria\b",
    "Secundaria": r"(?i)\bsecundaria\b|\bE\.?S\.?O\b",
    "Bachillerato": r"(?i)\bbachiller(?:ato)?\b",
    "Formación Profesional": r"(?i)\bformaci[oó]n profesional\b|\bciclos? formativos?\b|\bF\.?P\b",
}
LICENCIA = re.compile(r"(?i)creative\s+commons|\bCC[ -]BY|todos los derechos reservados|"
                      r"reconocimiento\s*[-–]\s*no\s*comercial|©|prohibida (?:la|su) reproducci[oó]n")


def pista_licencia(texto):
    m = LICENCIA.search(texto)
    if not m:
        return ""
    return " ".join(texto[max(0, m.start() - 60):m.end() + 100].split())


def preparar(limpios, chunks, anterior):
    """Filas del catálogo. `anterior` es {documento: fila} con lo que ya había."""
    completo = {}
    for c in chunks:
        completo.setdefault(c["doc_id"], []).append(c["texto"] or "")
    documentos = {}
    for c in limpios:
        d = documentos.setdefault(c["doc_id"], {"documento": c["documento"],
                                                "titulo": c["titulo_documento"] or "", "texto": []})
        d["texto"].append(c["texto"])
    filas = dict(anterior)
    for doc_id, d in documentos.items():
        texto = "\n".join(d["texto"])
        previa = anterior.get(d["documento"], {})
        filas[d["documento"]] = {
            "documento": d["documento"], "titulo": d["titulo"],
            **{c: previa.get(c) or "" for c in REVISADAS},
            "etapas_mencionadas": "; ".join(e for e, r in ETAPAS.items() if re.search(r, texto)),
            "licencia_mencionada": pista_licencia("\n".join(completo.get(doc_id, d["texto"]))),
        }
    return [filas[k] for k in sorted(filas)]


def main():
    anterior = {}
    if CATALOGO.exists():
        anterior = {f["documento"]: f for f in pl.read_csv(CATALOGO, infer_schema=False).to_dicts()}
    filas = preparar(json.loads(LIMPIOS.read_text(encoding="utf-8")),
                     json.loads(CHUNKS.read_text(encoding="utf-8")), anterior)
    pl.DataFrame(filas, schema={c: pl.String for c in COLUMNAS}).write_csv(CATALOGO)
    print(f"{CATALOGO.name}: {len(filas)} documentos ({len(filas) - len(anterior)} nuevos)\n"
          f"  con alguna etapa mencionada: {sum(bool(f['etapas_mencionadas']) for f in filas)}\n"
          f"  con alguna pista de licencia: {sum(bool(f['licencia_mencionada']) for f in filas)}\n"
          f"  revisados: {sum(bool(f['revisado_por']) for f in filas)}")


if __name__ == "__main__":
    main()
