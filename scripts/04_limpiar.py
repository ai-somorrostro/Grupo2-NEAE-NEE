"""
04_limpiar.py · Preparación de datos NEAE
------------------------------------------
Limpieza e integración de los chunks con Polars, en las 5 fases del enunciado:

  1. CARGA           chunks.json -> DataFrame
  2. EXPLORACIÓN     medir los problemas (sin cambiar nada)
  3. TRANSFORMACIÓN  arreglar el texto y marcar los chunks que sobran (con su motivo)
  4. INTEGRACIÓN     añadir las etiquetas del inventario y el nombre de cada necesidad
  5. DATASET FINAL   unir trozos pequeños, recalcular contexto y tokens, rehacer enlaces, validar y guardar

Entrada:  data/chunks/chunks.json                 (paso 03)
          data/reports/inventario.csv             (paso 01)
          config/diccionario_necesidades.csv
Salida:   data/clean/chunks_limpios.json          (dataset final para embeddings / Elasticsearch)
          data/reports/chunks_descartados.json    (los eliminados, con su motivo)
          data/reports/limpieza_resumen.csv       (cuántos se quitan por cada motivo)

Uso:      python scripts/04_limpiar.py
          python scripts/04_limpiar.py --sin-tokenizador   (cuenta tokens aproximados, sin descargar nada)

El notebook notebooks/04_limpieza.ipynb usa estas mismas funciones y enseña cada fase.
"""
from pathlib import Path
import argparse
import json
import re
import unicodedata

import polars as pl

RAIZ = Path(__file__).resolve().parent.parent
CHUNKS = RAIZ / "data" / "chunks" / "chunks.json"
INVENTARIO = RAIZ / "data" / "reports" / "inventario.csv"
DICCIONARIO = RAIZ / "config" / "diccionario_necesidades.csv"
SALIDA = RAIZ / "data" / "clean" / "chunks_limpios.json"
DESCARTADOS = RAIZ / "data" / "reports" / "chunks_descartados.json"
RESUMEN = RAIZ / "data" / "reports" / "limpieza_resumen.csv"

MODELO_EMB = "google/embeddinggemma-2"   # el mismo que en el 03 y el 05
MAX_TOKENS = 512

# ---- Umbrales (ajustables; cada uno es una decisión que se justifica en el informe)
MIN_PALABRAS = 3               # menos palabras Y ninguna palabra de 4+ letras = resto ("12", "- Sí",
                               # "Fdo.: ___"). "Guggenheim Bilbao." o una web se quedan.
                               # Las frases cortas (3-7 palabras) no se tiran: se unen a su vecino
MIN_LINEAS_INDICE = 3          # entradas "Título . . . . 12" -> chunk de índice
MIN_ALFANUMERICO = 0.5         # menos del 50 % de letras/números (sin contar huecos ___) = sin texto
MAX_TOKENS_UNION = 480         # al unir trozos pequeños, no pasar de aquí (margen para "passage: ")
MIN_TOKENS_TROZO = 120         # un trozo con menos tokens se intenta unir con el siguiente de su sección
MAX_TOKENS_SUELTO = 40         # un chunk tan pequeño se une a su vecino AUNQUE cambie la sección
                               # (consejos sueltos, cada elemento de una lista de recursos...)
MIN_DOCS_MEMBRETE = 3          # el mismo texto corto en 3+ documentos = membrete de portada
MAX_PALABRAS_MEMBRETE = 25
MIN_COBERTURA_IMAGEN = 0.8     # % de palabras de un chunk de imagen que ya están en el texto
MIN_SOLAPE_IMAGENES = 0.7      # parecido entre dos chunks de imagen del mismo documento

# Relleno de puntos: 4 o más puntos seguidos (con o sin espacios) o puntos suspensivos "……"
RELLENO = r"(?:\.[ \t]*){4,}|…{2,}"
# Entrada de índice: relleno de puntos seguido de un número de página
# (también en tablas de Docling: ". . . . , 1 = 23")
ENTRADA_INDICE = r"(?:(?:\.[ \t]*){4,}|…{2,})[ \t]*(?:,[ \t]*\d+[ \t]*=[ \t]*)?\d{1,3}\b"
# Sección que es un índice por su nombre
TITULO_INDICE = r"(?i)(?:^|> )(?:índice|indice|contenidos?|sumario|aurkibidea)\s*$"

