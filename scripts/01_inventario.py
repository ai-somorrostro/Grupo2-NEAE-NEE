"""
01_inventario.py · Preparación de datos NEAE
---------------------------------------------
Recorre data/raw/ y crea una tabla con una fila por archivo:
qué es, si entra o no (y por qué), cómo se convertirá y qué etiquetas lleva.

Entrada:  data/raw/            (carpetas tal cual, sin modificar)
          config/etiquetas.csv (carpeta o archivo -> etiquetas)
Salida:   data/reports/inventario.csv

Uso:      python scripts/01_inventario.py
          python scripts/01_inventario.py --raw /otra/ruta/raw
"""
from pathlib import Path
import argparse
import hashlib
import re
import zipfile

import polars as pl
import pypdfium2 as pdfium

RAIZ = Path(__file__).resolve().parent.parent
ETIQUETAS = RAIZ / "config" / "etiquetas.csv"
SALIDA = RAIZ / "data" / "reports" / "inventario.csv"

FORMATOS_DOC = {".pdf", ".docx", ".md"}     # .md: páginas web descargadas por el scraper (00)
FORMATOS_IMAGEN = {".jpg", ".jpeg", ".png"}

# Por debajo de estas palabras por página, el PDF es (casi) solo imagen
MIN_PALABRAS_POR_PAGINA = 20

# Ruta para todo lo que es imagen (capturas, PDF sin texto, Word con una imagen):
#   "vlm" -> modelo de visión local (Ollama). Lee texto vertical, pequeño y decorativo.
#   "ocr" -> OCR clásico de Docling (EasyOCR). Más rápido, pero falla con infografías.
RUTA_IMAGENES = "vlm"
# Motivos por los que un archivo se EXCLUYE.
# Si quieres incluir algún tipo, bórralo de esta lista: el archivo entrará
# (con ruta RUTA_IMAGENES si es una imagen) y el motivo quedará anotado en la columna "nota".
#   duplicado_exacto          mismo archivo en dos sitios           -> recomendado excluir
#   imagen_duplica_documento  PNG/JPG que son páginas del PDF       -> recomendado excluir
#   version_pdf_de_docx       PDF exportado de un Word que ya entra -> recomendado excluir
#   captura_pantalla          capturas de Instagram / navegador     -> contenido de terceros
#   docx_solo_imagen          Word que solo contiene una captura    -> contenido de terceros
#   docx_vacio                Word sin texto ni imágenes
#   formato_no_soportado      ni PDF, ni Word, ni imagen
MOTIVOS_EXCLUIR = {
    "duplicado_exacto",
    "imagen_duplica_documento",
    "version_pdf_de_docx",
    # "captura_pantalla",      # incluidas por decisión del grupo
    # "docx_solo_imagen",      # incluidas por decisión del grupo
    "docx_vacio",
    "formato_no_soportado",
}

# Un Word con menos palabras que esto está prácticamente vacío (p. ej. solo un dibujo)
MIN_PALABRAS_DOCX = 50


