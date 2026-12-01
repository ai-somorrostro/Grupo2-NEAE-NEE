"""
02c_extraer_imagenes.py · Preparación de datos NEAE
----------------------------------------------------
Saca la información de las imágenes que Clef-flash (paso 02b) ha marcado como
útiles, con un modelo de visión local (Ollama, qwen3.5).

  1. Lee data/reports/imagenes.csv (paso 02b).
  2. Aplica las correcciones manuales de config/decision_imagenes.csv
     (útil para decidir las imágenes que quedaron en "revisar").
  3. Para cada imagen con decisión "extraer":
       - si Clef dice que tiene texto (infografía, tabla...) -> TRANSCRIPCIÓN literal
       - si es un esquema o un gráfico sin mucho texto       -> DESCRIPCIÓN de su contenido
  4. Guarda un .md por imagen y una tabla resumen. El paso 03 los trocea junto al
     resto, con el doc_id y la página de su documento.

Entrada:  data/reports/imagenes.csv               (paso 02b)
          data/interim/imagenes_pdf/*.png         (recortes del paso 02b)
          config/decision_imagenes.csv            (correcciones manuales, opcional)
Salida:   data/interim/imagenes_pdf/<imagen>.md   (texto extraído de cada imagen)
          data/reports/imagenes_extraidas.csv     (resumen: modo, palabras, tiempo...)

Requisitos:  Ollama en marcha con el modelo:  ollama pull qwen3.5:9b
             pip install ollama polars
             (no ejecutar a la vez que el 02b: Clef y el VLM no caben juntos en la GPU)

Uso:      python scripts/02c_extraer_imagenes.py
          python scripts/02c_extraer_imagenes.py --todo        (rehace las ya extraídas)
          python scripts/02c_extraer_imagenes.py --doc 1fa3b3d43655
"""
from pathlib import Path
import argparse
import re
import time

import polars as pl

RAIZ = Path(__file__).resolve().parent.parent
RECORTES = RAIZ / "data" / "interim" / "imagenes_pdf"
IMAGENES_CSV = RAIZ / "data" / "reports" / "imagenes.csv"
DECISION_MANUAL = RAIZ / "config" / "decision_imagenes.csv"
SALIDA = RAIZ / "data" / "reports" / "imagenes_extraidas.csv"

MODELO_VLM = "qwen3.5:9b"       # alternativas: qwen3.5:27b (17 GB), qwen2.5vl:7b

# Si Clef ve texto con esta probabilidad o más, se transcribe; si no, se describe
UMBRAL_TEXTO = 0.5
TIPOS_CON_TEXTO = {"infografia", "tabla"}

PROMPT_TRANSCRIBIR = """Esta imagen está dentro del documento "{documento}" (página {pagina}).
Transcribe TODO su texto en español y en formato Markdown.

Reglas:
- Copia el texto tal cual, palabra por palabra. No resumas, no completes y no inventes nada.
- Incluye el texto en vertical, girado, muy pequeño o con letra decorativa.
- Si hay un título, ponlo con "## ". Usa listas con "- " para elementos sueltos.
- Si es una tabla, escríbela como tabla Markdown.
- No describas iconos, dibujos ni colores.
- Responde solo con el Markdown, sin explicaciones."""

PROMPT_DESCRIBIR = """Esta imagen está dentro del documento "{documento}" (página {pagina}).
Es un esquema, diagrama o gráfico. Explica en español, en formato Markdown, la
información que contiene, para alguien que no puede ver la imagen.

Reglas:
- Empieza con una línea "## " que diga qué representa la imagen.
- Recoge todos los textos y etiquetas que aparecen, tal cual están escritos.
- Explica cómo se relacionan (qué lleva a qué, qué contiene qué, qué se compara).
- Solo si es un gráfico con datos, indica qué se mide y los valores que se leen con claridad.
- No comentes lo que NO aparece en la imagen (por ejemplo, no digas que no hay datos numéricos).
- No inventes datos que no se vean en la imagen. Si algo no se lee, no lo incluyas.
- Usa SOLO lo que está escrito o dibujado: no expliques para qué sirve, quién lo propuso ni a quién se aplica, salvo que lo ponga la imagen.
- No añadas conclusiones ni comentarios finales: termina con el último elemento de la imagen.
- No describas colores ni estilo, solo la información.
- Responde solo con el Markdown, sin explicaciones."""


