"""
02_convertir.py · Preparación de datos NEAE
--------------------------------------------
Convierte los archivos que el inventario marca como "incluir".
No trocea: solo convierte y guarda.

Entrada:  data/reports/inventario.csv   (paso 01)
          data/raw/                     (archivos originales)
          config/forzar_ruta.csv        (doc_id a los que se cambia la ruta: ocr o vlm)
Salida:   data/interim/<titulo>__<doc_id>.json  (documento Docling, lo lee el paso 03)
          data/interim/<titulo>__<doc_id>.md    (Markdown para revisar a mano)
          data/reports/conversion.csv           (métricas de calidad por documento)

Rutas de conversión (columna ruta_conversion del inventario):
  normal  PDF o Word con texto  -> Docling sin OCR
  ocr     imagen o PDF escaneado -> Docling con OCR en español (EasyOCR), página completa
  vlm     imagen o PDF escaneado -> modelo de visión local (Ollama, qwen3.5) transcribe a Markdown,
                                    y Docling convierte ese Markdown a su formato
  En "ocr" y "vlm", si el archivo es un Word, primero se extrae la imagen que contiene.

Requisitos para la ruta vlm:  Ollama en marcha y el modelo descargado:
          ollama pull qwen3.5:9b
          pip install ollama pypdfium2

Uso:      python scripts/02_convertir.py              (solo lo que falta por convertir)
          python scripts/02_convertir.py --todo       (reconvierte todo)
          python scripts/02_convertir.py --doc 7d7b58567294  (solo uno o varios doc_id)
"""
from io import BytesIO
from pathlib import Path
import argparse
import re
import time
import unicodedata
import zipfile

import polars as pl
from docling.datamodel.base_models import DocumentStream, InputFormat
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
IMAGENES = INTERIM / "imagenes"            # imágenes extraídas de Word y páginas de PDF
INVENTARIO = RAIZ / "data" / "reports" / "inventario.csv"
FORZAR_RUTA = RAIZ / "config" / "forzar_ruta.csv"
INFORME = RAIZ / "data" / "reports" / "conversion.csv"

# ---- Modelo de visión (ruta vlm)
MODELO_VLM = "qwen3.5:9b"       # alternativas: qwen3.5:27b (17 GB), qwen2.5vl:7b
ESCALA_PDF = 2.0                # resolución al pasar páginas de PDF a imagen (2 = 144 ppp)
PROMPT_VLM = """Transcribe TODO el texto de esta imagen en español y en formato Markdown.

Reglas:
- Copia el texto tal cual, palabra por palabra. No resumas, no completes y no inventes nada.
- Incluye también el texto escrito en vertical, girado, muy pequeño o con letra decorativa.
- Usa "# " para el título principal y "## " para el título de cada bloque o recuadro.
- Escribe cada bloque debajo de su título, en el orden en que se lee la imagen.
- Usa listas con "- " cuando el texto sean elementos sueltos.
- No describas iconos, dibujos ni colores.
- Ignora la interfaz del móvil o del navegador (hora, batería, botones, contadores de "me gusta").
- Si aparece el nombre de una cuenta o una fuente (por ejemplo @cuenta), ponlo al final como "Fuente: ...".
- Responde solo con el Markdown, sin explicaciones."""

# ---- Umbrales para marcar una conversión como "revisar"
MIN_RATIO_PALABRAS = 0.5      # Docling saca menos de la mitad de palabras que el inventario
MAX_PCT_RAROS = 2.0           # más de un 2 % de caracteres raros
MIN_PAGINAS_CON_TITULOS = 5   # un documento de 5 páginas o más debería tener títulos

ETIQUETAS_TITULO = {"title", "section_header"}
RUTAS_VALIDAS = {"normal", "ocr", "vlm"}


# ----------------------------------------------------------------- conversores
def crear_conversores():
    """normal: sin OCR · ocr: OCR en español de página completa · markdown: para la salida del VLM."""
    sin_ocr = PdfPipelineOptions()
    sin_ocr.do_ocr = False
    sin_ocr.do_table_structure = True

    con_ocr = PdfPipelineOptions()
    con_ocr.do_ocr = True
    con_ocr.do_table_structure = True
    # force_full_page_ocr: lee TODA la página como imagen, también las zonas con texto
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
    markdown = DocumentConverter(allowed_formats=[InputFormat.MD])
    return {"normal": normal, "ocr": ocr, "markdown": markdown}


# ----------------------------------------------------------------- utilidades
def nombre_salida(fila):
    """'TGD + LENGUAJE.pdf' -> 'TGD_LENGUAJE__02c7df85f679' (legible y único)."""
    titulo = Path(fila["ruta_limpia"]).stem
    titulo = unicodedata.normalize("NFKD", titulo).encode("ascii", "ignore").decode()
    titulo = re.sub(r"[^A-Za-z0-9]+", "_", titulo).strip("_")[:60]
    return f"{titulo}__{fila['doc_id']}"


def cargar_forzar_ruta():
    """config/forzar_ruta.csv: doc_id,ruta,motivo -> {doc_id: ruta}."""
    if not FORZAR_RUTA.exists():
        return {}
    tabla = pl.read_csv(FORZAR_RUTA, infer_schema_length=0)
    forzados = {}
    for f in tabla.to_dicts():
        if f["doc_id"] and f["ruta"] in RUTAS_VALIDAS:
            forzados[f["doc_id"]] = f["ruta"]
    return forzados