# Palabras frecuentes para distinguir euskera y castellano
EUSKERA = (r"\b(eta|da|dira|du|ditu|dute|bat|ez|edo|baita|hau|hori|honek|honen|zein|"
           r"ikasle\w*|ikastetxe\w*|hezkuntza\w*|saila|irakasle\w*|eskola\w*|gela\w*|"
           r"bidez|behar\w*|egin|izan|dago|daude|gure|zure|haur\w*|ere|baino|beste)\b")
CASTELLANO = (r"\b(el|la|los|las|de|del|que|y|en|por|con|para|una|un|se|al|es|son|"
              r"su|sus|como|más|o|no)\b")

# Orden de prioridad: si un chunk cumple varios motivos, se anota el primero
MOTIVOS = ["vacio", "sin_texto", "indice", "creditos", "bibliografia", "membrete", "euskera",
           "muy_corto", "duplicado", "imagen_ya_en_texto", "imagen_solapada"]


# =================================================================== 1. CARGA
def cargar(ruta=CHUNKS):
    """chunks.json -> DataFrame, con una copia del texto original."""
    # read_json deduce el tipo de cada columna mirando solo las primeras filas: como los
    # chunks de imagen van al final, "imagen" parecía siempre null. Se lee con json y se
    # deja que Polars mire TODAS las filas (infer_schema_length=None).
    with open(ruta, encoding="utf-8") as f:
        df = pl.DataFrame(json.load(f), infer_schema_length=None)
    if "url" not in df.columns:                      # chunks.json de antes de config/titulos.csv
        df = df.with_columns(pl.lit(None, dtype=pl.String).alias("url"))
    return df.with_columns(pl.col("texto").alias("texto_original"),
                           pl.col("url").cast(pl.String),
                           pl.col("secciones").fill_null("").alias("secciones"))


# =================================================================== utilidades
def normalizar(texto):
    """Minúsculas, sin tildes ni signos: para comparar textos (duplicados, membretes)."""
    if texto is None:
        return ""
    t = unicodedata.normalize("NFKD", texto.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9ñ]+", t))


def quitar_repeticiones(texto):
    """
    Efecto de sombra de Canva: el mismo texto en 3 capas.
    '¿Qué es el ¿Qué es el ¿Qué es el TDAH? TDAH? TDAH?' -> '¿Qué es el TDAH?'
    Junta un grupo de 1 a 6 palabras que aparece 3 o más veces seguidas.
    """
    if not texto:
        return texto
    anterior = None
    while anterior != texto:
        anterior = texto
        # el grupo debe empezar por una palabra con letras: así no toca ". . . ." ni "- - -"
        texto = re.sub(r"(\S*[^\W\d_]\S*(?:[ \t]+\S+){0,5}?)(?:[ \t]+\1){2,}", r"\1", texto)
    return texto


def palabras(expr):
    """Número de palabras de una columna de texto."""
    return expr.str.count_matches(r"\w+")


# =================================================================== 2. EXPLORACIÓN
def con_indicadores(df):
    """Añade columnas de diagnóstico (no cambia el texto ni quita filas)."""
    df = df.with_columns(
        pl.col("texto").map_elements(normalizar, return_dtype=pl.String).alias("texto_norm"),
        palabras(pl.col("texto")).alias("palabras"),
        # índice y relleno se miden en el texto ORIGINAL (la fase 3a cambia los puntos por ___)
        pl.col("texto_original").str.count_matches(ENTRADA_INDICE).alias("n_entradas_indice"),
        pl.col("texto_original").str.count_matches(RELLENO).alias("n_rellenos"),
        # % de letras y números entre los caracteres visibles (los huecos ___ no cuentan)
        (pl.col("texto").str.count_matches(r"[\p{L}\p{N}]")
         / pl.col("texto").str.count_matches(r"[^\s_]").clip(lower_bound=1)).alias("pct_alfanumerico"),
        pl.col("texto").str.to_lowercase().str.count_matches(EUSKERA).alias("n_euskera"),
        pl.col("texto").str.to_lowercase().str.count_matches(CASTELLANO).alias("n_castellano"),
    )
    # Membrete: mismo texto corto en varios documentos distintos
    docs_por_texto = df.group_by("texto_norm").agg(pl.col("doc_id").n_unique().alias("n_docs_mismo_texto"))
    return df.join(docs_por_texto, on="texto_norm", how="left")


