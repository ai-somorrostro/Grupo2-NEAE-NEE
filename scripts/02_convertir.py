"""
02_convertir.py · Preparación de datos NEAE
--------------------------------------------
Convierte con Docling los archivos que el inventario marca como "incluir".
No trocea: solo convierte y guarda.

Entrada:  data/reports/inventario.csv   (paso 01)
          data/raw/                     (archivos originales)
          config/forzar_ocr.csv         (doc_id que se pasan por OCR aunque tengan texto)
Salida:   data/interim/<doc_id>.json    (documento Docling, lo lee el paso 03)
          data/interim/<doc_id>.md      (Markdown para revisar a mano)
          data/reports/conversion.csv   (métricas de calidad por documento)

Rutas de conversión (columna ruta_conversion del inventario):
  normal           PDF o Word con texto     -> Docling sin OCR
  ocr              PDF sin texto o imagen   -> Docling con OCR en español, página completa
  ocr_imagen_docx  Word que solo tiene una imagen -> se extrae la imagen y se pasa por OCR

Uso:      python scripts/02_convertir.py              (solo lo que falta por convertir)
          python scripts/02_convertir.py --todo       (reconvierte todo)
          python scripts/02_convertir.py --doc 7d7b58567294  (solo uno o varios doc_id)
"""
from pathlib import Path
import argparse
import time
import zipfile

import polars as pl
from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import EasyOcrOptions, PdfPipelineOptions
from docling.document_converter import (
    DocumentConverter,
    ImageFormatOption,
    PdfFormatOption,
    WordFormatOption,
)

RAIZ = Path(__file__).resolve().parent.parent
RAW = RAIZ / "data" / "raw"
INTERIM = RAIZ / "data" / "interim"
INVENTARIO = RAIZ / "data" / "reports" / "inventario.csv"
FORZAR_OCR = RAIZ / "config" / "forzar_ocr.csv"
INFORME = RAIZ / "data" / "reports" / "conversion.csv"

# Umbrales para marcar una conversión como "revisar"
MIN_RATIO_PALABRAS = 0.5      # Docling saca menos de la mitad de palabras que el inventario
MAX_PCT_RAROS = 2.0           # más de un 2 % de caracteres raros
MIN_PAGINAS_CON_TITULOS = 5   # un documento de 5 páginas o más debería tener títulos

ETIQUETAS_TITULO = {"title", "section_header"}


# ----------------------------------------------------------------- conversores
def crear_conversores():
    """Dos conversores: uno sin OCR y otro con OCR en español de página completa."""
    sin_ocr = PdfPipelineOptions()
    sin_ocr.do_ocr = False
    sin_ocr.do_table_structure = True

    con_ocr = PdfPipelineOptions()
    con_ocr.do_ocr = True
    con_ocr.do_table_structure = True
    # force_full_page_ocr: lee TODA la página como imagen, también las zonas que ya
    # tienen texto (así no se pierden títulos que son imagen, como en el mapa de AACC)
    con_ocr.ocr_options = EasyOcrOptions(lang=["es"], force_full_page_ocr=True)

    normal = DocumentConverter(
        allowed_formats=[InputFormat.PDF, InputFormat.DOCX, InputFormat.IMAGE],
        format_options={
            InputFormat.PDF: PdfFormatOption(pipeline_options=sin_ocr),
            InputFormat.IMAGE: ImageFormatOption(pipeline_options=sin_ocr),
            InputFormat.DOCX: WordFormatOption(),
        },
    )
    ocr = DocumentConverter(
        allowed_formats=[InputFormat.PDF, InputFormat.IMAGE],
        format_options={
            InputFormat.PDF: PdfFormatOption(pipeline_options=con_ocr),
            InputFormat.IMAGE: ImageFormatOption(pipeline_options=con_ocr),
        },
    )
    return normal, ocr


# ----------------------------------------------------------------- utilidades
def cargar_forzar_ocr():
    if not FORZAR_OCR.exists():
        return {}
    tabla = pl.read_csv(FORZAR_OCR, infer_schema_length=0)
    return {f["doc_id"]: f.get("motivo") for f in tabla.to_dicts() if f["doc_id"]}


def extraer_imagen_docx(ruta_docx, doc_id):
    """Saca la imagen más grande de un Word y la guarda en interim/ para pasarla por OCR."""
    with zipfile.ZipFile(ruta_docx) as z:
        imagenes = [i for i in z.infolist() if i.filename.startswith("word/media/")]
        if not imagenes:
            raise ValueError("el Word no contiene imágenes")
        mayor = max(imagenes, key=lambda i: i.file_size)
        destino = INTERIM / "imagenes_docx" / (doc_id + Path(mayor.filename).suffix)
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(z.read(mayor.filename))
    return destino


def pct_caracteres_raros(texto):
    """% de caracteres que no son letras, números, puntuación habitual ni espacios."""
    if not texto:
        return 0.0
    habituales = set(".,;:¿?¡!()[]{}\"'«»-–—_/\\%&+=*#|<>@€$ºª·•…\n\t ")
    raros = sum(1 for c in texto
                if c == "�" or not (c.isalnum() or c in habituales))
    return round(100 * raros / len(texto), 2)


