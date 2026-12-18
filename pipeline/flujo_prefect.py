"""
flujo_prefect.py · Pipeline de preparación de datos NEAE orquestado con Prefect
----------------------------------------------------------------------------------
Convierte los scripts 01-06 en un flow de Prefect. Cada fase es una task:

  flow preparacion_datos
  ├── scraping            (00)  vuelve a descargar Inklusiogunea cada SCRAPING_CADA días · reintentos
  ├── inventario          (01)  qué archivos hay en data/raw y cuáles son nuevos
  ├── convertir           (02)  Docling / OCR / qwen3.5            · reintentos
  ├── clasificar_imagenes (02b) Clef-flash                         · reintentos
  ├── extraer_imagenes    (02c) qwen3.5                            · reintentos
  ├── trocear             (03)  HybridChunker
  ├── subflow limpieza    (04)  las 5 fases del enunciado
      ├── carga
      ├── euskera               traduce con qwen los chunks nuevos en euskera (si Ollama responde)
      ├── exploracion
      ├── transformacion
      ├── integracion
      └── dataset_final         si la validación falla, el flow falla · informe de calidad
  ├── embeddings          (05)  pplx-embed-context, incremental    · reintentos
  ├── cargar_elastic      (06)  índice neae-chunks, incremental    · reintentos
  └── publicar_kafka      (07)  productor: eventos nuevo/modificado/borrado -> topic neae.eventos · reintentos

Si falla Elasticsearch, Kafka se publica igualmente (PostgreSQL no depende de Elastic) y el flow
termina como fallido al final. Los vectores ya están guardados en data/vectors: la próxima
ejecución los sube aunque no haya cambios.

Los scripts no cambian: las tasks llaman a sus funciones. Solo se procesan los documentos
nuevos (02, 02b, 02c); el troceo y la limpieza se rehacen enteros porque son rápidos.

Además de los documentos nuevos (o modificados: nuevo contenido = nuevo hash = nuevo doc_id),
cada ejecución detecta:
  - documentos retirados de data/raw            -> rehace troceo y limpieza
  - documentos que vuelven a data/raw            -> rehace troceo y limpieza
    (se compara con data/reports/estado_pipeline.json, que guarda los documentos
     con los que se hizo el último dataset)
  - archivos sin etiqueta                        -> no se procesan hasta etiquetarlos
  - cambios en config/*.csv                      -> rehace troceo y limpieza
  - forzar_ruta.csv con otra ruta                -> vuelve a convertir esos documentos
  - decision_imagenes.csv cambiado               -> extrae las imágenes marcadas como "extraer"
Si no hay nada de eso, termina sin hacer nada.
Cada ejecución queda registrada en data/reports/ejecuciones_pipeline.csv.

Scraping (00): la web de Inklusiogunea cambia poco, así que no se descarga cada noche, sino
cuando han pasado SCRAPING_CADA días desde el último scraping (la fecha de _indice.csv).
Las páginas que no han cambiado no se reescriben; las nuevas o cambiadas las detecta el 01
como documentos nuevos y siguen el pipeline normal. Si la web no responde, se avisa y el
pipeline sigue con lo que ya había. Para cambiar la frecuencia, cambia SCRAPING_CADA.

Uso (desde la raíz del repo):
  python pipeline/flujo_prefect.py                     una ejecución
  python pipeline/flujo_prefect.py --desde trocear     sin convertir (p. ej. tras cambiar umbrales)
  python pipeline/flujo_prefect.py --doc 47576d905d1c  reprocesar estos doc_id
  python pipeline/flujo_prefect.py --todo              reprocesar todo (lento)
  python pipeline/flujo_prefect.py --servir            ejecución programada cada noche
  python pipeline/flujo_prefect.py --sin-kafka         sin publicar en Kafka (si no está arrancado)
  python pipeline/flujo_prefect.py --scraping          hacer el scraping ahora, aunque no toque
  python pipeline/flujo_prefect.py --sin-elastic       sin cargar en Elasticsearch
  python pipeline/flujo_prefect.py --sin-embeddings    sin vectores ni Elasticsearch
  python pipeline/flujo_prefect.py --desde embeddings  solo vectores + Elasticsearch (p. ej. tras cambiar el modelo)
"""
from datetime import datetime
from pathlib import Path
import argparse
import importlib.util
import json
import sys
import time