def _es_indice():
    """Índice = varias entradas 'Título . . . . 12' y la mayoría de rellenos acaban en número.
    Un formulario ('Nombre . . . . . .') tiene rellenos, pero sin número de página detrás."""
    por_puntos = ((pl.col("n_entradas_indice") >= MIN_LINEAS_INDICE)
                  & (pl.col("n_entradas_indice") * 2 >= pl.col("n_rellenos")))
    por_titulo = pl.col("secciones").str.contains(TITULO_INDICE) & (pl.col("n_rellenos") > 0)
    return por_puntos | por_titulo


def explorar(df):
    """Tabla con cuántos chunks tienen cada problema. Es la evidencia de la fase 2."""
    d = con_indicadores(df)
    filas = {
        "chunks totales": d.height,
        f"menos de {MIN_PALABRAS} palabras": d.filter(pl.col("palabras") < MIN_PALABRAS).height,
        "índice (puntos + nº de página)": d.filter(_es_indice()).height,
        "relleno de puntos (formularios)": d.filter((pl.col("n_rellenos") > 0) & ~_es_indice()).height,
        f"menos de {MIN_ALFANUMERICO:.0%} alfanumérico": d.filter(pl.col("pct_alfanumerico") < MIN_ALFANUMERICO).height,
        "sección de bibliografía": d.filter(pl.col("secciones").str.contains(r"(?i)bibliograf|referencias|webgraf")).height,
        "con ISBN / depósito legal": d.filter(pl.col("texto").str.contains(r"(?i)isbn|dep[oó]sito legal")).height,
        "más euskera que castellano": d.filter(pl.col("n_euskera") > pl.col("n_castellano")).height,
        f"texto repetido en {MIN_DOCS_MEMBRETE}+ documentos": d.filter(pl.col("n_docs_mismo_texto") >= MIN_DOCS_MEMBRETE).height,
        "texto duplicado exacto": d.filter(pl.col("texto_norm").is_duplicated()).height,
        "con repeticiones de Canva": d.filter(pl.col("texto").map_elements(
            lambda t: quitar_repeticiones(t) != t, return_dtype=pl.Boolean)).height,
        "con palabras cortadas por guion": d.filter(pl.col("texto").str.contains(r"\p{Ll}[-‐]\s+\p{Ll}")).height,
        "chunks de imagen": d.filter(pl.col("origen") == "imagen").height,
    }
    return pl.DataFrame({"indicador": list(filas), "chunks": list(filas.values())})


# =================================================================== 3. TRANSFORMACIÓN
def arreglar_texto(df):
    """Corrige el texto de los chunks (no quita filas)."""
    def limpiar(col):
        return (pl.col(col)
                # palabras cortadas con guion al final de línea: "compo‐ sitores" -> "compositores"
                .str.replace_all(r"(\p{Ll})[-‐]\s+(\p{Ll})", "${1}${2}")
                # restos de Markdown
                .str.replace_all(r"<!--\s*image\s*-->", "")
                .str.replace_all(r"\*\*", "")
                # relleno de puntos de formularios -> hueco corto (se conservan las etiquetas)
                .str.replace_all(RELLENO, " ___ ")
                .str.replace_all(r"_{4,}", "___")
                .str.replace_all(r"___(?:[ \t]*___)+", "___")
                # número suelto al final de un elemento de lista: "- SITUAR CERCA... 1 ." / "1 0 ."
                .str.replace_all(r"(?m)^(-\s.*?)\s+\d(?:\s?\d)?\s?\.\s*$", "${1}")
                # viñetas solas en una línea y espacios repetidos
                .str.replace_all(r"(?m)^\s*[•·▪●]\s*$", "")
                .str.replace_all(r"[ \t]{2,}", " ")
                .str.replace_all(r"[ \t]+\n", "\n")
                .str.replace_all(r"\n{3,}", "\n\n")
                .str.strip_chars())

    return df.with_columns(limpiar("texto"), limpiar("secciones")).with_columns(
        # efecto de sombra de Canva (necesita referencias hacia atrás: con Python)
        pl.col("texto").map_elements(quitar_repeticiones, return_dtype=pl.String),
        pl.col("secciones").map_elements(quitar_repeticiones, return_dtype=pl.String),
    )