def extraer_imagen_docx(ruta_docx, doc_id):
    """Saca la imagen más grande de un Word para pasarla por OCR o VLM."""
    with zipfile.ZipFile(ruta_docx) as z:
        imagenes = [i for i in z.infolist() if i.filename.startswith("word/media/")]
        if not imagenes:
            raise ValueError("el Word no contiene imágenes")
        mayor = max(imagenes, key=lambda i: i.file_size)
        destino = IMAGENES / (doc_id + Path(mayor.filename).suffix)
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(z.read(mayor.filename))
    return destino


def paginas_pdf_a_imagenes(ruta_pdf, doc_id):
    """Una imagen PNG por página del PDF (para enviarlas al modelo de visión)."""
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(str(ruta_pdf))
    rutas = []
    for i in range(len(pdf)):
        destino = IMAGENES / f"{doc_id}_p{i + 1:03d}.png"
        destino.parent.mkdir(parents=True, exist_ok=True)
        pdf[i].render(scale=ESCALA_PDF).to_pil().save(destino)
        rutas.append(destino)
    pdf.close()
    return rutas


def llamar_vlm(imagen, prompt):
    """Una imagen + instrucción -> Markdown limpio. Desactiva el 'thinking' de Qwen3.5."""
    import ollama
    argumentos = dict(model=MODELO_VLM,
                      messages=[{"role": "user", "content": prompt, "images": [str(imagen)]}],
                      options={"temperature": 0})
    try:
        respuesta = ollama.chat(**argumentos, think=False)
    except TypeError:                      # cliente de ollama antiguo, sin el parámetro think
        respuesta = ollama.chat(**argumentos)
    texto = respuesta["message"]["content"]
    texto = re.sub(r"<think>.*?</think>", "", texto, flags=re.DOTALL).strip()   # por si acaso
    return re.sub(r"^```(?:markdown)?\s*|\s*```$", "", texto)    # quita ```markdown ... ```


def transcribir_con_vlm(imagenes):
    """Envía cada imagen al modelo de visión de Ollama y junta el Markdown."""
    partes = []
    for imagen in imagenes:
        partes.append(llamar_vlm(imagen, PROMPT_VLM))
    return "\n\n".join(partes)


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


# ----------------------------------------------------------------- conversión
def convertir(fila, ruta, conversores, md_vlm):
    """Devuelve (documento Docling, markdown) según la ruta."""
    origen = RAW / fila["ruta_original"]
    formato = fila["formato"]

    # Página web del scraper (00): se quita la cabecera (título, url, fuente) y Docling lee el Markdown
    if formato == "md":
        texto = re.sub(r"\A---\r?\n.*?\r?\n---\r?\n", "", origen.read_text(encoding="utf-8"), flags=re.DOTALL)
        fuente = DocumentStream(name=origen.name, stream=BytesIO(texto.encode("utf-8")))
        doc = conversores["markdown"].convert(fuente).document
        return doc, doc.export_to_markdown(image_placeholder="")

    if ruta == "normal":
        doc = conversores["normal"].convert(str(origen)).document
        return doc, doc.export_to_markdown(image_placeholder="")

    # ocr y vlm trabajan sobre imágenes: un Word se convierte en su imagen
    if formato == "docx":
        origen = extraer_imagen_docx(origen, fila["doc_id"])
        formato = "imagen"

    if ruta == "ocr":
        doc = conversores["ocr"].convert(str(origen)).document
        return doc, doc.export_to_markdown(image_placeholder="")

    # ruta vlm: imagen(es) -> Markdown con el modelo de visión -> Docling
    imagenes = paginas_pdf_a_imagenes(origen, fila["doc_id"]) if formato == "pdf" else [origen]
    md_vlm.write_text(transcribir_con_vlm(imagenes), encoding="utf-8")
    doc = conversores["markdown"].convert(str(md_vlm)).document
    return doc, doc.export_to_markdown(image_placeholder="")


# ----------------------------------------------------------------- main
def main(todo, solo_ids):
    INTERIM.mkdir(parents=True, exist_ok=True)
    inventario = pl.read_csv(INVENTARIO).filter(pl.col("decision") == "incluir")
    if solo_ids:
        inventario = inventario.filter(pl.col("doc_id").is_in(solo_ids))
    forzados = cargar_forzar_ruta()
    print("Documentos a convertir:", inventario.height, "| con ruta forzada:", len(forzados))

    conversores = crear_conversores()
    resultados = []

    for n, fila in enumerate(inventario.iter_rows(named=True), start=1):
        doc_id = fila["doc_id"]
        nombre = nombre_salida(fila)
        salida_json = INTERIM / f"{nombre}.json"
        salida_md = INTERIM / f"{nombre}.md"
        md_vlm = INTERIM / f"{nombre}.vlm.md"        # respuesta del modelo, sin tocar
        ruta = forzados.get(doc_id, fila["ruta_conversion"])

        base = {"doc_id": doc_id, "archivo_interim": nombre,
                "ruta_limpia": fila["ruta_limpia"], "ruta_conversion": ruta,
                "ruta_forzada": doc_id in forzados,
                "modelo_vlm": MODELO_VLM if ruta == "vlm" else None,
                "revisar_manual": fila["revisar_manual"]}

        if salida_json.exists() and not todo and not solo_ids:
            print(f"{n:>3}/{inventario.height} ya convertido · {fila['ruta_limpia']}")
            continue

        print(f"{n:>3}/{inventario.height} [{ruta}] {fila['ruta_limpia']}")
        inicio = time.perf_counter()
        try:
            doc, markdown = convertir(fila, ruta, conversores, md_vlm)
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
    print(nuevo.group_by("ruta_conversion", "estado").len().sort("ruta_conversion", "estado"))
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