import polars as pl
from prefect import flow, task, get_run_logger
from prefect.artifacts import create_markdown_artifact, create_table_artifact
from prefect.cache_policies import NO_CACHE

RAIZ = Path(__file__).resolve().parent.parent
SCRIPTS = RAIZ / "scripts"
REPORTS = RAIZ / "data" / "reports"
INVENTARIO = REPORTS / "inventario.csv"
CONVERSION = REPORTS / "conversion.csv"
INTERIM = RAIZ / "data" / "interim"
IMAGENES = REPORTS / "imagenes.csv"
IMAGENES_EXTRAIDAS = REPORTS / "imagenes_extraidas.csv"
EJECUCIONES = REPORTS / "ejecuciones_pipeline.csv"
CONFIG = RAIZ / "config"
FORZAR_RUTA = CONFIG / "forzar_ruta.csv"
DECISION_IMAGENES = CONFIG / "decision_imagenes.csv"
LIMPIOS = RAIZ / "data" / "clean" / "chunks_limpios.json"
VECTORES = RAIZ / "data" / "vectors" / "chunks_vectores.jsonl"
ESTADO = REPORTS / "estado_pipeline.json"   # documentos con los que se hizo el último dataset
INDICE_WEB = RAIZ / "data" / "raw" / "web" / "inklusiogunea" / "_indice.csv"   # lo escribe el 00

PASOS = ["inventario", "trocear", "limpieza", "embeddings"]     # valores posibles de --desde
CRON = "0 2 * * *"                                # ejecución programada: todos los días a las 2:00
SCRAPING_CADA = 7                                 # días entre scrapings de Inklusiogunea


# =================================================================== utilidades
def documentos_actuales(solo_incluidos=False):
    """Documentos que deben estar en el dataset: incluidos, con etiqueta y convertidos sin error.
    Con solo_incluidos=True, no mira si están convertidos."""
    inv = pl.read_csv(INVENTARIO)
    incluidos = set(inv.filter((pl.col("decision") == "incluir") & ~sin_etiqueta())["doc_id"])
    if solo_incluidos or not CONVERSION.exists():
        return incluidos
    convertidos = set(pl.read_csv(CONVERSION, infer_schema_length=None)
                      .filter(pl.col("estado") != "error")["doc_id"])
    return incluidos & convertidos


def guardar_estado():
    ESTADO.write_text(json.dumps({"fecha": datetime.now().isoformat(timespec="seconds"),
                                  "documentos": sorted(documentos_actuales())},
                                 ensure_ascii=False, indent=1), encoding="utf-8")


def sin_etiqueta():
    """Documentos que el 01 no ha podido etiquetar (vacío o 'sin_etiqueta')."""
    return pl.col("tipo_necesidad").is_null() | (pl.col("tipo_necesidad") == "sin_etiqueta")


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


# =================================================================== task 00
def toca_scraping():
    """True si nunca se ha hecho el scraping o han pasado SCRAPING_CADA días desde el último."""
    if not INDICE_WEB.exists():
        return True
    dias = (time.time() - INDICE_WEB.stat().st_mtime) / 86400
    return dias >= SCRAPING_CADA


@task(name="00 scraping", retries=2, retry_delay_seconds=300)
def scraping():
    """Si la web no responde, el 00 lanza un error y Prefect lo reintenta."""
    filas = script("00_scraping_inklusiogunea").scrapear()
    return len(filas)


