"""
02d_traducir_euskera.py · Preparación de datos NEAE
------------------------------------------------
Traduce al castellano, con qwen3.5 en Ollama, documentos ya convertidos por el paso 02
que están en euskera. Se ejecuta entre el paso 02 y el 03.

  data/interim/<nombre>__<doc_id>.md     -> se guarda una copia como .eu.md (original)
                                          -> se sobrescribe con la traducción
  data/interim/<nombre>__<doc_id>.json   -> se rehace con Docling a partir del .md traducido
                                            (igual que la ruta vlm: sin números de página)

Después de traducir se aplican las correcciones de config/correcciones_traduccion.csv
(doc_id, buscar como expresión regular, reemplazar): fallos del modelo revisados a mano.

Uso:  python scripts/02d_traducir_euskera.py 6c25980887c6 b1349654583a
      python scripts/02d_traducir_euskera.py --solo-correcciones 6c25980887c6 b1349654583a
            (no vuelve a traducir: solo aplica las correcciones al .md y rehace el .json)
"""
from pathlib import Path
import argparse
import csv
import re
import sys
import time

import ollama
from docling.datamodel.base_models import InputFormat
from docling.document_converter import DocumentConverter

RAIZ = Path(__file__).resolve().parent.parent
INTERIM = RAIZ / "data" / "interim"
CORRECCIONES = RAIZ / "config" / "correcciones_traduccion.csv"
MODELO = "qwen3.5:9b"
MAX_CARACTERES = 2500          # tamaño de cada trozo que se manda al modelo

PROMPT = """Traduce al castellano este fragmento en Markdown de un documento educativo escrito en euskera.

Reglas:
- Traduce todo el texto, frase por frase. No resumas, no añadas ni inventes nada.
- Mantén exactamente el formato Markdown: títulos (#), listas (-), tablas (|) y saltos de línea.
- Lo que ya esté en castellano, déjalo igual.
- Mantén siglas, nombres propios, cifras y direcciones web tal cual. Si una sigla vasca tiene
  equivalente habitual en castellano, usa la castellana (por ejemplo AGN-H -> TDAH, LH -> FP).
- Responde solo con la traducción, sin explicaciones.

Fragmento:
"""


def trozos(markdown):
    """Junta bloques (separados por línea en blanco) hasta MAX_CARACTERES."""
    bloques = [b for b in re.split(r"\n\s*\n", markdown) if b.strip()]
    grupos, actual = [], []
    for b in bloques:
        if actual and len("\n\n".join(actual + [b])) > MAX_CARACTERES:
            grupos.append("\n\n".join(actual))
            actual = []
        actual.append(b)
    if actual:
        grupos.append("\n\n".join(actual))
    return grupos


def traducir(texto):
    r = ollama.chat(model=MODELO, think=False, options={"temperature": 0, "num_ctx": 8192},
                    messages=[{"role": "user", "content": PROMPT + texto}])
    salida = r["message"]["content"]
    salida = re.sub(r"<think>.*?</think>", "", salida, flags=re.DOTALL).strip()
    return re.sub(r"^```(?:markdown)?\s*|\s*```$", "", salida)


def corregir(texto, doc_id):
    """Aplica las correcciones revisadas a mano de config/correcciones_traduccion.csv."""
    if not CORRECCIONES.exists():
        return texto
    with open(CORRECCIONES, encoding="utf-8", newline="") as f:
        for fila in csv.DictReader(f):
            if fila["doc_id"] == doc_id:
                texto = re.sub(fila["buscar"], fila["reemplazar"], texto)
    return texto


def main(ids, solo_correcciones):
    conversor = DocumentConverter(allowed_formats=[InputFormat.MD])
    for doc_id in ids:
        md = next(INTERIM.glob(f"*__{doc_id}.md"))
        original = md.with_suffix(".eu.md")
        if not original.exists():
            original.write_text(md.read_text(encoding="utf-8"), encoding="utf-8")
        inicio = time.perf_counter()
        if solo_correcciones:
            print(f"{md.name}: solo correcciones", flush=True)
            traduccion = md.read_text(encoding="utf-8")
        else:
            partes = trozos(original.read_text(encoding="utf-8"))
            print(f"{md.name}: {len(partes)} trozos", flush=True)
            traducido = []
            for n, p in enumerate(partes, 1):
                traducido.append(traducir(p))
                print(f"   {n}/{len(partes)}", flush=True)
            traduccion = "\n\n".join(traducido)
        md.write_text(corregir(traduccion, doc_id), encoding="utf-8")
        doc = conversor.convert(str(md)).document
        doc.save_as_json(md.with_suffix(".json"))
        print(f"   hecho en {time.perf_counter() - inicio:.0f} s", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("doc_ids", nargs="+", help="doc_id de los documentos en euskera")
    parser.add_argument("--solo-correcciones", action="store_true",
                        help="no traducir de nuevo: solo aplicar config/correcciones_traduccion.csv")
    args = parser.parse_args()
    main(args.doc_ids, args.solo_correcciones)
