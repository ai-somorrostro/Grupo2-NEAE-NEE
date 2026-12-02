"""
flujo_prefect.py · Pipeline de preparación de datos NEAE orquestado con Prefect
----------------------------------------------------------------------------------
Convierte los scripts 01-04 en un flow de Prefect. Cada fase es una task:

  flow preparacion_datos
  ├── inventario          (01)  qué archivos hay en data/raw y cuáles son nuevos
  ├── convertir           (02)  Docling / OCR / qwen3.5            · reintentos
  ├── clasificar_imagenes (02b) Clef-flash                         · reintentos
  ├── extraer_imagenes    (02c) qwen3.5                            · reintentos
  ├── trocear             (03)  HybridChunker
  └── subflow limpieza    (04)  las 5 fases del enunciado
      ├── carga
      ├── exploracion
      ├── transformacion
      ├── integracion
      └── dataset_final         si la validación falla, el flow falla

Los scripts no cambian: las tasks llaman a sus funciones. Solo se procesan los documentos
nuevos (02, 02b, 02c); el troceo y la limpieza se rehacen enteros porque son rápidos.

Además de los documentos nuevos (o modificados: nuevo contenido = nuevo hash = nuevo doc_id),
cada ejecución detecta:
  - documentos retirados de data/raw            -> rehace troceo y limpieza
  - documentos convertidos pero sin trocear      -> rehace troceo y limpieza (p. ej. un PDF
                                                    que se quitó y se ha vuelto a poner)
  - cambios en config/*.csv                      -> rehace troceo y limpieza
  - forzar_ruta.csv con otra ruta                -> vuelve a convertir esos documentos
  - decision_imagenes.csv cambiado               -> extrae las imágenes marcadas como "extraer"
Si no hay nada de eso, termina sin hacer nada.
Cada ejecución queda registrada en data/reports/ejecuciones_pipeline.csv.

Uso (desde la raíz del repo):
  python pipeline/flujo_prefect.py                     una ejecución
  python pipeline/flujo_prefect.py --desde trocear     sin convertir (p. ej. tras cambiar umbrales)
  python pipeline/flujo_prefect.py --doc 47576d905d1c  reprocesar estos doc_id
  python pipeline/flujo_prefect.py --todo              reprocesar todo (lento)
  python pipeline/flujo_prefect.py --servir            ejecución programada cada noche
"""
from datetime import datetime
from pathlib import Path
import argparse
import importlib.util
import sys

import polars as pl
from prefect import flow, task, get_run_logger
from prefect.artifacts import create_markdown_artifact, create_table_artifact
from prefect.cache_policies import NO_CACHE

RAIZ = Path(__file__).resolve().parent.parent
SCRIPTS = RAIZ / "scripts"
REPORTS = RAIZ / "data" / "reports"
INVENTARIO = REPORTS / "inventario.csv"
CONVERSION = REPORTS / "conversion.csv"
IMAGENES = REPORTS / "imagenes.csv"
IMAGENES_EXTRAIDAS = REPORTS / "imagenes_extraidas.csv"
EJECUCIONES = REPORTS / "ejecuciones_pipeline.csv"
CONFIG = RAIZ / "config"
FORZAR_RUTA = CONFIG / "forzar_ruta.csv"
DECISION_IMAGENES = CONFIG / "decision_imagenes.csv"
LIMPIOS = RAIZ / "data" / "clean" / "chunks_limpios.json"
CHUNKS = RAIZ / "data" / "chunks" / "chunks.json"

PASOS = ["inventario", "trocear", "limpieza"]     # valores posibles de --desde
CRON = "0 2 * * *"                                # ejecución programada: todos los días a las 2:00


# =================================================================== utilidades
def script(nombre):
    """Carga scripts/<nombre>.py como módulo (los nombres empiezan por número: no vale import)."""
    if nombre in sys.modules:
        return sys.modules[nombre]
    spec = importlib.util.spec_from_file_location(nombre, SCRIPTS / f"{nombre}.py")
    modulo = importlib.util.module_from_spec(spec)
    sys.modules[nombre] = modulo
    spec.loader.exec_module(modulo)
    return modulo