# =================================================================== tasks 01-03
@task(name="01 inventario")
def inventario(todo, docs):
    """Ejecuta el 01 y devuelve los doc_id a procesar (nuevos, con error antes, o pedidos)."""
    log = get_run_logger()
    script("01_inventario").main(RAIZ / "data" / "raw")
    incluidos = pl.read_csv(INVENTARIO).filter(pl.col("decision") == "incluir")

    # Los documentos sin etiqueta NO se procesan: entrarían en el dataset sin tipo_necesidad.
    # Se avisa y se procesan en cuanto alguien añada su carpeta a config/etiquetas.csv.
    pendientes = incluidos.filter(sin_etiqueta())
    if pendientes.height:
        log.warning("%d archivos sin etiqueta: no se procesan hasta añadirlos a "
                    "config/etiquetas.csv -> %s", pendientes.height,
                    pendientes["ruta_limpia"].to_list())
    incluidos = incluidos.filter(~sin_etiqueta())

    if todo:
        return incluidos["doc_id"].to_list()
    if docs:
        return [d for d in docs if d in incluidos["doc_id"].to_list()]
    hechos = []
    if CONVERSION.exists():
        # convertido = sin error Y con su archivo en data/interim. conversion.csv está en git y
        # el .json puede faltar (otro equipo lo convirtió y no lo subió): entonces se reconvierte.
        convertidos = pl.read_csv(CONVERSION, infer_schema_length=None).filter(pl.col("estado") != "error")
        sin_archivo = [f["doc_id"] for f in convertidos.select("doc_id", "archivo_interim").to_dicts()
                       if not (INTERIM / f"{f['archivo_interim']}.json").exists()]
        if sin_archivo:
            log.warning("%d documentos convertidos sin su archivo en data/interim: se vuelven a "
                        "convertir -> %s", len(sin_archivo), sin_archivo)
        hechos = [d for d in convertidos["doc_id"].to_list() if d not in sin_archivo]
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

    # 2. documentos con los que se hizo el último dataset vs. los que hay ahora
    incluidos = documentos_actuales(solo_incluidos=True)
    actuales = documentos_actuales()
    if not ESTADO.exists():
        cambios["motivos"].append("no hay registro del último dataset (estado_pipeline.json)")
    else:
        anteriores = set(json.loads(ESTADO.read_text(encoding="utf-8"))["documentos"])
        if anteriores - actuales:
            cambios["motivos"].append(f"documentos retirados: {sorted(anteriores - actuales)}")
        if actuales - anteriores:
            cambios["motivos"].append(f"documentos que no estaban en el dataset: "
                                      f"{sorted(actuales - anteriores)}")

    # 3. documentos con una ruta forzada distinta de la que se usó al convertirlos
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


@task(name="04.1b euskera", cache_policy=NO_CACHE)
def euskera(df):
    """Añade a config/euskera_chunks.csv los chunks nuevos en euskera y los traduce con qwen.
    Si Ollama no responde, solo los añade: el 04 los descarta y el informe de calidad lo avisa."""
    logger = get_run_logger()
    revisar = script("revisar_euskera")
    traducir = None
    try:
        import ollama
        ollama.list()
        traducir = script("02d_traducir_euskera").traducir
    except Exception as e:                                        # noqa: BLE001
        logger.warning(f"Ollama no responde ({e}): los chunks en euskera nuevos se quedan sin traducir")
    filas = revisar.actualizar(traducir=traducir, chunks=df)
    sin_revisar = [f["chunk_id"] for f in filas if not f["revisado_por"]]
    if sin_revisar:
        logger.info(f"{len(sin_revisar)} chunks en euskera sin revisar a mano en config/euskera_chunks.csv")
    return len(filas)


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
    create_markdown_artifact(key="calidad-dataset", description="Informe de calidad del dataset",
                             markdown=L.CALIDAD.with_suffix(".md").read_text(encoding="utf-8"))
    for aviso in json.loads(L.CALIDAD.read_text(encoding="utf-8"))["avisos"]:
        get_run_logger().warning(aviso)
    return final.height