def medir(doc, markdown, fila):
    """Métricas de calidad de un documento convertido."""
    palabras = len(markdown.split())
    titulos = sum(1 for item in doc.texts if item.label.value in ETIQUETAS_TITULO)
    tablas = len(doc.tables)
    raros = pct_caracteres_raros(markdown)

    motivos = []
    if palabras == 0:
        motivos.append("sin texto")
    palabras_inv = fila["palabras"] or 0
    if palabras_inv > 0 and palabras < MIN_RATIO_PALABRAS * palabras_inv:
        motivos.append(f"pocas palabras ({palabras} de {palabras_inv})")
    if raros > MAX_PCT_RAROS:
        motivos.append(f"{raros}% caracteres raros")
    if (fila["paginas"] or 0) >= MIN_PAGINAS_CON_TITULOS and titulos == 0:
        motivos.append("sin títulos")

    return {
        "palabras_docling": palabras,
        "titulos": titulos,
        "tablas": tablas,
        "pct_raros": raros,
        "estado": "revisar" if motivos else "ok",
        "motivo": "; ".join(motivos) or None,
    }


# ----------------------------------------------------------------- main
def main(todo, solo_ids):
    INTERIM.mkdir(parents=True, exist_ok=True)
    inventario = pl.read_csv(INVENTARIO).filter(pl.col("decision") == "incluir")
    if solo_ids:
        inventario = inventario.filter(pl.col("doc_id").is_in(solo_ids))
    forzar = cargar_forzar_ocr()
    print("Documentos a convertir:", inventario.height,
          "| forzados a OCR:", len(forzar))

    normal, ocr = crear_conversores()
    resultados = []

    for n, fila in enumerate(inventario.iter_rows(named=True), start=1):
        doc_id = fila["doc_id"]
        salida_json = INTERIM / f"{doc_id}.json"
        salida_md = INTERIM / f"{doc_id}.md"
        ruta = fila["ruta_conversion"]
        if doc_id in forzar and ruta == "normal":
            ruta = "ocr"

        base = {"doc_id": doc_id, "ruta_limpia": fila["ruta_limpia"],
                "ruta_conversion": ruta, "forzado_ocr": doc_id in forzar,
                "revisar_manual": fila["revisar_manual"]}

        if salida_json.exists() and not todo and not solo_ids:
            print(f"{n:>3}/{inventario.height} ya convertido · {fila['ruta_limpia']}")
            continue

        print(f"{n:>3}/{inventario.height} [{ruta}] {fila['ruta_limpia']}")
        inicio = time.perf_counter()
        try:
            origen = RAW / fila["ruta_original"]
            if ruta == "ocr_imagen_docx":
                origen = extraer_imagen_docx(origen, doc_id)
                conversor = ocr
            elif ruta == "ocr":
                conversor = ocr
            else:
                conversor = normal

            doc = conversor.convert(str(origen)).document
            markdown = doc.export_to_markdown()
            doc.save_as_json(salida_json)
            salida_md.write_text(markdown, encoding="utf-8")

            resultados.append({**base, **medir(doc, markdown, fila),
                               "segundos": round(time.perf_counter() - inicio, 1)})
        except Exception as e:                       # un archivo roto no para el resto
            print("     ERROR:", e)
            resultados.append({**base, "palabras_docling": None, "titulos": None,
                               "tablas": None, "pct_raros": None, "estado": "error",
                               "motivo": str(e)[:200],
                               "segundos": round(time.perf_counter() - inicio, 1)})

    if not resultados:
        print("Nada nuevo que convertir.")
        return

    nuevo = pl.DataFrame(resultados, infer_schema_length=None)
    # Mantener en el informe los documentos convertidos en ejecuciones anteriores
    if INFORME.exists():
        anterior = pl.read_csv(INFORME, infer_schema_length=None)
        anterior = anterior.filter(~pl.col("doc_id").is_in(nuevo["doc_id"].to_list()))
        nuevo = pl.concat([anterior, nuevo], how="diagonal_relaxed")
    INFORME.parent.mkdir(parents=True, exist_ok=True)
    nuevo.sort("estado", "ruta_limpia").write_csv(INFORME)

    # ------------------------------------------------- resumen
    print("\nEstado de las conversiones:")
    print(nuevo.group_by("estado").len().sort("estado"))
    print("Tiempo total de esta ejecución:",
          round(sum(r["segundos"] for r in resultados), 1), "s")
    problemas = nuevo.filter(pl.col("estado") != "ok")
    if problemas.height:
        print("\nA revisar:")
        for f in problemas.iter_rows(named=True):
            print(f" - [{f['estado']}] {f['ruta_limpia']} -> {f['motivo']}")
    print("\nInforme en", INFORME)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--todo", action="store_true", help="reconvertir aunque ya exista")
    parser.add_argument("--doc", nargs="+", help="convertir solo estos doc_id")
    args = parser.parse_args()
    main(args.todo, args.doc)