class ConservarFilas:
    """
    02b y 02c reescriben su CSV solo con los documentos que procesan. Cuando se ejecutan para
    los documentos nuevos, esto guarda antes las filas del resto y las vuelve a juntar después.
    """
    def __init__(self, ruta, ids):
        self.ruta, self.ids = ruta, ids

    def __enter__(self):
        if self.ids is None:                     # se procesa todo: no hay nada que conservar
            self.antes = None
            return self
        self.antes = pl.read_csv(self.ruta, infer_schema_length=None) if self.ruta.exists() else None
        self.mtime = self.ruta.stat().st_mtime if self.ruta.exists() else None
        return self

    def __exit__(self, tipo_error, *_):
        if tipo_error or self.antes is None or not self.ruta.exists():
            return False
        if self.ruta.stat().st_mtime == self.mtime:        # el script no ha escrito nada
            return False
        nuevo = pl.read_csv(self.ruta, infer_schema_length=None)
        resto = self.antes.filter(~pl.col("doc_id").is_in(self.ids))
        pl.concat([resto, nuevo], how="diagonal_relaxed").write_csv(self.ruta)
        return False


def registrar(flow, flow_run, state):
    """Hook: añade una fila por ejecución a ejecuciones_pipeline.csv (también si falla)."""
    fila = pl.DataFrame({
        "fecha": [datetime.now().isoformat(timespec="seconds")],
        "ejecucion": [flow_run.name],
        "parametros": [str(flow_run.parameters)],
        "estado": [state.name],
        "mensaje": [(state.message or "")[:300]],
    })
    REPORTS.mkdir(parents=True, exist_ok=True)
    if EJECUCIONES.exists():
        fila = pl.concat([pl.read_csv(EJECUCIONES, infer_schema_length=None), fila],
                         how="diagonal_relaxed")
    fila.write_csv(EJECUCIONES)


# =================================================================== tasks 01-03
@task(name="01 inventario")
def inventario(todo, docs):
    """Ejecuta el 01 y devuelve los doc_id a procesar (nuevos, con error antes, o pedidos)."""
    log = get_run_logger()
    script("01_inventario").main(RAIZ / "data" / "raw")
    incluidos = pl.read_csv(INVENTARIO).filter(pl.col("decision") == "incluir")

    sin_etiqueta = incluidos.filter(pl.col("tipo_necesidad").is_null())["ruta_limpia"].to_list()
    if sin_etiqueta:
        log.warning("Archivos sin etiqueta (añádelos a config/etiquetas.csv): %s", sin_etiqueta)

    if todo:
        return incluidos["doc_id"].to_list()
    if docs:
        return [d for d in docs if d in incluidos["doc_id"].to_list()]
    hechos = []
    if CONVERSION.exists():
        hechos = (pl.read_csv(CONVERSION, infer_schema_length=None)
                  .filter(pl.col("estado") != "error")["doc_id"].to_list())
    nuevos = incluidos.filter(~pl.col("doc_id").is_in(hechos))["doc_id"].to_list()
    log.info("Documentos incluidos: %d · a procesar: %d", incluidos.height, len(nuevos))
    return nuevos