@flow(name="04 limpieza", log_prints=True)
def limpieza(sin_tokenizador=False):
    df = carga()
    euskera(df)
    exploracion(df)
    limpios, descartados = transformacion(df)
    limpios = integracion(limpios)
    return dataset_final(limpios, descartados, sin_tokenizador)


# =================================================================== 05 embeddings y 06 Elasticsearch
def vectores_pendientes():
    """Hay chunks limpios más nuevos que los vectores (p. ej. el 05 falló en una ejecución anterior)."""
    return LIMPIOS.exists() and (not VECTORES.exists()
                                 or VECTORES.stat().st_mtime < LIMPIOS.stat().st_mtime)


@task(name="05 embeddings", retries=1, retry_delay_seconds=60, cache_policy=NO_CACHE)
def embeddings():
    """
    Vectores de los chunks limpios. Es incremental: solo calcula los chunks nuevos o cambiados.
    Si falla, data/vectors no se toca (el 05 escribe a un temporal y lo renombra al final).
    """
    resumen = script("05_embeddings").generar()
    create_table_artifact(key="embeddings", description="Vectores de los chunks (EmbeddingGemma 2)",
                          table=[{"dato": k, "valor": resumen[k]} for k in
                                 ("modelo", "dimensiones", "chunks", "calculados", "reutilizados",
                                  "eliminados", "segundos")])
    return resumen


@task(name="06 cargar en Elasticsearch", retries=2, retry_delay_seconds=60, cache_policy=NO_CACHE)
def cargar_elastic():
    """
    Sincroniza el índice neae-chunks con data/vectors (incremental). El índice tiene que existir
    (se crea en Kibana) y la conexión se configura en el .env (ES_URL, ES_API_KEY, ES_CA_CERT).
    """
    try:
        resumen = script("06_cargar_elastic").cargar()
    except SystemExit as e:
        # el script para con SystemExit si no conecta o la carga no cuadra: para Prefect,
        # un error normal (así se reintenta y se marca la task en rojo, sin tumbar el flow)
        raise RuntimeError(str(e)) from None
    create_table_artifact(key="elasticsearch", description="Carga en Elasticsearch",
                          table=[{"dato": k, "valor": resumen[k]} for k in
                                 ("indice", "chunks_indice", "indexados", "borrados", "segundos")])
    return resumen


