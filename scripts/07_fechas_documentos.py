"""
07_fechas_documentos.py · Fecha de cada documento del corpus (explicabilidad)
=============================================================================
El docente tiene que saber de cuándo es la guía que le cita el asistente: una pauta de 2006
puede estar superada por normativa nueva. El índice solo guarda cuándo se CARGÓ cada
documento (cargado_en), así que este script saca la fecha del propio documento:

  PDF   1) fecha de creación de los metadatos XMP (xmp:CreateDate), la más fiable;
        2) si no hay, /CreationDate del diccionario Info del PDF;
        3) /ModDate, si es posterior, como «última modificación».
  DOCX  dcterms:created y dcterms:modified de docProps/core.xml.
  Web   fecha_descarga de la cabecera del .md (es la fecha de CONSULTA, no de publicación:
        Inklusiogunea no publica la fecha de cada página).
  Otros (imágenes) sin fecha.

Las fechas posteriores a septiembre de 2026 se descartan: son de cuando el grupo recortó o
volvió a guardar el PDF (p. ej. el de neuropediatría), no de la publicación.

Salida: config/fechas_documentos.csv (doc_id, fecha, fecha_modificacion, tipo_fecha, documento).
El chatbot la lee en chatbot/fuentes.py y enseña la fecha junto a cada guía citada.

Uso (desde la raíz del repo):  python scripts/07_fechas_documentos.py
"""
import csv
import re
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
INVENTARIO = RAIZ / "data" / "reports" / "inventario.csv"
CRUDOS = RAIZ / "data" / "raw"
SALIDA = RAIZ / "config" / "fechas_documentos.csv"
LIMITE = "2026-09"          # a partir de aquí, la fecha es del grupo, no del documento


def _valida(fecha):
    return fecha if fecha and "1990" <= fecha < LIMITE else None


def fechas_pdf(contenido):
    def buscar(patron):
        m = re.search(patron, contenido)
        return _valida("-".join(g.decode() for g in m.groups() if g)) if m else None

    xmp = buscar(rb"<xmp:CreateDate>(\d{4})-(\d{2})")
    info = buscar(rb"/CreationDate\s*\(D:(\d{4})(\d{2})?")
    modificada = buscar(rb"/ModDate\s*\(D:(\d{4})(\d{2})?")
    if xmp:
        return xmp, modificada, "creación del PDF (metadatos XMP)"
    if info:
        return info, modificada, "creación del PDF"
    if modificada:
        return modificada, None, "modificación del PDF"
    return None, None, "sin fecha"


def fechas_docx(ruta):
    try:
        with zipfile.ZipFile(ruta) as z:
            xml = z.read("docProps/core.xml").decode("utf-8", "ignore")
    except (KeyError, zipfile.BadZipFile, OSError):
        return None, None, "sin fecha"
    creada = re.search(r"<dcterms:created[^>]*>(\d{4})-(\d{2})", xml)
    modificada = re.search(r"<dcterms:modified[^>]*>(\d{4})-(\d{2})", xml)
    creada = _valida("-".join(creada.groups())) if creada else None
    modificada = _valida("-".join(modificada.groups())) if modificada else None
    if creada or modificada:
        return creada or modificada, modificada, "creación del documento Word"
    return None, None, "sin fecha"


def fecha_web(ruta):
    m = re.search(r"^fecha_descarga:\s*(\d{4})-(\d{2})-(\d{2})", ruta.read_text("utf-8", "ignore"),
                  re.MULTILINE)
    if m:
        return "-".join(m.groups()), None, "consulta de la web (sin fecha de publicación)"
    return None, None, "sin fecha"


def fechas(ruta, formato):
    if not ruta.exists():
        return None, None, "sin fecha"
    if formato == "pdf":
        return fechas_pdf(ruta.read_bytes())
    if formato == "docx":
        return fechas_docx(ruta)
    if formato == "md":
        return fecha_web(ruta)
    return None, None, "sin fecha"


def main():
    filas = []
    with open(INVENTARIO, encoding="utf-8") as f:
        for doc in csv.DictReader(f):
            if doc["decision"] != "incluir":
                continue
            fecha, modificada, tipo = fechas(CRUDOS / doc["ruta_original"], doc["formato"])
            if modificada and fecha and modificada[:7] <= fecha[:7]:
                modificada = None           # misma fecha: no aporta nada
            filas.append({"doc_id": doc["doc_id"], "fecha": fecha or "",
                          "fecha_modificacion": modificada or "", "tipo_fecha": tipo,
                          "documento": doc["ruta_original"]})
    SALIDA.parent.mkdir(exist_ok=True)
    with open(SALIDA, "w", newline="", encoding="utf-8") as f:
        escritor = csv.DictWriter(f, fieldnames=list(filas[0]))
        escritor.writeheader()
        escritor.writerows(filas)
    con = sum(bool(f["fecha"]) for f in filas)
    print(f"{len(filas)} documentos · {con} con fecha · {SALIDA.relative_to(RAIZ)}")


if __name__ == "__main__":
    main()