@task(name="01b detectar cambios")
def detectar_cambios():
    """
    Cambios que no son documentos nuevos pero que obligan a rehacer parte del pipeline.
    Devuelve {"motivos": [...], "reconvertir": [doc_id], "reextraer": bool}.
    """
    log = get_run_logger()
    cambios = {"motivos": [], "reconvertir": [], "reextraer": False}
    if not LIMPIOS.exists():
        cambios["motivos"].append("todavía no existe data/clean/chunks_limpios.json")
        return cambios
    hecho = LIMPIOS.stat().st_mtime

    # 1. configuración modificada después del último dataset limpio
    tocados = sorted(p.name for p in CONFIG.glob("*.csv") if p.stat().st_mtime > hecho)
    if tocados:
        cambios["motivos"].append(f"configuración modificada: {tocados}")
    if DECISION_IMAGENES.name in tocados:
        cambios["reextraer"] = True

    # 2. documentos que están en el dataset pero ya no en data/raw (borrados o sustituidos)
    incluidos = set(pl.read_csv(INVENTARIO).filter(pl.col("decision") == "incluir")["doc_id"])
    en_dataset = set(pl.read_json(LIMPIOS).get_column("doc_id")) if LIMPIOS.stat().st_size > 2 else set()
    retirados = sorted(en_dataset - incluidos)
    if retirados:
        cambios["motivos"].append(f"documentos retirados de data/raw: {retirados}")

    # 3. documentos ya convertidos que no están en el troceo (se quitaron y se han vuelto a
    #    poner, o el troceo anterior se hizo sin ellos)
    if CONVERSION.exists():
        convertidos = set(pl.read_csv(CONVERSION, infer_schema_length=None)
                          .filter(pl.col("estado") != "error")["doc_id"]) & incluidos
        troceados = set(pl.read_json(CHUNKS).get_column("doc_id")) if CHUNKS.exists() else set()
        sin_trocear = sorted(convertidos - troceados)
        if sin_trocear:
            cambios["motivos"].append(f"documentos convertidos sin trocear: {sin_trocear}")

    # 4. documentos con una ruta forzada distinta de la que se usó al convertirlos
    if FORZAR_RUTA.exists() and CONVERSION.exists():
        forzados = pl.read_csv(FORZAR_RUTA).select("doc_id", pl.col("ruta").alias("forzada"))
        usada = pl.read_csv(CONVERSION, infer_schema_length=None).select("doc_id", "ruta_conversion")
        distintos = (forzados.join(usada, on="doc_id")
                     .filter(pl.col("forzada") != pl.col("ruta_conversion"))
                     .filter(pl.col("doc_id").is_in(list(incluidos))))
        cambios["reconvertir"] = distintos["doc_id"].to_list()
        if cambios["reconvertir"]:
            cambios["motivos"].append(f"ruta forzada nueva: {cambios['reconvertir']}")

    for m in cambios["motivos"]:
        log.info("Cambio detectado: %s", m)
    return cambios


@task(name="02 convertir", retries=2, retry_delay_seconds=60)
def convertir(ids):
    """
    Si falla un documento, el 02 lo apunta como 'error' y sigue con el resto.
    Los reintentos son para fallos generales (Ollama caído, falta de memoria en la GPU...).
    """
    log = get_run_logger()
    script("02_convertir").main(todo=False, solo_ids=ids)
    tabla = pl.read_csv(CONVERSION, infer_schema_length=None).filter(pl.col("doc_id").is_in(ids))
    errores = tabla.filter(pl.col("estado") == "error")
    if errores.height:
        log.warning("%d documentos con error (se reintentarán en la próxima ejecución): %s",
                    errores.height, errores["doc_id"].to_list())
    create_table_artifact(key="conversion", description="Conversión de los documentos nuevos",
                          table=tabla.select("doc_id", "ruta_conversion", "estado",
                                             "palabras_docling", "segundos").to_dicts())
    return tabla.filter(pl.col("estado") != "error")["doc_id"].to_list()


@task(name="02b clasificar imágenes", retries=1, retry_delay_seconds=60)
def clasificar_imagenes(ids):
    with ConservarFilas(IMAGENES, ids):
        script("02b_clasificar_imagenes").main(solo_ids=ids, sin_modelo=False)


@task(name="02c extraer imágenes", retries=2, retry_delay_seconds=60)
def extraer_imagenes(ids):
    log = get_run_logger()
    with ConservarFilas(IMAGENES_EXTRAIDAS, ids):
        script("02c_extraer_imagenes").main(todo=False, solo_ids=ids)
    if IMAGENES.exists():
        tabla = pl.read_csv(IMAGENES, infer_schema_length=None)
        if ids is not None:
            tabla = tabla.filter(pl.col("doc_id").is_in(ids))
        revisar = tabla.filter(pl.col("decision") == "revisar").height
        if revisar:
            log.warning("%d imágenes en 'revisar': decide en config/decision_imagenes.csv "
                        "y vuelve a ejecutar con --doc", revisar)


@task(name="03 trocear")
def trocear():
    m = script("03_trocear")
    m.main(m.MODELO_EMB, m.MAX_TOKENS)


# =================================================================== subflow limpieza (04)
L = None


def limpieza_modulo():
    global L
    L = L or script("04_limpiar")
    return L