# ----------------------------------------------------------------- utilidades
def arreglar_nombre(texto):
    """'S#U00edndrome' -> 'Síndrome' (problema de codificación del zip)."""
    return re.sub(r"#U([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), texto)


# Línea de la cabecera de las páginas web que cambia en cada scraping aunque el texto sea igual
FECHA_DESCARGA = re.compile(rb"(?m)^fecha_descarga:.*(?:\r?\n)?")


def hash_archivo(ruta):
    """Hash del contenido. En los .md del scraping no cuenta la línea fecha_descarga: si no,
    cada scraping semanal cambiaría el doc_id de todas las páginas aunque su texto sea el mismo."""
    datos = ruta.read_bytes()
    if ruta.suffix.lower() == ".md":
        datos = FECHA_DESCARGA.sub(b"", datos)
    return hashlib.sha256(datos).hexdigest()


def info_pdf(ruta):
    """Páginas, palabras extraíbles y orientación de la primera página."""
    pdf = pdfium.PdfDocument(str(ruta))
    paginas = len(pdf)
    palabras = 0
    for i in range(paginas):
        palabras += len(pdf[i].get_textpage().get_text_range().split())
    ancho, alto = pdf[0].get_size()
    pdf.close()
    return {
        "paginas": paginas,
        "palabras": palabras,
        "orientacion": "horizontal" if ancho > alto else "vertical",
    }


def info_docx(ruta):
    """Palabras de un Word (sin librerías extra: un .docx es un zip con XML)."""
    with zipfile.ZipFile(ruta) as z:
        xml = z.read("word/document.xml").decode("utf-8", errors="ignore")
        imagenes = sum(1 for n in z.namelist() if n.startswith("word/media/"))
    texto = re.sub(r"<[^>]+>", " ", xml)
    return {"paginas": None, "palabras": len(texto.split()), "orientacion": None,
            "imagenes_docx": imagenes}


def quitar_cabecera_md(texto):
    """Quita la cabecera '--- titulo/url/fuente ---' que el scraper pone al principio del .md."""
    return re.sub(r"\A---\r?\n.*?\r?\n---\r?\n", "", texto, flags=re.DOTALL)


def cargar_etiquetas():
    tabla = pl.read_csv(ETIQUETAS, infer_schema_length=0)  # todo como texto
    filas = tabla.to_dicts()
    # El patrón más largo gana: un archivo concreto antes que su carpeta
    filas.sort(key=lambda f: len(f["patron"]), reverse=True)
    return filas


def buscar_etiquetas(ruta_limpia, reglas):
    ruta_min = ruta_limpia.lower()
    for regla in reglas:
        if ruta_min.startswith(regla["patron"].lower()):
            return regla
    return None


# ----------------------------------------------------------------- main
def main(carpeta_raw):
    reglas = cargar_etiquetas()
    archivos = sorted(
        p for p in carpeta_raw.rglob("*")
        if p.is_file() and not p.name.startswith(".")
    )
    print("Archivos encontrados:", len(archivos))

    filas = []
    for ruta in archivos:
        relativa = ruta.relative_to(carpeta_raw).as_posix()
        limpia = arreglar_nombre(relativa)
        formato = ruta.suffix.lower()
        huella = hash_archivo(ruta)

        fila = {
            "doc_id": huella[:12],
            "hash": huella,
            "ruta_original": relativa,
            "ruta_limpia": limpia,
            "carpeta": str(Path(limpia).parent),
            "nombre": Path(limpia).stem,
            "formato": formato.lstrip("."),
            "tamano_kb": round(ruta.stat().st_size / 1024, 1),
            "paginas": None,
            "palabras": None,
            "palabras_por_pagina": None,
            "orientacion": None,
        }

        if formato == ".pdf":
            fila.update(info_pdf(ruta))
            if fila["paginas"]:
                fila["palabras_por_pagina"] = round(fila["palabras"] / fila["paginas"])
        elif formato == ".docx":
            fila.update(info_docx(ruta))
        elif formato == ".md":
            texto = quitar_cabecera_md(ruta.read_text(encoding="utf-8"))
            fila.update({"paginas": None, "palabras": len(texto.split()), "orientacion": None})

        regla = buscar_etiquetas(limpia, reglas)
        if regla:
            fila["tipo_necesidad"] = regla["tipo_necesidad"]
            fila["subtipo"] = regla["subtipo"] or None
            fila["tipo_documento"] = regla["tipo_documento"]
            fila["organismo"] = regla["organismo"]
            fila["publico"] = regla["publico"]
            fila["sensible"] = regla["sensible"] == "true"
        else:
            fila.update({"tipo_necesidad": "sin_etiqueta", "subtipo": None,
                         "tipo_documento": None, "organismo": None,
                         "publico": None, "sensible": False})
        if "infograf" in limpia.lower():
            fila["tipo_documento"] = "infografia"

        filas.append(fila)

    # ------------------------------------------------- decidir qué entra
    vistos = {}                                   # hash -> primera ruta
    por_carpeta = {}                              # carpeta -> lista de filas
    for f in filas:
        por_carpeta.setdefault(f["carpeta"], []).append(f)

    def motivo_de(f):
        """Devuelve el motivo de exclusión del archivo, o None si no hay ninguno."""
        # 1. Duplicado exacto (mismo contenido, aunque esté en otra carpeta)
        if f["hash"] in vistos:
            return "duplicado_exacto"
        vistos[f["hash"]] = f["ruta_limpia"]

        hermanos = por_carpeta[f["carpeta"]]
        formatos_hermanos = {h["formato"] for h in hermanos}

        # 2. Imágenes
        if f["formato"] in {"jpg", "jpeg", "png"}:
            if "screenshot" in f["nombre"].lower():
                return "captura_pantalla"
            if formatos_hermanos & {"pdf", "docx"}:
                return "imagen_duplica_documento"
            return None

        # 3. PDF que es la exportación de un Word con el mismo nombre
        if f["formato"] == "pdf":
            nombres_docx = {h["nombre"].lower() for h in hermanos if h["formato"] == "docx"}
            if f["nombre"].lower() in nombres_docx:
                return "version_pdf_de_docx"

        # 4. Word casi sin texto. En este corpus, cuando pasa, el Word solo
        #    contiene una captura de pantalla de otra web.
        if f["formato"] == "docx" and (f["palabras"] or 0) < MIN_PALABRAS_DOCX:
            return "docx_solo_imagen" if f.get("imagenes_docx") else "docx_vacio"

        # 5. Formatos que no tratamos
        if "." + f["formato"] not in FORMATOS_DOC | FORMATOS_IMAGEN:
            return "formato_no_soportado"
        return None

    for f in filas:
        motivo = motivo_de(f)
        f["nota"] = None
        if motivo is None:
            f["decision"], f["motivo"] = "incluir", None
        elif motivo in MOTIVOS_EXCLUIR:
            f["decision"], f["motivo"] = "excluir", motivo
        else:
            # El grupo ha decidido incluir este tipo: entra, pero se anota
            f["decision"], f["motivo"] = "incluir", None
            f["nota"] = "incluido aunque es " + motivo
            if motivo in {"captura_pantalla", "docx_solo_imagen"}:
                f["organismo"] = "terceros_redes"   # fuente: capturas de redes / webs
        if motivo == "duplicado_exacto":
            original = vistos[f["hash"]]
            if f["decision"] == "excluir":
                f["motivo"] = "duplicado_exacto de " + original
            else:
                f["nota"] = "incluido aunque es duplicado_exacto de " + original

    # ------------------------------------------------- ruta de conversión y avisos
    for f in filas:
        f["ruta_conversion"] = None
        f["revisar_manual"] = False
        f["aviso"] = None
        if f["decision"] != "incluir":
            continue

        if f["formato"] in {"jpg", "jpeg", "png"}:
            f["ruta_conversion"] = RUTA_IMAGENES
        elif f["formato"] == "docx" and (f["palabras"] or 0) < MIN_PALABRAS_DOCX:
            f["ruta_conversion"] = RUTA_IMAGENES       # se extrae la imagen del Word
        elif f["formato"] == "pdf" and (f["palabras_por_pagina"] or 0) < MIN_PALABRAS_POR_PAGINA:
            f["ruta_conversion"] = RUTA_IMAGENES
        else:
            f["ruta_conversion"] = "normal"

        # Revisar a mano: todo lo corto (fichas, infografías) y todo lo que va por OCR o VLM
        if f["ruta_conversion"] != "normal" or f["tipo_documento"] in {"ficha", "infografia"} \
                or (f["paginas"] or 0) <= 5:
            f["revisar_manual"] = True

        # Aviso: Word y PDF incluidos en la misma carpeta con nombres distintos
        hermanos_incluidos = [h for h in por_carpeta[f["carpeta"]]
                              if h is not f and h["decision"] == "incluir"]
        if f["formato"] == "docx" and any(h["formato"] == "pdf" for h in hermanos_incluidos):
            f["aviso"] = "hay un PDF en la misma carpeta: comprobar si es el mismo contenido"
        if f["tipo_necesidad"] == "sin_etiqueta":
            f["aviso"] = "sin etiqueta: añadir la carpeta a config/etiquetas.csv"

    # ------------------------------------------------- guardar
    columnas = ["doc_id", "decision", "motivo", "ruta_conversion", "revisar_manual",
                "tipo_necesidad", "subtipo", "tipo_documento", "organismo", "publico",
                "sensible", "formato", "paginas", "palabras", "palabras_por_pagina",
                "orientacion", "tamano_kb", "ruta_limpia", "ruta_original", "nota", "aviso", "hash"]
    tabla = pl.DataFrame(filas, infer_schema_length=None).select(columnas)
    SALIDA.parent.mkdir(parents=True, exist_ok=True)
    tabla.write_csv(SALIDA)

    # ------------------------------------------------- resumen
    print("\nDecisiones:")
    print(tabla.group_by("decision", "motivo").len().sort("decision", "len", descending=[False, True]))
    incluidos = tabla.filter(pl.col("decision") == "incluir")
    print("\nIncluidos por ruta de conversión:")
    print(incluidos.group_by("ruta_conversion", "formato").len().sort("ruta_conversion"))
    print("\nIncluidos por tipo de necesidad:")
    print(incluidos.group_by("tipo_necesidad").len().sort("len", descending=True))
    print("\nA revisar a mano:", incluidos["revisar_manual"].sum(), "de", incluidos.height)
    avisos = tabla.filter(pl.col("aviso").is_not_null())
    if avisos.height:
        print("\nAvisos:")
        for f in avisos.iter_rows(named=True):
            print(" -", f["ruta_limpia"], "->", f["aviso"])
    print("\nGuardado en", SALIDA)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw", type=Path, default=RAIZ / "data" / "raw")
    args = parser.parse_args()
    main(args.raw)