def _imagenes_redundantes(df):
    """
    Chunks de imagen que no aportan nada nuevo:
      - imagen_ya_en_texto: casi todas sus palabras ya están en el texto de su documento
      - imagen_solapada:    muy parecido a otro chunk de imagen del mismo documento
    Devuelve {chunk_id: motivo}. Polars no compara textos por parecido: se hace en Python.
    """
    filas = df.select("chunk_id", "doc_id", "origen", "texto_norm").to_dicts()
    texto_doc = {}
    for f in filas:
        if f["origen"] == "documento":
            texto_doc.setdefault(f["doc_id"], set()).update(f["texto_norm"].split())
    motivos, vistos = {}, {}
    for f in filas:
        if f["origen"] != "imagen":
            continue
        pal = {p for p in f["texto_norm"].split() if len(p) > 3}
        if not pal:
            continue
        cobertura = len(pal & texto_doc.get(f["doc_id"], set())) / len(pal)
        if cobertura >= MIN_COBERTURA_IMAGEN:
            motivos[f["chunk_id"]] = "imagen_ya_en_texto"
            continue
        for otro in vistos.get(f["doc_id"], []):
            if len(pal & otro) / len(pal | otro) >= MIN_SOLAPE_IMAGENES:
                motivos[f["chunk_id"]] = "imagen_solapada"
                break
        else:
            vistos.setdefault(f["doc_id"], []).append(pal)
    return motivos


def marcar_descartes(df):
    """Añade la columna motivo_descarte (null = el chunk se queda)."""
    d = con_indicadores(df)
    d = d.with_columns(
        (pl.col("texto_norm") == "").alias("_vacio"),
        (pl.col("pct_alfanumerico") < MIN_ALFANUMERICO).alias("_sin_texto"),
        _es_indice().alias("_indice"),
        pl.col("texto").str.contains(r"(?i)isbn|dep[oó]sito legal|d\.\s?l\.\s|©").alias("_creditos"),
        pl.col("secciones").str.contains(r"(?i)bibliograf|referencias bibl|webgraf").alias("_bibliografia"),
        ((pl.col("n_euskera") > pl.col("n_castellano")) & (pl.col("n_euskera") >= 2)).alias("_euskera"),
        ((pl.col("n_docs_mismo_texto") >= MIN_DOCS_MEMBRETE)
         & (pl.col("palabras") <= MAX_PALABRAS_MEMBRETE)).alias("_membrete"),
        ((pl.col("palabras") < MIN_PALABRAS)
         & ~pl.col("texto").str.contains(r"\p{L}{4,}")).alias("_muy_corto"),
        # duplicado: se queda la primera aparición (documentos antes que imágenes)
        (~pl.col("texto_norm").is_first_distinct()).alias("_duplicado"),
    )
    redundantes = _imagenes_redundantes(d)
    d = d.with_columns(
        pl.col("chunk_id").is_in([k for k, v in redundantes.items() if v == "imagen_ya_en_texto"]).alias("_imagen_ya_en_texto"),
        pl.col("chunk_id").is_in([k for k, v in redundantes.items() if v == "imagen_solapada"]).alias("_imagen_solapada"),
    )
    motivo = pl.lit(None, dtype=pl.String)
    for m in reversed(MOTIVOS):                       # el primero de la lista gana
        motivo = pl.when(pl.col(f"_{m}")).then(pl.lit(m)).otherwise(motivo)
    return d.with_columns(motivo.alias("motivo_descarte")).drop([f"_{m}" for m in MOTIVOS])


def separar(df):
    """(limpios, descartados)."""
    return (df.filter(pl.col("motivo_descarte").is_null()),
            df.filter(pl.col("motivo_descarte").is_not_null()))