@task(name="04.1 carga", cache_policy=NO_CACHE)
def carga():
    return limpieza_modulo().cargar()


@task(name="04.2 exploración", cache_policy=NO_CACHE)
def exploracion(df):
    tabla = limpieza_modulo().explorar(df)
    create_table_artifact(key="exploracion", description="Problemas detectados antes de limpiar",
                          table=tabla.to_dicts())
    return tabla


@task(name="04.3 transformación", cache_policy=NO_CACHE)
def transformacion(df):
    L = limpieza_modulo()
    return L.separar(L.marcar_descartes(L.arreglar_texto(df)))


@task(name="04.4 integración", cache_policy=NO_CACHE)
def integracion(limpios):
    antes = limpios.height
    limpios = limpieza_modulo().integrar(limpios)
    if limpios.height > antes:
        raise ValueError("El join con el inventario ha repetido chunks (doc_id duplicado)")
    return limpios


@task(name="04.5 dataset final", cache_policy=NO_CACHE)
def dataset_final(limpios, descartados, sin_tokenizador):
    L = limpieza_modulo()
    contar = L.crear_contador(L.MODELO_EMB, sin_tokenizador)
    final = L.finalizar(L.unir_pequenos(limpios, contar), contar)
    problemas = L.validar(final)
    if problemas:
        # no se guarda nada: el dataset anterior de data/clean sigue siendo el bueno
        raise ValueError("Validación del dataset final: " + "; ".join(problemas))
    resumen = L.guardar(final, descartados)
    create_table_artifact(key="limpieza", description="Chunks descartados por motivo",
                          table=resumen.to_dicts())
    return final.height


@flow(name="04 limpieza", log_prints=True)
def limpieza(sin_tokenizador=False):
    df = carga()
    exploracion(df)
    limpios, descartados = transformacion(df)
    limpios = integracion(limpios)
    return dataset_final(limpios, descartados, sin_tokenizador)


# =================================================================== flow principal
@flow(name="preparacion-datos-neae", log_prints=True,
      on_completion=[registrar], on_failure=[registrar], on_crashed=[registrar])
def preparacion_datos(desde="inventario", todo=False, docs=None, sin_tokenizador=False):
    log = get_run_logger()
    if desde not in PASOS:
        raise ValueError(f"--desde debe ser uno de {PASOS}")

    procesados = []
    if desde == "inventario":
        ids = inventario(todo, docs)
        cambios = detectar_cambios()
        ids = sorted(set(ids) | set(cambios["reconvertir"]))
        if not ids and not cambios["motivos"]:
            log.info("No hay documentos nuevos ni cambios: no se rehace nada.")
            return "sin cambios"
        if ids:
            procesados = convertir(ids)
            if procesados:
                clasificar_imagenes(procesados)
                extraer_imagenes(procesados)
        if cambios["reextraer"]:
            extraer_imagenes(None)        # todas las marcadas como "extraer" (salta las ya hechas)

    if desde in ("inventario", "trocear"):
        trocear()

    n_chunks = limpieza(sin_tokenizador)

    create_markdown_artifact(key="resumen-preparacion", markdown=(
        f"## Preparación de datos NEAE\n\n"
        f"- Desde el paso: **{desde}**\n"
        f"- Documentos procesados en esta ejecución: **{len(procesados)}**\n"
        f"- Chunks en `data/clean/chunks_limpios.json`: **{n_chunks}**\n"))
    return f"{n_chunks} chunks"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--desde", choices=PASOS, default="inventario")
    parser.add_argument("--todo", action="store_true", help="reprocesar todos los documentos")
    parser.add_argument("--doc", nargs="+", help="reprocesar solo estos doc_id")
    parser.add_argument("--sin-tokenizador", action="store_true")
    parser.add_argument("--servir", action="store_true",
                        help=f"dejar el flow programado ({CRON}) y esperando ejecuciones")
    a = parser.parse_args()
    if a.servir:
        preparacion_datos.serve(name="nocturno", cron=CRON,
                                parameters={"sin_tokenizador": a.sin_tokenizador})
    else:
        preparacion_datos(desde=a.desde, todo=a.todo, docs=a.doc, sin_tokenizador=a.sin_tokenizador)