# ----------------------------------------------------------------- utilidades
def aplicar_decisiones_manuales(tabla):
    """config/decision_imagenes.csv: imagen,decision,motivo -> sobrescribe la de Clef."""
    if not DECISION_MANUAL.exists():
        return tabla.with_columns(pl.lit(False).alias("decision_manual"))
    manual = (pl.read_csv(DECISION_MANUAL, infer_schema_length=0)
              .filter(pl.col("decision").is_in(["extraer", "descartar"]))
              .select("imagen", pl.col("decision").alias("decision_corregida")))
    return (tabla.join(manual, on="imagen", how="left")
            .with_columns(
                pl.col("decision_corregida").is_not_null().alias("decision_manual"),
                pl.coalesce("decision_corregida", "decision").alias("decision"))
            .drop("decision_corregida"))


def elegir_modo(fila):
    """Transcribir si la imagen tiene texto; describir si es un esquema o gráfico."""
    if fila["tipo"] in TIPOS_CON_TEXTO:
        return "transcripcion"
    if fila["p_texto"] is not None and fila["p_texto"] >= UMBRAL_TEXTO \
            and fila["tipo"] not in {"esquema", "grafico"}:
        return "transcripcion"
    return "descripcion"


def preguntar_vlm(imagen, prompt):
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


# ----------------------------------------------------------------- main
def main(todo, solo_ids):
    tabla = aplicar_decisiones_manuales(pl.read_csv(IMAGENES_CSV, infer_schema_length=None))
    pendientes_revisar = tabla.filter(pl.col("decision") == "revisar").height
    a_extraer = tabla.filter(pl.col("decision") == "extraer")
    if solo_ids:
        a_extraer = a_extraer.filter(pl.col("doc_id").is_in(solo_ids))
    print(f"Imágenes a extraer: {a_extraer.height} "
          f"(siguen en 'revisar' sin decidir: {pendientes_revisar})")

    filas = []
    for n, f in enumerate(a_extraer.iter_rows(named=True), start=1):
        imagen = RECORTES / f["imagen"]
        salida_md = imagen.with_suffix(".md")
        modo = elegir_modo(f)
        base = {"imagen": f["imagen"], "doc_id": f["doc_id"], "documento": f["documento"],
                "pagina": f["pagina"], "tipo_clef": f["tipo"], "p_util": f["p_util"],
                "decision_manual": f["decision_manual"], "modo": modo,
                "modelo_vlm": MODELO_VLM, "archivo_md": salida_md.name}

        if salida_md.exists() and not todo:
            print(f"{n:>3}/{a_extraer.height} ya extraída · {f['imagen']}")
            texto = salida_md.read_text(encoding="utf-8")
            filas.append({**base, "palabras": len(texto.split()), "segundos": None,
                          "estado": "ok", "error": None})
            continue

        print(f"{n:>3}/{a_extraer.height} [{modo}] {f['imagen']}")
        plantilla = PROMPT_TRANSCRIBIR if modo == "transcripcion" else PROMPT_DESCRIBIR
        prompt = plantilla.format(documento=Path(f["documento"]).stem, pagina=f["pagina"])
        inicio = time.perf_counter()
        try:
            texto = preguntar_vlm(imagen, prompt)
            salida_md.write_text(texto, encoding="utf-8")
            palabras = len(texto.split())
            filas.append({**base, "palabras": palabras,
                          "segundos": round(time.perf_counter() - inicio, 1),
                          "estado": "ok" if palabras else "vacia", "error": None})
        except Exception as e:                   # una imagen que falla no para el resto
            print("     ERROR:", e)
            filas.append({**base, "palabras": None,
                          "segundos": round(time.perf_counter() - inicio, 1),
                          "estado": "error", "error": str(e)[:200]})

    if not filas:
        print("No hay imágenes marcadas como 'extraer'.")
        return
    resumen = pl.DataFrame(filas, infer_schema_length=None)
    resumen.write_csv(SALIDA)

    print("\nResultado:")
    print(resumen.group_by("modo", "estado").agg(pl.len(), pl.col("palabras").sum())
          .sort("modo", "estado"))
    print("\nTextos en", RECORTES, "(un .md al lado de cada .png)")
    print("Resumen en", SALIDA)
    if pendientes_revisar:
        print(f"\nQuedan {pendientes_revisar} imágenes en 'revisar': decide cada una en "
              f"{DECISION_MANUAL.name} y vuelve a ejecutar.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--todo", action="store_true", help="rehacer las ya extraídas")
    parser.add_argument("--doc", nargs="+", help="solo imágenes de estos doc_id")
    args = parser.parse_args()
    main(args.todo, args.doc)