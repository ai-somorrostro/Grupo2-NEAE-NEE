"""
03_trocear.py · Preparación de datos NEAE
------------------------------------------
Trocea en chunks los documentos convertidos (paso 02) y los textos extraídos
de las imágenes (paso 02c). No limpia: eso es el paso 04.

  Documentos:  JSON de Docling -> HybridChunker (respeta secciones y el límite
               de tokens del modelo de embeddings) -> ruta de títulos (contextualize)
  Imágenes:    .md de cada imagen -> un chunk por sección (si una sección se pasa
               del límite, se parte por párrafos, líneas o frases)

Entrada:  data/reports/inventario.csv          (ruta y formato de cada documento)
          config/titulos.csv                   (título legible y url de cada documento, opcional)
          data/reports/conversion.csv          (qué documentos se convirtieron)
          data/interim/<titulo>__<doc_id>.json
          data/reports/imagenes_extraidas.csv  (paso 02c)
          data/interim/imagenes_pdf/<imagen>.md
Salida:   data/chunks/chunks.json              (un objeto por chunk)
          data/reports/chunks_resumen.csv      (chunks y tokens por documento)

Uso:      python scripts/03_trocear.py
          python scripts/03_trocear.py --modelo google/embeddinggemma-2 --max-tokens 512
"""
from pathlib import Path
import argparse
import json
import re

import polars as pl
from docling_core.transforms.chunker.hybrid_chunker import HybridChunker
from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer
from docling_core.types.doc import DoclingDocument
from transformers import AutoTokenizer

RAIZ = Path(__file__).resolve().parent.parent
INTERIM = RAIZ / "data" / "interim"
RECORTES = INTERIM / "imagenes_pdf"
INVENTARIO = RAIZ / "data" / "reports" / "inventario.csv"
CONVERSION = RAIZ / "data" / "reports" / "conversion.csv"
IMAGENES = RAIZ / "data" / "reports" / "imagenes_extraidas.csv"
SALIDA = RAIZ / "data" / "chunks" / "chunks.json"
RESUMEN = RAIZ / "data" / "reports" / "chunks_resumen.csv"
TITULOS = RAIZ / "config" / "titulos.csv"

# Modelo de embeddings: su tokenizador decide cuántos tokens cabe en un chunk.
# Si cambiáis de modelo de embeddings, cambiad esto (también en el 04 y el 05) y volved a trocear.
MODELO_EMB = "google/embeddinggemma-2"
MAX_TOKENS = 512

# En los .md de las imágenes, una línea "## ..." con más palabras que esto no es un
# título sino un párrafo (a veces el modelo de visión marca bloques enteros como título)
MAX_PALABRAS_TITULO = 20


# ----------------------------------------------------------------- utilidades
def cargar_titulos(inventario):
    """doc_id -> (título, url).

    El título sale de config/titulos.csv (columna "titulo"). Se busca por doc_id y, si no está,
    por la ruta del archivo (columna "documento"): el doc_id es el hash del contenido y cambia
    si el archivo cambia, la ruta no. Si no se encuentra o la celda está vacía, se usa el nombre
    del archivo, como antes. La url solo la tienen las páginas web (sale del índice del scraping).
    """
    por_id, por_ruta = {}, {}
    if TITULOS.exists():
        t = pl.read_csv(TITULOS, infer_schema_length=0)
        for f in t.iter_rows(named=True):
            valor = ((f.get("titulo") or "").strip(), (f.get("url") or "").strip() or None)
            por_id[f["doc_id"]] = valor
            if f.get("documento"):
                por_ruta[f["documento"]] = valor
    titulos, n_id, n_ruta = {}, 0, 0
    for f in inventario.iter_rows(named=True):
        if por_id.get(f["doc_id"], ("",))[0]:
            titulo, url = por_id[f["doc_id"]]; n_id += 1
        elif por_ruta.get(f["ruta_limpia"], ("",))[0]:
            titulo, url = por_ruta[f["ruta_limpia"]]; n_ruta += 1
        else:
            titulo, url = "", None
        titulos[f["doc_id"]] = (titulo or Path(f["ruta_limpia"]).stem, url)
    print(f"Títulos: {n_id + n_ruta} de {len(titulos)} desde {TITULOS.name} "
          f"({n_id} por doc_id, {n_ruta} por ruta), el resto del nombre del archivo")
    return titulos


def paginas_de(chunk):
    """Páginas de origen de un chunk de Docling (vacío en Word y en textos del VLM)."""
    return sorted({prov.page_no
                   for item in chunk.meta.doc_items
                   for prov in (getattr(item, "prov", None) or [])})