# =================================================================== 4. INTEGRACIÓN
def integrar(df):
    """Añade las etiquetas del inventario y el nombre completo de cada necesidad."""
    inventario = pl.read_csv(INVENTARIO)
    if "decision" in inventario.columns:
        incluidos = inventario.filter(pl.col("decision") == "incluir")["doc_id"].unique().to_list()
    else:
        incluidos = inventario["doc_id"].unique().to_list()
    # Los duplicados exactos tienen el mismo hash -> el mismo doc_id en dos filas del inventario.
    # Si no se quitan, el join repite los chunks de ese documento. Se usa la fila incluida.
    if "decision" in inventario.columns:
        inventario = inventario.sort(pl.col("decision") != "incluir")
    inventario = (inventario.unique(subset="doc_id", keep="first", maintain_order=True)
                  .select("doc_id", "tipo_necesidad", "subtipo", "tipo_documento",
                          "organismo", "publico", "sensible"))
    diccionario = pl.read_csv(DICCIONARIO).select(
        "tipo_necesidad", pl.col("nombre").alias("nombre_necesidad"))
    # Chunks de documentos que ya no están incluidos (borrados de data/raw o sustituidos por
    # otra versión): el 03 ya no los trocea, pero sus textos de imagen podrían seguir llegando.
    retirados = df.filter(~pl.col("doc_id").is_in(incluidos))
    df = df.filter(pl.col("doc_id").is_in(incluidos))
    if retirados.height:
        print(f"   quitados {retirados.height} chunks de documentos que ya no están en el inventario")
    return (df.join(inventario, on="doc_id", how="left")
              .join(diccionario, on="tipo_necesidad", how="left"))


# =================================================================== 5. DATASET FINAL
def crear_contador(modelo=MODELO_EMB, sin_tokenizador=False):
    """Función que cuenta tokens con el tokenizador del modelo (o una aproximación)."""
    if not sin_tokenizador:
        try:
            from transformers import AutoTokenizer
            tok = AutoTokenizer.from_pretrained(modelo)
            tok.model_max_length = 10**6   # solo contamos: evita el aviso "533 > 512" al probar uniones
            return lambda t: len(tok.encode(t, add_special_tokens=False))
        except Exception as e:                    # sin conexión o sin transformers
            print("Aviso: no se pudo cargar el tokenizador, se usan tokens aproximados:", e)
    return lambda t: int(len(re.findall(r"\w+|[^\w\s]", t)) * 1.3)


def unir_pequenos(df, contar_tokens):
    """
    Junta un chunk con el siguiente de la misma unidad (documento o imagen) si juntos no pasan
    de MAX_TOKENS_UNION y además:
      - tienen las mismas secciones y uno de los dos tiene menos de MIN_TOKENS_TROZO, o
      - uno de los dos es un chunk suelto de menos de MAX_TOKENS_SUELTO, aunque cambie la sección.
        Entonces se conservan las secciones del más grande y el último título del pequeño
        se mete como una línea dentro del texto, para no perderlo.
    Se conserva el chunk_id del primero y en chunks_unidos los ids que lo forman.
    """
    def unidad(f):
        return f["imagen"] if f["origen"] == "imagen" else f["doc_id"]

    def tokens(f):
        return contar_tokens((f["secciones"] + "\n" if f["secciones"] else "") + f["texto"])

    def con_titulo(f, secciones_destino, ultimo):
        """Texto de f con sus títulos delante (la parte que no comparte con el destino).
        No repite el título si es el mismo que se metió en la unión anterior."""
        propias = f["secciones"].split(" > ") if f["secciones"] else []
        destino = secciones_destino.split(" > ") if secciones_destino else []
        comun = 0
        while comun < min(len(propias), len(destino)) and propias[comun] == destino[comun]:
            comun += 1
        titulo = " > ".join(propias[comun:])
        if titulo and titulo != ultimo:
            return titulo + "\n" + f["texto"], titulo + "\n" + f["texto_original"], titulo
        return f["texto"], f["texto_original"], titulo or ultimo

    filas, actual = [], None
    for f in df.to_dicts():
        f["chunks_unidos"] = [f["chunk_id"]]
        f["_tok"] = tokens(f)
        f["_ultimo_titulo"] = None
        if actual is not None and unidad(f) == unidad(actual):
            misma_seccion = f["secciones"] == actual["secciones"]
            pequeno = min(actual["_tok"], f["_tok"])
            if (misma_seccion and pequeno < MIN_TOKENS_TROZO) or pequeno < MAX_TOKENS_SUELTO:
                ultimo = actual["_ultimo_titulo"]
                if misma_seccion:
                    secciones = actual["secciones"]
                    t1, o1 = actual["texto"], actual["texto_original"]
                    t2, o2 = f["texto"], f["texto_original"]
                else:
                    secciones = (actual if actual["_tok"] >= f["_tok"] else f)["secciones"]
                    t1, o1, _ = con_titulo(actual, secciones, None) if secciones != actual["secciones"] \
                        else (actual["texto"], actual["texto_original"], None)
                    t2, o2, ultimo = con_titulo(f, secciones, ultimo)
                junto = dict(actual, secciones=secciones, _ultimo_titulo=ultimo,
                             texto=t1 + "\n" + t2, texto_original=o1 + "\n" + o2)
                junto["_tok"] = tokens(junto)
                if junto["_tok"] <= MAX_TOKENS_UNION:
                    junto["paginas"] = sorted(set((actual["paginas"] or []) + (f["paginas"] or [])))
                    junto["chunks_unidos"] = actual["chunks_unidos"] + [f["chunk_id"]]
                    actual = junto
                    continue
        if actual is not None:
            filas.append(actual)
        actual = f
    if actual is not None:
        filas.append(actual)
    esquema = dict(df.schema) | {"chunks_unidos": pl.List(pl.String)}
    return pl.DataFrame([{k: v for k, v in f.items() if k not in ("_tok", "_ultimo_titulo")}
                         for f in filas],
                        schema=esquema)


