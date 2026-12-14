"""
02b_clasificar_imagenes.py · Preparación de datos NEAE
-------------------------------------------------------
Decide, imagen por imagen, si las imágenes que Docling ha detectado dentro de
los PDF contienen información útil (extraer) o son decoración (ignorar).

  1. Lee los JSON de Docling (paso 02) y busca sus imágenes (doc.pictures).
  2. Recorta cada imagen del PDF original con su página y su posición.
  3. Filtro barato: las imágenes diminutas (iconos) se descartan sin preguntar.
  4. Clef-flash (modelo de decisión de Cloudflare, local) responde con probabilidades:
       util   ¿contiene información útil para un docente?   (sí / no)
       texto  ¿contiene texto legible?                      (sí / no)
       tipo   icono, logo, foto, ilustración, esquema, infografía, tabla, gráfico
  5. Decisión según la probabilidad de "util":  extraer / revisar / descartar.

Entrada:  data/reports/conversion.csv   (paso 02)
          data/interim/<titulo>__<doc_id>.json
          data/raw/                     (PDF originales, para recortar)
Salida:   data/interim/imagenes_pdf/<doc_id>_p<pag>_i<n>.png   (recortes)
          data/reports/imagenes.csv                            (decisión por imagen)

Requisitos:  pip install -U torch transformers accelerate pillow huggingface_hub pypdfium2
             GPU con unos 20 GB libres (Clef-flash son 9B parámetros en BF16)

Uso:      python scripts/02b_clasificar_imagenes.py
          python scripts/02b_clasificar_imagenes.py --doc 1fa3b3d43655     (solo uno o varios)
          python scripts/02b_clasificar_imagenes.py --sin-modelo           (solo recorta y filtra)
"""
from pathlib import Path
import argparse
import sys
import time

import polars as pl
import pypdfium2 as pdfium
from docling_core.types.doc import DoclingDocument

RAIZ = Path(__file__).resolve().parent.parent
RAW = RAIZ / "data" / "raw"
INTERIM = RAIZ / "data" / "interim"
RECORTES = INTERIM / "imagenes_pdf"
INVENTARIO = RAIZ / "data" / "reports" / "inventario.csv"
CONVERSION = RAIZ / "data" / "reports" / "conversion.csv"
SALIDA = RAIZ / "data" / "reports" / "imagenes.csv"

MODELO = "Cloudflare/clef-flash"
ESCALA = 2.0                  # resolución del recorte (2 = 144 ppp)

# Filtro barato: por debajo de esto, la imagen es un icono y no se pregunta al modelo
MIN_LADO_PT = 60              # lado menor, en puntos de PDF (~2 cm)
MIN_AREA_PAGINA = 0.01        # 1 % del área de la página

# Decisión según la probabilidad de que la imagen sea útil
UMBRAL_EXTRAER = 0.7
UMBRAL_DESCARTAR = 0.3

PREGUNTAS = {
    "util": {
        "type": "noul",
        "instructions": ("¿Contiene esta imagen información útil para un docente que atiende "
                         "a alumnado con necesidades educativas (texto, esquema, tabla, datos o "
                         "pasos), y no es solo decoración?"),
    },
    "texto": {
        "type": "noul",
        "instructions": "¿Contiene la imagen texto legible de más de dos o tres palabras?",
    },
    "tipo": {
        "type": "choice",
        "instructions": "¿Qué tipo de imagen es?",
        "criteria": {
            "icono": "Icono o símbolo pequeño, sin información propia",
            "logo": "Logotipo de una entidad",
            "foto": "Fotografía de personas, lugares u objetos",
            "ilustracion": "Dibujo decorativo sin información",
            "esquema": "Esquema, diagrama o mapa conceptual",
            "infografia": "Infografía o bloque con texto",
            "tabla": "Tabla convertida en imagen",
            "grafico": "Gráfico de datos",
        },
    },
}


# ----------------------------------------------------------------- modelo
def cargar_clef():
    """Descarga (la primera vez) y carga Clef-flash con su propio código."""
    import torch
    from huggingface_hub import snapshot_download

    ruta = snapshot_download(MODELO)
    sys.path.insert(0, ruta)
    from joint_schema_model import collate_records, encode_record, load_release_model

    modelo, procesador = load_release_model(ruta, device="cuda")
    return {"torch": torch, "modelo": modelo, "procesador": procesador,
            "encode": encode_record, "collate": collate_records}


def preguntar_clef(clef, imagen, contexto):
    """Devuelve {pregunta: {opcion: probabilidad}} para una imagen."""
    torch = clef["torch"]
    registro = {"state": contexto, "images": [imagen], "questions": PREGUNTAS}
    tok = clef["procesador"].tokenizer
    codificado = clef["encode"](tok, registro, processor=clef["procesador"])
    lote = clef["collate"]([codificado], tok.pad_token_id, torch.device("cuda"))
    with torch.inference_mode():
        logits = clef["modelo"](lote)[0]
    respuestas = {}
    for pregunta, logits_pregunta in zip(codificado.questions, logits):
        probs = logits_pregunta.float().softmax(-1).tolist()
        respuestas[pregunta.question_id] = dict(zip(pregunta.option_ids, probs))
    return respuestas