# =================================================================== 07 Kafka
def productor_kafka():
    spec = importlib.util.spec_from_file_location("productor_eventos",
                                                  RAIZ / "kafka" / "productor_eventos.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@task(name="07 publicar en Kafka", retries=3, retry_delay_seconds=30)
def publicar_kafka():
    """
    Si Kafka no responde o no confirma algún mensaje, la task falla y se reintenta. El dataset
    de data/clean ya está guardado; como no se actualiza estado_kafka.json, la próxima
    ejecución vuelve a publicar.
    """
    from prefect.runtime import flow_run
    resumen = productor_kafka().publicar(ejecucion=flow_run.name)
    if resumen["publicado"]:
        create_table_artifact(key="kafka", description="Eventos publicados en Kafka",
                              table=[{"evento": e, "documentos": resumen[e]}
                                     for e in ("nuevo", "modificado", "borrado")])
    return resumen


# =================================================================== flow principal
@flow(name="preparacion-datos-neae", log_prints=True,
      on_completion=[registrar], on_failure=[registrar], on_crashed=[registrar])
def preparacion_datos(desde="inventario", todo=False, docs=None, sin_tokenizador=False,
                      kafka=True, vectores=True, elastic=True, forzar_scraping=False):
    log = get_run_logger()
    if desde not in PASOS:
        raise ValueError(f"--desde debe ser uno de {PASOS}")
    elastic = elastic and vectores            # sin vectores no hay nada que cargar

    def vectores_y_elastic(forzar=False):
        """05 y 06. Devuelve el estado de la task de Elasticsearch (o None si no se ha ejecutado)."""
        if vectores and (forzar or vectores_pendientes()):
            embeddings()
        if elastic:
            # return_state: si Elastic falla, el flow sigue (Kafka no depende de Elastic)
            return cargar_elastic(return_state=True)
        return None

    def comprobar_elastic(estado):
        if estado is not None and estado.is_failed():
            raise RuntimeError("La carga en Elasticsearch ha fallado (los vectores están guardados "
                               "en data/vectors y se subirán en la próxima ejecución)")

    procesados = []
    if desde == "inventario":
        if forzar_scraping or toca_scraping():
            try:
                scraping()
            except Exception as e:
                # sin la web no se para el pipeline: se sigue con las páginas que ya había
                log.warning("El scraping de Inklusiogunea ha fallado (%s): se usa lo ya descargado", e)
        ids = inventario(todo, docs)
        cambios = detectar_cambios()
        ids = sorted(set(ids) | set(cambios["reconvertir"]))
        if not ids and not cambios["motivos"]:
            log.info("No hay documentos nuevos ni cambios: no se rehace nada.")
            # una ejecución anterior pudo fallar en el 05, el 06 o Kafka: se reintenta lo pendiente.
            # El 05 solo se ejecuta si los vectores son más viejos que los chunks limpios; el 06
            # siempre (es barato: si el índice ya está al día no envía nada).
            estado_es = vectores_y_elastic()
            if kafka and productor_kafka().hay_pendiente():
                log.info("Hay una publicación en Kafka pendiente: se publica ahora.")
                publicar_kafka()
            comprobar_elastic(estado_es)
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

    n_chunks = None
    if desde != "embeddings":
        n_chunks = limpieza(sin_tokenizador)
        if desde in ("inventario", "trocear"):
            guardar_estado()          # solo si el troceo y la limpieza han ido bien

    estado_es = vectores_y_elastic(forzar=True)
    if kafka:
        publicar_kafka()
    comprobar_elastic(estado_es)

    create_markdown_artifact(key="resumen-preparacion", markdown=(
        f"## Preparación de datos NEAE\n\n"
        f"- Desde el paso: **{desde}**\n"
        f"- Documentos procesados en esta ejecución: **{len(procesados)}**\n"
        f"- Chunks en `data/clean/chunks_limpios.json`: **{n_chunks if n_chunks is not None else '(sin cambios)'}**\n"
        f"- Vectores: **{'sí' if vectores else 'no'}** · Elasticsearch: **{'sí' if elastic else 'no'}** · "
        f"Kafka: **{'sí' if kafka else 'no'}**\n"))
    return f"{n_chunks} chunks" if n_chunks is not None else "vectores actualizados"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--desde", choices=PASOS, default="inventario")
    parser.add_argument("--todo", action="store_true", help="reprocesar todos los documentos")
    parser.add_argument("--doc", nargs="+", help="reprocesar solo estos doc_id")
    parser.add_argument("--sin-tokenizador", action="store_true")
    parser.add_argument("--sin-kafka", action="store_true", help="no publicar en Kafka")
    parser.add_argument("--scraping", action="store_true",
                        help="hacer el scraping de Inklusiogunea ahora, aunque no toque")
    parser.add_argument("--sin-elastic", action="store_true", help="no cargar en Elasticsearch")
    parser.add_argument("--sin-embeddings", action="store_true",
                        help="no calcular vectores (tampoco carga en Elasticsearch)")
    parser.add_argument("--servir", action="store_true",
                        help=f"dejar el flow programado ({CRON}) y esperando ejecuciones")
    a = parser.parse_args()
    if a.servir:
        preparacion_datos.serve(name="nocturno", cron=CRON,
                                parameters={"sin_tokenizador": a.sin_tokenizador,
                                            "kafka": not a.sin_kafka,
                                            "vectores": not a.sin_embeddings,
                                            "elastic": not a.sin_elastic})
    else:
        preparacion_datos(desde=a.desde, todo=a.todo, docs=a.doc, sin_tokenizador=a.sin_tokenizador,
                          kafka=not a.sin_kafka, vectores=not a.sin_embeddings,
                          elastic=not a.sin_elastic, forzar_scraping=a.scraping)