def deshacer_si_se_pasa(df, contar_tokens, max_tokens=MAX_TOKENS):
    """
    Si al corregir el texto un chunk pasa de max_tokens, vuelve a su texto original.
    Pasa en tablas que el 03 dejó justo en el límite: la corrección (p. ej. juntar
    "artístico- figurativo" en "artísticofigurativo") crea palabras raras que el tokenizador
    parte en más trozos. El original ya cabía, así que es mejor que pasarse.
    Los chunks unidos no se tocan: su texto original es solo el del primero.
    """
    def contexto(sec, txt):
        return (sec.replace(" > ", "\n") + "\n" + txt) if sec else txt

    filas = df.select("chunk_id", "secciones", "texto", "texto_original", "chunks_unidos").to_dicts()
    deshacer = {f["chunk_id"] for f in filas
                if f["texto"] != f["texto_original"] and len(f["chunks_unidos"] or []) == 1
                and contar_tokens(contexto(f["secciones"], f["texto"])) > max_tokens}
    if deshacer:
        print(f"   corrección deshecha en {len(deshacer)} chunks que se pasaban de {max_tokens} tokens")
    return df.with_columns(
        pl.when(pl.col("chunk_id").is_in(list(deshacer)))
          .then(pl.col("texto_original")).otherwise(pl.col("texto")).alias("texto"))


def finalizar(df, contar_tokens):
    """Rehace texto_contexto, tokens, grupos/partes y enlaces anterior/siguiente."""
    df = deshacer_si_se_pasa(df, contar_tokens)
    df = df.with_columns(
        pl.when(pl.col("secciones") != "")
          .then(pl.col("secciones").str.replace_all(" > ", "\n") + pl.lit("\n") + pl.col("texto"))
          .otherwise(pl.col("texto")).alias("texto_contexto"),
        # unidad de enlace: el documento, o la imagen para los chunks de imagen
        pl.when(pl.col("origen") == "imagen").then(pl.col("imagen"))
          .otherwise(pl.col("doc_id")).alias("_unidad"),
        (pl.col("texto") != pl.col("texto_original")).alias("texto_modificado"),
    ).with_columns(
        pl.col("texto_contexto").map_elements(contar_tokens, return_dtype=pl.Int64).alias("n_tokens"),
        pl.col("chunk_id").shift(1).over("_unidad").alias("anterior"),
        pl.col("chunk_id").shift(-1).over("_unidad").alias("siguiente"),
        pl.col("secciones").rle_id().over("_unidad").alias("_grupo"),
    ).with_columns(
        pl.col("chunk_id").first().over(["_unidad", "_grupo"]).alias("grupo"),
        (pl.int_range(pl.len()).over(["_unidad", "_grupo"]) + 1).alias("parte"),
        pl.len().over(["_unidad", "_grupo"]).alias("partes_total"),
    )
    columnas = ["chunk_id", "doc_id", "documento", "titulo_documento", "url", "origen", "ruta_conversion",
                "tipo_necesidad", "nombre_necesidad", "subtipo", "tipo_documento", "organismo",
                "publico", "sensible", "secciones", "paginas", "texto", "texto_contexto", "n_tokens",
                "imagen", "modo_imagen", "grupo", "parte", "partes_total", "anterior", "siguiente",
                "texto_modificado", "chunks_unidos"]
    return df.select(columnas)