def prob_si(opciones):
    """Probabilidad de 'verdadero' en una pregunta noul, sea cual sea el nombre de la opción."""
    for clave in ("true", "True", "yes", "sí", "si"):
        if clave in opciones:
            return opciones[clave]
    return max(opciones.values())          # por si acaso: la opción más probable


# ----------------------------------------------------------------- imágenes
def recortar(pdf, item, doc):
    """Recorta una imagen de Docling en el PDF original. Devuelve (PIL, ancho_pt, alto_pt, %área)."""
    prov = item.prov[0]
    pagina = pdf[prov.page_no - 1]                  # Docling cuenta páginas desde 1
    alto_pag = doc.pages[prov.page_no].size.height
    ancho_pag = doc.pages[prov.page_no].size.width
    caja = prov.bbox.to_top_left_origin(alto_pag)   # (l, t, r, b) con origen arriba a la izquierda
    ancho, alto = caja.r - caja.l, caja.b - caja.t
    render = pagina.render(scale=ESCALA).to_pil()
    imagen = render.crop((int(caja.l * ESCALA), int(caja.t * ESCALA),
                          int(caja.r * ESCALA), int(caja.b * ESCALA)))
    area = (ancho * alto) / (ancho_pag * alto_pag)
    return imagen, round(ancho), round(alto), round(100 * area, 2)


def decidir(p_util):
    if p_util >= UMBRAL_EXTRAER:
        return "extraer"
    if p_util <= UMBRAL_DESCARTAR:
        return "descartar"
    return "revisar"


# ----------------------------------------------------------------- main
def main(solo_ids, sin_modelo):
    RECORTES.mkdir(parents=True, exist_ok=True)
    inventario = pl.read_csv(INVENTARIO).select("doc_id", "ruta_original", "formato", "tipo_necesidad")
    docs = (pl.read_csv(CONVERSION)
            .filter((pl.col("estado") != "error") & (pl.col("ruta_conversion") != "vlm"))
            .join(inventario, on="doc_id")
            .filter(pl.col("formato") == "pdf"))      # solo PDF: tienen página y posición
    if solo_ids:
        docs = docs.filter(pl.col("doc_id").is_in(solo_ids))

    clef = None if sin_modelo else cargar_clef()
    filas = []

    for d in docs.iter_rows(named=True):
        doc = DoclingDocument.load_from_json(INTERIM / f"{d['archivo_interim']}.json")
        imagenes = [p for p in doc.pictures if p.prov]
        print(f"{d['ruta_limpia']}: {len(imagenes)} imágenes")
        if not imagenes:
            continue
        pdf = pdfium.PdfDocument(str(RAW / d["ruta_original"]))
        contexto = {"documento": Path(d["ruta_limpia"]).stem,
                    "tema": d["tipo_necesidad"],
                    "tarea": "Decidir si merece la pena extraer el contenido de esta imagen."}

        for n, item in enumerate(imagenes, start=1):
            pag = item.prov[0].page_no
            img, ancho, alto, area = recortar(pdf, item, doc)
            archivo = RECORTES / f"{d['doc_id']}_p{pag:03d}_i{n:02d}.png"
            img.save(archivo)
            fila = {"doc_id": d["doc_id"], "documento": d["ruta_limpia"], "pagina": pag,
                    "imagen": archivo.name, "ancho_pt": ancho, "alto_pt": alto,
                    "pct_pagina": area, "p_util": None, "p_texto": None,
                    "tipo": None, "p_tipo": None, "segundos": None}

            if max(ancho, alto) < MIN_LADO_PT or area < 100 * MIN_AREA_PAGINA:
                fila.update(decision="descartar", motivo="icono pequeño (filtro de tamaño)")
            elif clef is None:
                fila.update(decision="pendiente", motivo="sin modelo")
            else:
                inicio = time.perf_counter()
                r = preguntar_clef(clef, img, contexto)
                tipo, p_tipo = max(r["tipo"].items(), key=lambda kv: kv[1])
                fila.update(p_util=round(prob_si(r["util"]), 3),
                            p_texto=round(prob_si(r["texto"]), 3),
                            tipo=tipo, p_tipo=round(p_tipo, 3),
                            segundos=round(time.perf_counter() - inicio, 2))
                fila.update(decision=decidir(fila["p_util"]), motivo="clef-flash")
            filas.append(fila)
        pdf.close()

    if not filas:
        print("No se ha encontrado ninguna imagen.")
        return
    tabla = pl.DataFrame(filas, infer_schema_length=None)
    tabla.write_csv(SALIDA)

    print("\nDecisiones:")
    print(tabla.group_by("decision", "motivo").len().sort("decision"))
    if tabla["tipo"].drop_nulls().len():
        print("\nTipos según Clef-flash:")
        print(tabla.drop_nulls("tipo").group_by("tipo").len().sort("len", descending=True))
    print("\nRecortes en", RECORTES)
    print("Detalle en", SALIDA)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--doc", nargs="+", help="solo estos doc_id")
    parser.add_argument("--sin-modelo", action="store_true",
                        help="solo recortar y aplicar el filtro de tamaño, sin cargar Clef-flash")
    args = parser.parse_args()
    main(args.doc, args.sin_modelo)