def partir(texto, tokenizer, limite):
    """
    Parte un texto en trozos de como mucho `limite` tokens, cortando por el
    separador más grande posible: párrafos, luego líneas, luego frases, luego palabras.
    """
    if tokenizer.count_tokens(texto) <= limite:
        return [texto]
    for separador in ("\n\n", "\n", ". ", " "):
        piezas = [p for p in texto.split(separador) if p.strip()]
        if len(piezas) > 1:
            break
    else:
        return [texto]                       # una sola "palabra" enorme: no se puede partir
    trozos, actual = [], []
    for pieza in piezas:
        candidato = separador.join(actual + [pieza])
        if actual and tokenizer.count_tokens(candidato) > limite:
            trozos.append(separador.join(actual))
            actual = [pieza]
        else:
            actual.append(pieza)
    if actual:
        trozos.append(separador.join(actual))
    # una pieza suelta todavía demasiado grande se parte con el siguiente separador
    return [t for trozo in trozos for t in partir(trozo, tokenizer, limite)]


def trocear_markdown(texto, cabecera, tokenizer, max_tokens):
    """
    Trocea el .md de una imagen: un trozo por sección "## ", y las secciones
    largas se parten (párrafos > líneas > frases). El límite tiene en cuenta la
    cabecera que se añade delante. Devuelve [(ruta_de_titulos, texto)].
    """
    titulo_principal, secciones, actual, cuerpo = "", [], None, []
    for linea in texto.splitlines():
        m = re.match(r"^(#{1,3})\s+(.*)", linea)
        if m and len(m.group(2).split()) > MAX_PALABRAS_TITULO:
            m = None                         # "título" demasiado largo: es texto, no un título
            linea = linea.lstrip("# ")
        if m and m.group(1) == "#":
            titulo_principal = m.group(2).strip()
        elif m:
            if actual is not None or cuerpo:
                secciones.append((actual, "\n".join(cuerpo).strip()))
            actual, cuerpo = m.group(2).strip(), []
        else:
            cuerpo.append(linea)
    if actual is not None or cuerpo:
        secciones.append((actual, "\n".join(cuerpo).strip()))

    trozos = []
    for titulo, cuerpo in secciones:
        if not cuerpo and not titulo:
            continue
        ruta = " > ".join(t for t in (titulo_principal, titulo) if t)
        completo = f"{titulo}\n{cuerpo}".strip() if titulo else cuerpo
        # margen para la cabecera "documento > Imagen (pág. N) > ruta" del texto_contexto
        limite = max_tokens - tokenizer.count_tokens(f"{cabecera} > {ruta}") - 8
        for parte in partir(completo, tokenizer, max(limite, 50)):
            trozos.append((ruta, parte))
    return trozos


def enlazar(chunks):
    """grupo / parte / partes_total y anterior / siguiente dentro de cada unidad."""
    por_unidad = {}
    for c in chunks:
        por_unidad.setdefault(c["unidad"], []).append(c)
    for lista in por_unidad.values():
        for i, c in enumerate(lista):
            c["anterior"] = lista[i - 1]["chunk_id"] if i > 0 else None
            c["siguiente"] = lista[i + 1]["chunk_id"] if i < len(lista) - 1 else None
        # "grupo" = misma ruta de títulos seguida; parte n de m dentro del grupo
        grupos, previo = [], None
        for c in lista:
            if not grupos or c["secciones"] != previo:
                grupos.append([])
            grupos[-1].append(c)
            previo = c["secciones"]
        for g in grupos:
            for n, c in enumerate(g, start=1):
                c["grupo"] = g[0]["chunk_id"]
                c["parte"], c["partes_total"] = n, len(g)
    for c in chunks:
        del c["unidad"]
    return chunks