def validar(df, max_tokens=MAX_TOKENS):
    """Comprobaciones del dataset final. Devuelve la lista de problemas (vacía = todo bien)."""
    problemas = []
    if df["chunk_id"].is_duplicated().any():
        problemas.append("hay chunk_id repetidos")
    if df.filter(pl.col("texto").str.strip_chars() == "").height:
        problemas.append("hay chunks sin texto")
    sin_etiqueta = df.filter(pl.col("tipo_necesidad").is_null()
                             | (pl.col("tipo_necesidad") == "sin_etiqueta")).height
    if sin_etiqueta:
        problemas.append(f"{sin_etiqueta} chunks sin tipo_necesidad")
    pasados = df.filter(pl.col("n_tokens") > max_tokens).height
    if pasados:
        problemas.append(f"{pasados} chunks por encima de {max_tokens} tokens")
    return problemas


def guardar(limpios, descartados):
    for ruta in (SALIDA, DESCARTADOS, RESUMEN):
        ruta.parent.mkdir(parents=True, exist_ok=True)
    SALIDA.write_text(json.dumps(limpios.to_dicts(), ensure_ascii=False, indent=1), encoding="utf-8")
    cols = ["chunk_id", "documento", "origen", "secciones", "motivo_descarte", "texto_original"]
    DESCARTADOS.write_text(json.dumps(descartados.select(cols).to_dicts(), ensure_ascii=False, indent=1),
                           encoding="utf-8")
    resumen = (descartados.group_by("motivo_descarte").len()
               .rename({"motivo_descarte": "motivo", "len": "chunks"})
               .vstack(pl.DataFrame({"motivo": ["QUEDAN"], "chunks": [limpios.height]},
                                    schema={"motivo": pl.String, "chunks": pl.UInt32}))
               .sort("chunks", descending=True))
    resumen.write_csv(RESUMEN)
    return resumen


# =================================================================== main
def main(modelo, sin_tokenizador):
    print("1. CARGA")
    df = cargar()
    print(f"   {df.height} chunks")

    print("\n2. EXPLORACIÓN")
    with pl.Config(tbl_rows=20):
        print(explorar(df))

    print("\n3. TRANSFORMACIÓN")
    df = arreglar_texto(df)
    df = marcar_descartes(df)
    limpios, descartados = separar(df)
    print(f"   se quedan {limpios.height}, se descartan {descartados.height}")

    print("\n4. INTEGRACIÓN")
    antes = limpios.height
    limpios = integrar(limpios)
    assert limpios.height <= antes, "el join con el inventario ha repetido chunks"
    print(f"   chunks sin etiqueta: {limpios.filter(pl.col('tipo_necesidad').is_null() | (pl.col('tipo_necesidad') == 'sin_etiqueta')).height}")

    print("\n5. DATASET FINAL")
    contar = crear_contador(modelo, sin_tokenizador)
    antes = limpios.height
    limpios = unir_pequenos(limpios, contar)
    print(f"   trozos pequeños unidos: {antes} -> {limpios.height} chunks")
    limpios = finalizar(limpios, contar)
    problemas = validar(limpios)
    resumen = guardar(limpios, descartados)
    print(resumen)
    print(f"   texto corregido en {limpios['texto_modificado'].sum()} chunks")
    print("   validación:", "OK" if not problemas else "; ".join(problemas))
    print(f"\nGuardado en {SALIDA}\nDescartados en {DESCARTADOS}\nResumen en {RESUMEN}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--modelo", default=MODELO_EMB)
    parser.add_argument("--sin-tokenizador", action="store_true")
    args = parser.parse_args()
    main(args.modelo, args.sin_tokenizador)