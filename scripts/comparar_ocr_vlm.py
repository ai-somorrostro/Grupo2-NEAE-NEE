"""
comparar_ocr_vlm.py · Preparación de datos NEAE
-----------------------------------------------
Convierte los mismos archivos de imagen por las dos rutas (OCR de Docling y
modelo de visión) para decidir cuál usar. No toca data/interim/ ni el inventario.

Entrada:  data/reports/inventario.csv  (archivos con ruta "ocr" o "vlm")
Salida:   data/interim/comparacion/<titulo>__<doc_id>.ocr.md / .vlm.md
          data/reports/comparacion_ocr_vlm.csv   (métricas por archivo y ruta)
          data/reports/comparacion_ocr_vlm.html  (imagen | OCR | VLM, lado a lado)

Uso:      python scripts/comparar_ocr_vlm.py
          python scripts/comparar_ocr_vlm.py --doc 46222db59e81   (solo uno o varios)
"""
from pathlib import Path
import argparse
import html
import importlib.util
import re
import time

import polars as pl

RAIZ = Path(__file__).resolve().parent.parent
SALIDA = RAIZ / "data" / "interim" / "comparacion"
INFORME_CSV = RAIZ / "data" / "reports" / "comparacion_ocr_vlm.csv"
INFORME_HTML = RAIZ / "data" / "reports" / "comparacion_ocr_vlm.html"

# Reutilizamos las funciones de 02_convertir.py (su nombre empieza por un número,
# así que no se puede importar con "import"; se carga desde su ruta)
_spec = importlib.util.spec_from_file_location("convertir", Path(__file__).parent / "02_convertir.py")
conv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(conv)


def palabras(texto):
    """Conjunto de palabras normalizadas (minúsculas, sin signos ni Markdown)."""
    return set(re.findall(r"[a-záéíóúüñ0-9]+", texto.lower()))


def imagen_original(fila):
    """Ruta de la imagen a mostrar en la comparación."""
    if fila["formato"] in {"jpg", "jpeg", "png"}:
        return conv.RAW / fila["ruta_original"]
    if fila["formato"] == "docx":
        return next(conv.IMAGENES.glob(f"{fila['doc_id']}.*"), None)
    return next(iter(sorted(conv.IMAGENES.glob(f"{fila['doc_id']}_p*.png"))), None)


def main(solo_ids):
    SALIDA.mkdir(parents=True, exist_ok=True)
    tabla = pl.read_csv(conv.INVENTARIO).filter(
        (pl.col("decision") == "incluir") & pl.col("ruta_conversion").is_in(["ocr", "vlm"]))
    if solo_ids:
        tabla = tabla.filter(pl.col("doc_id").is_in(solo_ids))
    print("Archivos a comparar:", tabla.height)

    conversores = conv.crear_conversores()
    filas_csv, bloques_html = [], []

    for n, fila in enumerate(tabla.iter_rows(named=True), start=1):
        nombre = conv.nombre_salida(fila)
        print(f"{n:>2}/{tabla.height} {fila['ruta_limpia']}")
        textos = {}
        for ruta in ("ocr", "vlm"):
            inicio = time.perf_counter()
            try:
                doc, md = conv.convertir(fila, ruta, conversores, SALIDA / f"{nombre}.vlm_bruto.md")
                (SALIDA / f"{nombre}.{ruta}.md").write_text(md, encoding="utf-8")
                metricas = conv.medir(doc, md, fila)
                error = None
            except Exception as e:
                md, metricas, error = "", {}, str(e)[:200]
                print(f"     ERROR en {ruta}:", error)
            textos[ruta] = md
            filas_csv.append({"doc_id": fila["doc_id"], "archivo": fila["ruta_limpia"],
                              "ruta": ruta, "palabras": metricas.get("palabras_docling"),
                              "titulos": metricas.get("titulos"),
                              "pct_raros": metricas.get("pct_raros"),
                              "segundos": round(time.perf_counter() - inicio, 1),
                              "error": error})

        # Palabras que lee una ruta y la otra no
        solo_vlm = sorted(palabras(textos["vlm"]) - palabras(textos["ocr"]))
        solo_ocr = sorted(palabras(textos["ocr"]) - palabras(textos["vlm"]))
        for f in filas_csv[-2:]:
            f["palabras_solo_en_esta_ruta"] = len(solo_vlm if f["ruta"] == "vlm" else solo_ocr)

        img = imagen_original(fila)
        img_html = (f'<img src="{img.resolve().as_uri()}">' if img else "<p>(sin imagen)</p>")
        bloques_html.append(f"""
<h2>{html.escape(fila['ruta_limpia'])}</h2>
<div class="fila">
  <div class="col">{img_html}</div>
  <div class="col"><h3>OCR (EasyOCR) · {len(textos['ocr'].split())} palabras</h3>
    <pre>{html.escape(textos['ocr'])}</pre>
    <p class="dif"><b>Solo en OCR ({len(solo_ocr)}):</b> {html.escape(', '.join(solo_ocr[:60]))}</p></div>
  <div class="col"><h3>VLM ({conv.MODELO_VLM}) · {len(textos['vlm'].split())} palabras</h3>
    <pre>{html.escape(textos['vlm'])}</pre>
    <p class="dif"><b>Solo en VLM ({len(solo_vlm)}):</b> {html.escape(', '.join(solo_vlm[:60]))}</p></div>
</div>""")

    pl.DataFrame(filas_csv, infer_schema_length=None).write_csv(INFORME_CSV)
    INFORME_HTML.write_text(f"""<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">
<title>Comparación OCR frente a VLM</title>
<style>
 body {{ font-family: system-ui, sans-serif; margin: 24px; color: #222; }}
 .fila {{ display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 16px; margin-bottom: 40px; }}
 .col img {{ max-width: 100%; border: 1px solid #ccc; }}
 pre {{ white-space: pre-wrap; background: #f6f6f6; padding: 12px; font-size: 13px; max-height: 600px; overflow: auto; }}
 .dif {{ font-size: 12px; color: #555; }}
 h2 {{ border-top: 2px solid #ddd; padding-top: 16px; font-size: 18px; }}
</style></head><body>
<h1>Comparación OCR frente a VLM · {tabla.height} archivos</h1>
<p>Izquierda: imagen original. Centro: OCR de Docling. Derecha: modelo de visión.
"Solo en…" = palabras que lee esa ruta y la otra no.</p>
{''.join(bloques_html)}
</body></html>""", encoding="utf-8")

    print("\nResumen por ruta:")
    print(pl.read_csv(INFORME_CSV).group_by("ruta").agg(
        pl.col("palabras").sum(), pl.col("pct_raros").mean().round(2),
        pl.col("segundos").sum(), pl.col("error").is_not_null().sum().alias("errores")))
    print("\nAbre en el navegador:", INFORME_HTML)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--doc", nargs="+", help="comparar solo estos doc_id")
    args = parser.parse_args()
    main(args.doc)