# ----------------------------------------------------------------- main
def main(modelo, max_tokens):
    tokenizer = HuggingFaceTokenizer(
        tokenizer=AutoTokenizer.from_pretrained(modelo), max_tokens=max_tokens)
    chunker = HybridChunker(tokenizer=tokenizer, merge_peers=True)

    # Solo la fila incluida de cada documento. Un duplicado exacto tiene el mismo hash y por tanto
    # el mismo doc_id: sin esto, el join con conversion.csv trocearía ese documento dos veces.
    inventario = (pl.read_csv(INVENTARIO)
                  .filter(pl.col("decision") == "incluir")
                  .unique(subset="doc_id", keep="first", maintain_order=True)
                  .select("doc_id", "ruta_limpia", "formato"))
    docs = (pl.read_csv(CONVERSION)
            .filter(pl.col("estado") != "error")
            .select("doc_id", "archivo_interim", "ruta_conversion")
            .join(inventario, on="doc_id"))
    titulos = cargar_titulos(inventario)
    chunks = []

    # ---------------- documentos (HybridChunker)
    print(f"Troceando {docs.height} documentos (modelo {modelo}, máx. {max_tokens} tokens)")
    for d in docs.sort("ruta_limpia").iter_rows(named=True):
        doc = DoclingDocument.load_from_json(INTERIM / f"{d['archivo_interim']}.json")
        n = 0
        for chunk in chunker.chunk(dl_doc=doc):
            texto = chunk.text.strip()
            if not texto:
                continue
            contexto = chunker.contextualize(chunk=chunk)
            chunks.append({
                "chunk_id": f"{d['doc_id']}-c{n:04d}",
                "doc_id": d["doc_id"],
                "documento": d["ruta_limpia"],
                "titulo_documento": titulos[d["doc_id"]][0],
                "url": titulos[d["doc_id"]][1],
                "origen": "documento",
                "ruta_conversion": d["ruta_conversion"],
                "secciones": " > ".join(chunk.meta.headings or []),
                "paginas": paginas_de(chunk),
                "texto": texto,                       # lo que se muestra al docente
                "texto_contexto": contexto,           # lo que se convierte en embedding
                "n_tokens": tokenizer.count_tokens(contexto),
                "imagen": None, "modo_imagen": None,
                "unidad": d["doc_id"],
            })
            n += 1

    # ---------------- textos extraídos de imágenes (paso 02c)
    if IMAGENES.exists():
        imgs = pl.read_csv(IMAGENES).filter(pl.col("estado") == "ok")
        print(f"Troceando {imgs.height} textos de imágenes")
        for f in imgs.iter_rows(named=True):
            md = RECORTES / f["archivo_md"]
            if not md.exists():
                print("   falta", md.name)
                continue
            titulo_doc, url = titulos.get(f["doc_id"], (Path(f["documento"]).stem, None))
            cabecera = f"{titulo_doc} > Imagen (pág. {f['pagina']})"
            for k, (ruta, texto) in enumerate(trocear_markdown(md.read_text(encoding="utf-8"),
                                                              cabecera, tokenizer, max_tokens)):
                secciones = f"{cabecera} > {ruta}" if ruta else cabecera
                contexto = f"{secciones}\n{texto}"
                chunks.append({
                    "chunk_id": f"{Path(f['imagen']).stem}-c{k:02d}",
                    "doc_id": f["doc_id"],
                    "documento": f["documento"],
                    "titulo_documento": titulo_doc,
                    "url": url,
                    "origen": "imagen",
                    "ruta_conversion": "imagen_vlm",
                    "secciones": secciones,
                    "paginas": [f["pagina"]],
                    "texto": texto,
                    "texto_contexto": contexto,
                    "n_tokens": tokenizer.count_tokens(contexto),
                    "imagen": f["imagen"], "modo_imagen": f["modo"],
                    "unidad": f["imagen"],
                })

    chunks = enlazar(chunks)

    # ---------------- guardar
    SALIDA.parent.mkdir(parents=True, exist_ok=True)
    SALIDA.write_text(json.dumps(chunks, ensure_ascii=False, indent=1), encoding="utf-8")

    tabla = pl.DataFrame(chunks, infer_schema_length=None)
    resumen = (tabla.group_by("documento", "origen")
               .agg(pl.len().alias("chunks"),
                    pl.col("n_tokens").mean().round(0).alias("tokens_medios"),
                    pl.col("n_tokens").min().alias("tokens_min"),
                    pl.col("n_tokens").max().alias("tokens_max"))
               .sort("documento", "origen"))
    resumen.write_csv(RESUMEN)

    # ---------------- resumen en pantalla
    print(f"\nChunks totales: {tabla.height}")
    print(tabla.group_by("origen").agg(
        pl.len().alias("chunks"),
        pl.col("n_tokens").mean().round(0).alias("tokens_medios"),
        pl.col("n_tokens").max().alias("tokens_max")).sort("origen"))
    pasados = tabla.filter(pl.col("n_tokens") > max_tokens).height
    print(f"Chunks por encima de {max_tokens} tokens: {pasados}")
    corto = tabla.sort("n_tokens").head(5).select("chunk_id", "n_tokens", "texto")
    largo = tabla.sort("n_tokens", descending=True).head(5).select("chunk_id", "n_tokens", "secciones")
    with pl.Config(fmt_str_lengths=60, tbl_width_chars=140):
        print("\nLos 5 más cortos:"); print(corto)
        print("\nLos 5 más largos:"); print(largo)
    print(f"\nGuardado en {SALIDA}\nResumen por documento en {RESUMEN}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--modelo", default=MODELO_EMB, help="modelo de embeddings (su tokenizador)")
    parser.add_argument("--max-tokens", type=int, default=MAX_TOKENS)
    args = parser.parse_args()
    main(args.modelo, args.max_tokens)