"""
benchmark_embeddings.py · Fase 0: Benchmark de modelos de embedding (DataMind / NEAE-NEE)
------------------------------------------------------------------------------------------
Compara los modelos de embedding propuestos en la Fase 0 sobre el corpus limpio
(`data/clean/chunks_limpios.json`) y persiste las colecciones en ChromaDB
(`benchmark/chroma_db/`) para poder reutilizarlas sin reindexar.

Modelos contemplados (seleccionables con `--modelos`):
  1. `qwen3-4b`         -> Qwen/Qwen3-Embedding-4B   (2560 dims · principal · instruccion en query)
  2. `bge-m3`           -> BAAI/bge-m3              (1024 dims · linea base · sin prefijos)
  3. `embeddinggemma-2` -> google/embeddinggemma-2  ( 768 dims · control ligero · solo texto, bf16/fp32)
  4. `qwen3-0.6b`       -> Qwen/Qwen3-Embedding-0.6B(1024 dims · opcional ligero · instruccion en query)

Modos de recuperacion evaluados por modelo:
  - `denso_puro`:        busqueda vectorial pura en ChromaDB.
  - `denso_filtrado`:    detecta `tipo_necesidad` con `config/diccionario_necesidades.csv`
                         y filtra por metadatos (con relleno global si la clase es pequena).
                         En Qwen, ademas, menciona la necesidad en la instruccion de la query.
  - `hibrido_bm25`:      denso (sin filtro) + BM25 clasico (sin stopwords ni stemming) con RRF
                         de pesos iguales. Se mantiene como linea base de la version anterior.
  - `hibrido_bm25_v2`:   denso (sin filtro) + BM25 con stopwords, stemming (si hay snowballstemmer)
                         y tokens de consulta sin duplicar; RRF con peso BM25 configurable.
  - `hibrido_filtrado_bm25_v2`: igual que el anterior, pero con filtro por necesidad en AMBAS ramas.
  - Solo Qwen (ablation de `denso_filtrado`, que mezcla dos cambios):
      `denso_filtro_sin_instruccion`  -> filtro con la query base.
      `denso_instruccion_sin_filtro`  -> instruccion enriquecida sin filtro.

Metricas:
  - Chunk:      Recall@5, Recall@10, Hit@10, MRR@10, nDCG@10.
  - Documento:  DocHit@10.
  - Desbalance AACC: % de chunks `altas_capacidades` en el top-10 de las consultas NO-AACC.
  - Eficiencia: indexacion (s), latencia por consulta (ms, media y mediana), VRAM pico (GiB).
  - Estadistica: IC95% por bootstrap (agrupando por `par_id`) y diferencias pareadas.

Cambios respecto a la version anterior:
  1. VRAM: el modelo anterior se libera de verdad antes de cargar el siguiente (antes seguia
     referenciado desde main() y su memoria contaminaba el pico del modelo siguiente).
  2. Latencia: todos los modos incluyen el coste de CODIFICAR la consulta (antes los modos
     filtrado/hibrido de bge-m3 y Gemma reutilizaban el vector y solo median Chroma). Se
     desglosa en codificacion + busqueda, hay calentamiento previo y se reporta la mediana.
  3. Cache: la coleccion de ChromaDB guarda una huella (hash) del texto formateado y de los
     metadatos; si cambia el corpus (p. ej. por el scrubbing) se reindexa aunque el numero
     de chunks sea el mismo.
  4. BM25 mejorado (stopwords, stemming, RRF ponderado) y modo hibrido con filtro.
  5. Ablation filtro vs instruccion en Qwen.
  6. Intervalos de confianza y comparaciones pareadas (resumen_ic.csv, comparaciones_pareadas.csv).

Dependencias extra opcional (recomendado): pip install snowballstemmer

Uso:
  python benchmark/embedding/benchmark_embeddings.py
  python benchmark/embedding/benchmark_embeddings.py --modelos bge-m3 qwen3-0.6b
  python benchmark/embedding/benchmark_embeddings.py --modelos qwen3-4b --reindexar
  python benchmark/embedding/benchmark_embeddings.py --solo-denso --top-k 10
  python benchmark/embedding/benchmark_embeddings.py --peso-bm25 0.3 --modelo-referencia embeddinggemma-2

Para medir la VRAM sin ningun tipo de interferencia, lanza un proceso por modelo
(`--modelos <uno>`), y fusiona despues los CSV si lo necesitas.
"""

from __future__ import annotations

import argparse
import csv
import gc
import hashlib
import json
import math
import re
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import chromadb
import numpy as np
import polars as pl
import torch
from rank_bm25 import BM25Okapi
from sentence_transformers import SentenceTransformer

try:  # stemming opcional para la rama lexica mejorada (pip install snowballstemmer)
    import snowballstemmer

    _STEMMER_ES = snowballstemmer.stemmer("spanish")
except ImportError:
    _STEMMER_ES = None

# ==============================================================================
# 1. RUTAS Y CONSTANTES DEL PROYECTO
# ==============================================================================
RAIZ = Path(__file__).resolve().parent.parent.parent
RUTA_CHUNKS = RAIZ / "data" / "clean" / "chunks_limpios.json"
RUTA_DICCIONARIO = RAIZ / "config" / "diccionario_necesidades.csv"
RUTA_PREGUNTAS = Path(__file__).resolve().parent / "preguntas_eval.json"
DIR_CHROMA = RAIZ / "benchmark" / "chroma_db"
DIR_RESULTADOS = Path(__file__).resolve().parent / "resultados"

GIB = 1024**3

# Instruccion base recomendada para Qwen3-Embedding en este dominio (solo en consultas).
INSTRUCCION_QWEN_BASE = (
    "Dada la pregunta de un docente, recupera fragmentos de guías de atención "
    "a la diversidad que la respondan"
)

# Stopwords en español ya normalizadas (minusculas y sin tildes), para la rama BM25 v2.
STOPWORDS_ES: frozenset[str] = frozenset(
    """
    a al algo algun alguna algunas alguno algunos ante antes aqui asi aun aunque cada como con
    contra cual cuales cuando cuanto cuantos cuanta cuantas de del desde donde e el ella ellas
    ello ellos en entre era eran es esa esas ese eso esos esta estan estar estas este esto estos
    fue fueron ha han hasta hay la las le les lo los mas me mi mis mucho muchos muy ni no nos o os
    otra otras otro otros para pero poco por porque que quien quienes se sea sean ser si sin sobre
    su sus tambien tanto te tiene tienen todo todos tu tus un una unas uno unos y ya
    puede pueden debe deben
    """.split()
)

# Modos de ablation que solo tienen sentido en modelos con instruccion en la query.
MODOS_ABLATION_QWEN = ("denso_filtro_sin_instruccion", "denso_instruccion_sin_filtro")


# ==============================================================================
# 2. DEFINICION DE MODELOS Y SUS REQUISITOS DE FORMATO
# ==============================================================================
@dataclass(frozen=True)
class ConfigModelo:
    """Parametros especificos de cada familia de embedding (formato, dtype, coleccion)."""

    clave: str
    repo_hf: str
    coleccion_chroma: str
    dimension: int
    tipo_formato: str  # "qwen_instruct" | "sin_prefijo" | "gemma2"
    solo_texto_gemma2: bool = False
    padding_izquierda: bool = False


CATALOGO_MODELOS: dict[str, ConfigModelo] = {
    "qwen3-4b": ConfigModelo(
        clave="qwen3-4b",
        repo_hf="Qwen/Qwen3-Embedding-4B",
        coleccion_chroma="neae_qwen3_4b",
        dimension=2560,
        tipo_formato="qwen_instruct",
        padding_izquierda=True,
    ),
    "bge-m3": ConfigModelo(
        clave="bge-m3",
        repo_hf="BAAI/bge-m3",
        coleccion_chroma="neae_bge_m3",
        dimension=1024,
        tipo_formato="sin_prefijo",
    ),
    "embeddinggemma-2": ConfigModelo(
        clave="embeddinggemma-2",
        repo_hf="google/embeddinggemma-2",
        coleccion_chroma="neae_embeddinggemma_2",
        dimension=768,
        tipo_formato="gemma2",
        solo_texto_gemma2=True,
    ),
    "qwen3-0.6b": ConfigModelo(
        clave="qwen3-0.6b",
        repo_hf="Qwen/Qwen3-Embedding-0.6B",
        coleccion_chroma="neae_qwen3_0_6b",
        dimension=1024,
        tipo_formato="qwen_instruct",
        padding_izquierda=True,
    ),
}


# ==============================================================================
# 3. UTILIDADES DE TEXTO, DICCIONARIO Y FORMATEO DE ENTRADAS
# ==============================================================================
def normalizar_texto(texto: str) -> str:
    """Pasa a minusculas y elimina tildes/puntuacion para comparar terminos y tokenizar BM25."""
    sin_tildes = "".join(
        c for c in unicodedata.normalize("NFKD", texto.lower()) if not unicodedata.combining(c)
    )
    return " ".join(re.findall(r"[a-z0-9ñ]+", sin_tildes))


def tokenizar_bm25(texto: str) -> list[str]:
    """Tokenizacion sencilla en minusculas y sin tildes (BM25 clasico, linea base)."""
    return normalizar_texto(texto).split()


def tokenizar_bm25_v2(texto: str) -> list[str]:
    """Tokenizacion mejorada: sin stopwords en español y, si esta disponible, con stemming."""
    tokens = [t for t in normalizar_texto(texto).split() if t not in STOPWORDS_ES]
    if _STEMMER_ES is not None:
        tokens = _STEMMER_ES.stemWords(tokens)
    return tokens


def cargar_diccionario_necesidades(ruta: Path) -> list[dict[str, Any]]:
    """
    Lee config/diccionario_necesidades.csv y prepara patrones de coincidencia.
    Sirve para dos cosas:
      1) Detectar `tipo_necesidad` en la consulta para filtrar en ChromaDB.
      2) Expandir siglas y sinonimos al lanzar la rama lexica BM25.
    """
    entradas: list[dict[str, Any]] = []
    with open(ruta, encoding="utf-8", newline="") as f:
        for fila in csv.DictReader(f):
            sinonimos = [s.strip() for s in fila["sinonimos"].split("|") if s.strip()]
            terminos = [fila["nombre"].strip()] + sinonimos
            entradas.append(
                {
                    "tipo_necesidad": fila["tipo_necesidad"].strip(),
                    "nombre": fila["nombre"].strip(),
                    "terminos": terminos,
                    "terminos_norm": [normalizar_texto(t) for t in terminos if normalizar_texto(t)],
                }
            )
    return entradas


def analizar_consulta_con_diccionario(
    consulta: str, diccionario: list[dict[str, Any]]
) -> tuple[str | None, str | None, str]:
    """
    Busca en la consulta terminos del diccionario de necesidades.
    Devuelve:
      - `tipo_necesidad` detectado (o None si no coincide ninguno especifico)
      - `nombre_necesidad` legible (o None)
      - `consulta_expandida` con los sinonimos anadidos para reforzar BM25
    """
    q_norm = f" {normalizar_texto(consulta)} "
    coincidencias: list[dict[str, Any]] = []

    for entrada in diccionario:
        if entrada["tipo_necesidad"] == "general":
            continue
        for term_norm in entrada["terminos_norm"]:
            # Coincidencia por palabra/frase completa para evitar falsos positivos parciales
            if f" {term_norm} " in q_norm:
                coincidencias.append(entrada)
                break

    if len(coincidencias) == 1:
        hit = coincidencias[0]
        expansion = " ".join(hit["terminos"])
        return hit["tipo_necesidad"], hit["nombre"], f"{consulta} {expansion}"

    if len(coincidencias) > 1:
        # Si coinciden varias necesidades, expandimos todas para BM25 pero no forzamos un unico filtro
        expansion = " ".join(t for hit in coincidencias for t in hit["terminos"])
        return None, None, f"{consulta} {expansion}"

    return None, None, consulta


def formatear_documento(chunk: dict[str, Any], cfg: ConfigModelo) -> str:
    """
    Prepara el texto del chunk segun los requisitos obligatorios de cada modelo:
      - Qwen3-Embedding: `texto_contexto` sin instruccion (la instruccion solo va en queries).
      - bge-m3:          `texto_contexto` sin prefijo.
      - EmbeddingGemma 2:`title: <titulo> | text: <texto_contexto>`.
    """
    texto = chunk["texto_contexto"]
    if cfg.tipo_formato == "gemma2":
        titulo = (chunk.get("titulo_documento") or "none").strip()
        return f"title: {titulo} | text: {texto}"
    return texto


def formatear_consulta(
    consulta: str, cfg: ConfigModelo, nombre_necesidad: str | None = None
) -> str:
    """
    Prepara la consulta segun los requisitos de cada modelo:
      - Qwen3-Embedding: `Instruct: <tarea>\\nQuery:<consulta>`.
                         Si se detecto necesidad en el diccionario, la menciona en la instruccion.
      - bge-m3:          consulta directa sin prefijos.
      - EmbeddingGemma 2:`task: search result | query: <consulta>`.
    """
    if cfg.tipo_formato == "qwen_instruct":
        instruccion = INSTRUCCION_QWEN_BASE
        if nombre_necesidad:
            instruccion = (
                f"Dada la pregunta de un docente sobre {nombre_necesidad}, recupera "
                "fragmentos de guías de atención a la diversidad que la respondan"
            )
        return f"Instruct: {instruccion}\nQuery:{consulta}"
    if cfg.tipo_formato == "gemma2":
        return f"task: search result | query: {consulta}"
    return consulta


# ==============================================================================
# 4. CARGA DEL CORPUS E INDICES LEXICOS BM25
# ==============================================================================
def cargar_corpus(ruta_chunks: Path) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Carga chunks_limpios.json y crea un mapa rapido chunk_id -> chunk."""
    with open(ruta_chunks, encoding="utf-8") as f:
        chunks = json.load(f)
    por_id = {c["chunk_id"]: c for c in chunks}
    return chunks, por_id


def preparar_metadato_chroma(chunk: dict[str, Any]) -> dict[str, str | int | float | bool]:
    """
    Convierte los metadatos del chunk a tipos primitivos aceptados por ChromaDB
    (str, int, float o bool; no admite listas ni None).
    """
    paginas = chunk.get("paginas") or []
    return {
        "doc_id": str(chunk.get("doc_id") or ""),
        "documento": str(chunk.get("documento") or ""),
        "titulo_documento": str(chunk.get("titulo_documento") or ""),
        "origen": str(chunk.get("origen") or ""),
        "tipo_necesidad": str(chunk.get("tipo_necesidad") or ""),
        "nombre_necesidad": str(chunk.get("nombre_necesidad") or ""),
        "subtipo": str(chunk.get("subtipo") or ""),
        "tipo_documento": str(chunk.get("tipo_documento") or ""),
        "organismo": str(chunk.get("organismo") or ""),
        "publico": str(chunk.get("publico") or ""),
        "sensible": bool(chunk.get("sensible", False)),
        "secciones": str(chunk.get("secciones") or ""),
        "paginas": ",".join(str(p) for p in paginas),
        "parte": int(chunk.get("parte") or 1),
        "partes_total": int(chunk.get("partes_total") or 1),
        "n_tokens": int(chunk.get("n_tokens") or 0),
    }


@dataclass
class IndiceBM25:
    """Indice lexico BM25 con su tokenizador y el tipo_necesidad de cada chunk (para filtrar)."""

    bm25: BM25Okapi
    ids: list[str]
    tipos: list[str]
    tokenizador: Callable[[str], list[str]]


def construir_indice_bm25(
    chunks: list[dict[str, Any]], tokenizador: Callable[[str], list[str]]
) -> IndiceBM25:
    """Construye un indice BM25 sobre `texto_contexto` con el tokenizador indicado."""
    tokens_corpus = [tokenizador(c["texto_contexto"]) for c in chunks]
    return IndiceBM25(
        bm25=BM25Okapi(tokens_corpus),
        ids=[c["chunk_id"] for c in chunks],
        tipos=[str(c.get("tipo_necesidad") or "") for c in chunks],
        tokenizador=tokenizador,
    )


# ==============================================================================
# 5. CARGA DEL MODELO DE EMBEDDING E INDEXACION EN CHROMADB
# ==============================================================================
def resolver_dispositivo(dispositivo: str) -> str:
    """Elige CUDA si esta disponible (o segun --dispositivo) y avisa si corre en CPU."""
    if dispositivo == "auto":
        return "cuda" if torch.cuda.is_available() else "cpu"
    return dispositivo


def cargar_modelo_embedding(cfg: ConfigModelo, dispositivo: str) -> SentenceTransformer:
    """
    Instancia el SentenceTransformer respetando las particularidades de cada familia:
      - En GPU usa `bfloat16` (ahorra VRAM y evita NaN en EmbeddingGemma 2, que falla en fp16).
      - En CPU usa `float32` (seguro y compatible en CPU para todos los modelos).
      - En EmbeddingGemma 2 desactiva los encoders de vision y audio (`config_kwargs`),
        cargando unicamente el backbone de texto (~270M parametros).
      - En Qwen3-Embedding fija `padding_side='left'` en el tokenizador tras cargar.
    """
    dtype = torch.bfloat16 if dispositivo == "cuda" else torch.float32
    model_kwargs: dict[str, Any] = {"dtype": dtype}
    config_kwargs: dict[str, Any] = {}

    if cfg.solo_texto_gemma2:
        config_kwargs["vision_config"] = None
        config_kwargs["audio_config"] = None

    print(
        f"\n[Modelo] Cargando {cfg.repo_hf} en {dispositivo} (dtype={dtype}, "
        f"solo_texto={cfg.solo_texto_gemma2})..."
    )
    kwargs_st: dict[str, Any] = {
        "device": dispositivo,
        "model_kwargs": model_kwargs,
    }
    if config_kwargs:
        kwargs_st["config_kwargs"] = config_kwargs

    modelo = SentenceTransformer(cfg.repo_hf, **kwargs_st)
    if cfg.padding_izquierda and getattr(modelo, "tokenizer", None) is not None:
        modelo.tokenizer.padding_side = "left"
    return modelo


def codificar_textos(
    modelo: SentenceTransformer, textos: list[str], batch_size: int, mostrar_progreso: bool = False
) -> np.ndarray:
    """
    Genera embeddings normalizados (L2=1) y comprueba que no aparezcan NaN
    (proteccion explicita frente al bug de fp16 documentado en EmbeddingGemma 2).
    """
    vectores = modelo.encode(
        textos,
        batch_size=batch_size,
        normalize_embeddings=True,
        show_progress_bar=mostrar_progreso,
        convert_to_numpy=True,
    )
    vectores = np.asarray(vectores, dtype=np.float32)
    if np.isnan(vectores).any():
        raise RuntimeError(
            "Se detectaron valores NaN en los embeddings. Verifica que el modelo no este "
            "corriendo en float16 (usa bfloat16 o float32)."
        )
    return vectores


def ms_desde(t0: float) -> float:
    """Milisegundos transcurridos desde `t0` (time.perf_counter)."""
    return (time.perf_counter() - t0) * 1000.0


def codificar_consulta_cronometrada(
    modelo: SentenceTransformer, texto_consulta: str
) -> tuple[list[float], float]:
    """Codifica una consulta y devuelve (vector, milisegundos de codificacion)."""
    t0 = time.perf_counter()
    vector = codificar_textos(modelo, [texto_consulta], batch_size=1)[0].tolist()
    return vector, ms_desde(t0)


def calcular_huella_indice(
    cfg: ConfigModelo,
    ids: list[str],
    textos_doc: list[str],
    metadatos: list[dict[str, Any]],
) -> str:
    """
    Hash del contenido que realmente se indexa (texto formateado + metadatos + modelo).
    Permite detectar cambios de corpus (p. ej. scrubbing) aunque el numero de chunks no cambie.
    """
    h = hashlib.sha256()
    h.update(f"{cfg.repo_hf}|{cfg.tipo_formato}|{cfg.dimension}".encode("utf-8"))
    for cid, texto, meta in zip(ids, textos_doc, metadatos):
        h.update(cid.encode("utf-8"))
        h.update(b"\x00")
        h.update(texto.encode("utf-8"))
        h.update(b"\x00")
        h.update(json.dumps(meta, sort_keys=True, ensure_ascii=False).encode("utf-8"))
        h.update(b"\x01")
    return h.hexdigest()


def obtener_o_crear_coleccion(
    cliente_chroma: chromadb.PersistentClient,
    cfg: ConfigModelo,
    chunks: list[dict[str, Any]],
    modelo: SentenceTransformer,
    batch_size: int,
    reindexar: bool,
) -> tuple[chromadb.Collection, float, bool]:
    """
    Obtiene la coleccion persistente en `benchmark/chroma_db/`.
    Solo la reutiliza si coinciden el numero de chunks Y la huella del contenido indexado.
    Devuelve `(coleccion, segundos_indexacion, reutilizada)`.
    """
    ids = [c["chunk_id"] for c in chunks]
    textos_doc = [formatear_documento(c, cfg) for c in chunks]
    metadatos = [preparar_metadato_chroma(c) for c in chunks]
    huella = calcular_huella_indice(cfg, ids, textos_doc, metadatos)

    existentes = {getattr(c, "name", c) for c in cliente_chroma.list_collections()}
    if cfg.coleccion_chroma in existentes and not reindexar:
        coleccion = cliente_chroma.get_collection(cfg.coleccion_chroma)
        huella_previa = (coleccion.metadata or {}).get("hash_corpus")
        if coleccion.count() == len(chunks) and huella_previa == huella:
            print(
                f"[ChromaDB] Reutilizando coleccion existente '{cfg.coleccion_chroma}' "
                f"({coleccion.count()} chunks, huella coincide) en {DIR_CHROMA}"
            )
            return coleccion, 0.0, True
        if coleccion.count() != len(chunks):
            motivo = f"tiene {coleccion.count()} chunks y se esperaban {len(chunks)}"
        elif huella_previa:
            motivo = "el contenido indexado ha cambiado (huella distinta)"
        else:
            motivo = "no tiene huella (coleccion creada con una version anterior del script)"
        print(f"[ChromaDB] La coleccion '{cfg.coleccion_chroma}' se reindexara: {motivo}.")

    if cfg.coleccion_chroma in existentes:
        cliente_chroma.delete_collection(cfg.coleccion_chroma)

    coleccion = cliente_chroma.create_collection(
        name=cfg.coleccion_chroma,
        metadata={
            "hnsw:space": "cosine",
            "modelo_hf": cfg.repo_hf,
            "dimension": cfg.dimension,
            "hash_corpus": huella,
        },
    )

    t0 = time.perf_counter()
    vectores = codificar_textos(modelo, textos_doc, batch_size=batch_size, mostrar_progreso=True)
    documentos_chroma = [c["texto_contexto"] for c in chunks]

    # Insertar en lotes para no superar limites internos de SQLite/ChromaDB
    tam_lote = 250
    for ini in range(0, len(chunks), tam_lote):
        fin = ini + tam_lote
        coleccion.add(
            ids=ids[ini:fin],
            embeddings=vectores[ini:fin].tolist(),
            documents=documentos_chroma[ini:fin],
            metadatas=metadatos[ini:fin],
        )

    segundos = time.perf_counter() - t0
    print(
        f"[ChromaDB] Coleccion '{cfg.coleccion_chroma}' indexada: "
        f"{coleccion.count()} chunks ({vectores.shape[1]} dims) en {segundos:.2f} s"
    )
    return coleccion, segundos, False


# ==============================================================================
# 6. MODOS DE RECUPERACION
# ==============================================================================
def consultar_chroma(
    coleccion: chromadb.Collection,
    vector_query: list[float],
    top_k: int,
    where: dict[str, Any] | None = None,
) -> list[str]:
    """Ejecuta consulta vectorial en ChromaDB y devuelve la lista ordenada de chunk_ids."""
    kwargs: dict[str, Any] = {
        "query_embeddings": [vector_query],
        "n_results": top_k,
    }
    if where:
        kwargs["where"] = where
    res = coleccion.query(**kwargs)
    return list(res["ids"][0]) if res["ids"] else []


def rellenar_sin_duplicados(primeros: list[str], resto: list[str], n: int) -> list[str]:
    """Completa `primeros` con elementos de `resto` (sin duplicar) hasta llegar a `n`."""
    salida = list(primeros)
    vistos = set(salida)
    for cid in resto:
        if len(salida) >= n:
            break
        if cid not in vistos:
            salida.append(cid)
            vistos.add(cid)
    return salida


def buscar_denso(
    coleccion: chromadb.Collection,
    vector: list[float],
    n: int,
    tipo_necesidad: str | None = None,
) -> list[str]:
    """
    Busqueda vectorial, opcionalmente filtrada por `tipo_necesidad`.
    Si la clase tiene menos de `n` chunks (ej. PAS=1, CIL=2) se completa con el ranking global.
    """
    if not tipo_necesidad:
        return consultar_chroma(coleccion, vector, top_k=n)
    ids = consultar_chroma(coleccion, vector, top_k=n, where={"tipo_necesidad": tipo_necesidad})
    if len(ids) < n:
        ids = rellenar_sin_duplicados(ids, consultar_chroma(coleccion, vector, top_k=n), n)
    return ids


def candidatos_bm25(
    indice: IndiceBM25,
    tokens_consulta: list[str],
    n: int,
    tipo_necesidad: str | None = None,
) -> list[str]:
    """
    Top-n de chunk_ids por BM25 (solo score > 0). Con `tipo_necesidad`, prioriza los de esa
    clase y completa con el ranking global si no hay suficientes.
    """
    if not tokens_consulta:
        return []
    scores = indice.bm25.get_scores(tokens_consulta)
    orden = np.argsort(scores)[::-1]
    positivos = [indice.ids[i] for i in orden if scores[i] > 0]
    if not tipo_necesidad:
        return positivos[:n]
    en_clase = [indice.ids[i] for i in orden if scores[i] > 0 and indice.tipos[i] == tipo_necesidad][:n]
    if len(en_clase) >= n:
        return en_clase
    return rellenar_sin_duplicados(en_clase, positivos, n)


def fusion_rrf(
    rankings: list[list[str]],
    k_rrf: int = 60,
    top_k: int = 10,
    pesos: list[float] | None = None,
) -> list[str]:
    """
    Reciprocal Rank Fusion (RRF), opcionalmente ponderada por ranking. Combina rankings
    sin depender de escalas de puntuacion incompatibles (coseno vs BM25).
    """
    pesos = pesos if pesos is not None else [1.0] * len(rankings)
    puntuaciones: dict[str, float] = {}
    for ranking, peso in zip(rankings, pesos):
        for pos, cid in enumerate(ranking, start=1):
            puntuaciones[cid] = puntuaciones.get(cid, 0.0) + peso / (k_rrf + pos)
    ordenados = sorted(puntuaciones.items(), key=lambda x: x[1], reverse=True)
    return [cid for cid, _ in ordenados[:top_k]]


def recuperar_por_modos(
    pregunta: dict[str, Any],
    cfg: ConfigModelo,
    modelo: SentenceTransformer,
    coleccion: chromadb.Collection,
    indice_clasico: IndiceBM25 | None,
    indice_v2: IndiceBM25 | None,
    diccionario: list[dict[str, Any]],
    top_k: int,
    top_candidatos: int,
    peso_bm25: float,
    solo_denso: bool,
) -> dict[str, tuple[list[str], float, float]]:
    """
    Ejecuta los modos de recuperacion configurados para una pregunta.
    Devuelve `{modo: (chunk_ids_top_k, ms_codificacion, ms_busqueda)}`.
    La latencia de cada modo incluye SIEMPRE la codificacion de la consulta que ese modo usa
    (la base o la enriquecida con la instruccion), mas el analisis del diccionario si lo usa.
    """
    consulta = pregunta["consulta"]
    resultados: dict[str, tuple[list[str], float, float]] = {}

    # 1) Denso puro (sin informacion del diccionario)
    vec_base, ms_enc_base = codificar_consulta_cronometrada(
        modelo, formatear_consulta(consulta, cfg, nombre_necesidad=None)
    )
    t0 = time.perf_counter()
    ids = buscar_denso(coleccion, vec_base, top_k)
    resultados["denso_puro"] = (ids, ms_enc_base, ms_desde(t0))

    if solo_denso:
        return resultados

    # Analisis con diccionario_necesidades.csv (para filtro, instruccion y expansion BM25)
    t0 = time.perf_counter()
    tipo_det, nombre_det, consulta_exp = analizar_consulta_con_diccionario(consulta, diccionario)
    ms_dic = ms_desde(t0)

    es_qwen = cfg.tipo_formato == "qwen_instruct"
    if nombre_det and es_qwen:
        vec_det, ms_enc_det = codificar_consulta_cronometrada(
            modelo, formatear_consulta(consulta, cfg, nombre_necesidad=nombre_det)
        )
    else:
        vec_det, ms_enc_det = vec_base, ms_enc_base

    # 2) Denso filtrado (+ instruccion enriquecida en Qwen)
    t0 = time.perf_counter()
    ids = buscar_denso(coleccion, vec_det, top_k, tipo_det)
    resultados["denso_filtrado"] = (ids, ms_enc_det, ms_dic + ms_desde(t0))

    # 2b) Ablation (solo Qwen): separa el efecto del filtro del de la instruccion
    if es_qwen:
        t0 = time.perf_counter()
        ids = buscar_denso(coleccion, vec_base, top_k, tipo_det)
        resultados["denso_filtro_sin_instruccion"] = (ids, ms_enc_base, ms_dic + ms_desde(t0))

        t0 = time.perf_counter()
        ids = buscar_denso(coleccion, vec_det, top_k)
        resultados["denso_instruccion_sin_filtro"] = (ids, ms_enc_det, ms_dic + ms_desde(t0))

    # 3) Hibrido clasico (linea base): denso sin filtro + BM25 sin stopwords, RRF de pesos iguales
    if indice_clasico is not None:
        t0 = time.perf_counter()
        cand_denso = buscar_denso(coleccion, vec_det, top_candidatos)
        cand_bm25 = candidatos_bm25(
            indice_clasico, indice_clasico.tokenizador(consulta_exp), top_candidatos
        )
        ids = fusion_rrf([cand_denso, cand_bm25], top_k=top_k)
        resultados["hibrido_bm25"] = (ids, ms_enc_det, ms_dic + ms_desde(t0))

    if indice_v2 is not None:
        pesos = [1.0, peso_bm25]

        # 4) Hibrido v2: BM25 con stopwords/stemming/tokens unicos; RRF ponderado
        t0 = time.perf_counter()
        tokens_v2 = list(dict.fromkeys(indice_v2.tokenizador(consulta_exp)))
        cand_denso = buscar_denso(coleccion, vec_det, top_candidatos)
        cand_bm25 = candidatos_bm25(indice_v2, tokens_v2, top_candidatos)
        ids = fusion_rrf([cand_denso, cand_bm25], top_k=top_k, pesos=pesos)
        resultados["hibrido_bm25_v2"] = (ids, ms_enc_det, ms_dic + ms_desde(t0))

        # 5) Hibrido v2 con filtro por necesidad en ambas ramas
        t0 = time.perf_counter()
        tokens_v2 = list(dict.fromkeys(indice_v2.tokenizador(consulta_exp)))
        cand_denso = buscar_denso(coleccion, vec_det, top_candidatos, tipo_det)
        cand_bm25 = candidatos_bm25(indice_v2, tokens_v2, top_candidatos, tipo_det)
        ids = fusion_rrf([cand_denso, cand_bm25], top_k=top_k, pesos=pesos)
        resultados["hibrido_filtrado_bm25_v2"] = (ids, ms_enc_det, ms_dic + ms_desde(t0))

    return resultados


# ==============================================================================
# 7. CALCULO DE METRICAS (Recall@k, MRR, nDCG@10, DocHit@10, Desbalance AACC)
# ==============================================================================
def recall_en_k(recuperados: list[str], relevantes: set[str], k: int) -> float:
    """Fraccion de elementos relevantes recuperados dentro del top-k."""
    if not relevantes:
        return 0.0
    hits = sum(1 for cid in recuperados[:k] if cid in relevantes)
    return hits / len(relevantes)


def hit_en_k(recuperados: list[str], relevantes: set[str], k: int) -> float:
    """1.0 si al menos un elemento relevante aparece en el top-k, 0.0 en caso contrario."""
    return 1.0 if any(cid in relevantes for cid in recuperados[:k]) else 0.0


def mrr_en_k(recuperados: list[str], relevantes: set[str], k: int) -> float:
    """Mean Reciprocal Rank: 1 / posicion del primer chunk relevante."""
    for pos, cid in enumerate(recuperados[:k], start=1):
        if cid in relevantes:
            return 1.0 / pos
    return 0.0


def ndcg_en_k(recuperados: list[str], relevantes: set[str], k: int) -> float:
    """Normalized Discounted Cumulative Gain (relevancia binaria) en top-k."""
    if not relevantes:
        return 0.0
    dcg = 0.0
    for pos, cid in enumerate(recuperados[:k], start=1):
        if cid in relevantes:
            dcg += 1.0 / math.log2(pos + 1)
    ideal_hits = min(len(relevantes), k)
    idcg = sum(1.0 / math.log2(pos + 1) for pos in range(1, ideal_hits + 1))
    return dcg / idcg if idcg > 0 else 0.0


def evaluar_pregunta(
    pregunta: dict[str, Any],
    recuperados: list[str],
    chunks_por_id: dict[str, dict[str, Any]],
    top_k: int,
) -> dict[str, Any]:
    """Calcula todas las metricas de recuperacion para una pregunta concreta."""
    relevantes_chunks = set(pregunta["chunks_relevantes"])
    relevantes_docs = set(pregunta["docs_relevantes"])
    docs_recuperados = [chunks_por_id[cid]["doc_id"] for cid in recuperados[:top_k]]

    # Desbalance AACC: solo se mide cuando la pregunta NO es sobre altas_capacidades
    aacc_en_top_k: float | None = None
    if pregunta.get("tipo_necesidad_esperado") != "altas_capacidades":
        n_aacc = sum(
            1
            for cid in recuperados[:top_k]
            if chunks_por_id[cid]["tipo_necesidad"] == "altas_capacidades"
        )
        aacc_en_top_k = n_aacc / max(len(recuperados[:top_k]), 1)

    return {
        "recall_5": recall_en_k(recuperados, relevantes_chunks, 5),
        "recall_10": recall_en_k(recuperados, relevantes_chunks, min(10, top_k)),
        "hit_10": hit_en_k(recuperados, relevantes_chunks, min(10, top_k)),
        "doc_hit_10": hit_en_k(docs_recuperados, relevantes_docs, min(10, top_k)),
        "mrr_10": mrr_en_k(recuperados, relevantes_chunks, min(10, top_k)),
        "ndcg_10": ndcg_en_k(recuperados, relevantes_chunks, min(10, top_k)),
        "pct_aacc_no_aacc": aacc_en_top_k,
    }


def resumir_metricas(filas_detalle: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Agrupa las metricas medias por (modelo, modo) con Polars."""
    df = pl.DataFrame(filas_detalle, infer_schema_length=None)
    resumen = (
        df.group_by(["modelo", "repo_hf", "dimension", "modo"], maintain_order=True)
        .agg(
            pl.len().alias("n_preguntas"),
            pl.col("recall_5").mean().round(4).alias("Recall@5"),
            pl.col("recall_10").mean().round(4).alias("Recall@10"),
            pl.col("hit_10").mean().round(4).alias("Hit@10"),
            pl.col("doc_hit_10").mean().round(4).alias("DocHit@10"),
            pl.col("mrr_10").mean().round(4).alias("MRR@10"),
            pl.col("ndcg_10").mean().round(4).alias("nDCG@10"),
            pl.col("pct_aacc_no_aacc")
            .cast(pl.Float64)
            .drop_nulls()
            .mean()
            .round(4)
            .alias("AACC_desbalance@10"),
            pl.col("latencia_ms").mean().round(1).alias("latencia_ms"),
            pl.col("latencia_ms").median().round(1).alias("latencia_mediana_ms"),
            pl.col("latencia_codificacion_ms").median().round(1).alias("lat_codif_mediana_ms"),
            pl.col("latencia_busqueda_ms").median().round(1).alias("lat_busqueda_mediana_ms"),
            pl.col("segundos_indexacion").first().round(2).alias("indexacion_s"),
            pl.col("vram_pico_gib").first().alias("vram_pico_gib"),
        )
    )
    return resumen.to_dicts()


def imprimir_desglose_categorias(filas_detalle: list[dict[str, Any]], modo: str = "denso_puro") -> None:
    """Muestra por consola el nDCG@10 y Recall@10 por categoria (siglas, ausentes, partidas...)."""
    sub = [f for f in filas_detalle if f["modo"] == modo]
    if not sub:
        return
    df = pl.DataFrame(sub, infer_schema_length=None)
    tabla = (
        df.group_by(["modelo", "categoria"], maintain_order=True)
        .agg(
            pl.len().alias("n"),
            pl.col("recall_10").mean().round(3).alias("Recall@10"),
            pl.col("doc_hit_10").mean().round(3).alias("DocHit@10"),
            pl.col("ndcg_10").mean().round(3).alias("nDCG@10"),
        )
        .sort(["categoria", "modelo"])
    )
    print(f"\n=== Desglose por categoria ({modo}) ===")
    print(tabla)


# ==============================================================================
# 8. ESTADISTICA: INTERVALOS BOOTSTRAP Y COMPARACIONES PAREADAS
# ==============================================================================
METRICAS_ESTADISTICA = ("recall_10", "hit_10", "mrr_10", "ndcg_10")


def elegir_modelo_referencia(filas: list[dict[str, Any]], solicitado: str | None) -> str:
    """Modelo de referencia para las comparaciones: el indicado o el mejor nDCG en denso_puro."""
    if solicitado:
        return solicitado
    modo = "denso_puro" if any(f["modo"] == "denso_puro" for f in filas) else filas[0]["modo"]
    acumulado: dict[str, list[float]] = {}
    for f in filas:
        if f["modo"] == modo:
            acumulado.setdefault(f["modelo"], []).append(f["ndcg_10"])
    return max(acumulado, key=lambda m: sum(acumulado[m]) / len(acumulado[m]))


def _estructura_clusters(filas: list[dict[str, Any]]) -> tuple[list[str], np.ndarray, int]:
    """
    Agrupa las preguntas en clusters (preguntas de un mismo `par_id` van juntas porque no son
    independientes; las demas forman su propio cluster). Devuelve (preguntas, cluster_de_cada_una, n).
    """
    cluster_de: dict[str, str] = {}
    for f in filas:
        cluster_de.setdefault(f["pregunta_id"], f.get("par_id") or f["pregunta_id"])
    preguntas = list(cluster_de)
    etiquetas = {e: i for i, e in enumerate(dict.fromkeys(cluster_de.values()))}
    idx = np.array([etiquetas[cluster_de[p]] for p in preguntas])
    return preguntas, idx, len(etiquetas)


def _pesos_bootstrap(idx_cluster: np.ndarray, n_clusters: int, n_boot: int, semilla: int) -> np.ndarray:
    """Matriz (n_boot, n_preguntas) con cuantas veces entra cada pregunta en cada remuestreo."""
    rng = np.random.default_rng(semilla)
    sorteo = rng.integers(0, n_clusters, size=(n_boot, n_clusters))
    conteo = np.zeros((n_boot, n_clusters))
    for b in range(n_boot):
        conteo[b] = np.bincount(sorteo[b], minlength=n_clusters)
    return conteo[:, idx_cluster]


def calcular_estadistica(
    filas: list[dict[str, Any]],
    modelo_ref: str,
    n_boot: int,
    semilla: int = 0,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Devuelve (filas_ic, filas_comparaciones).
      - IC95% bootstrap (por clusters) de cada metrica para cada (modelo, modo).
      - Diferencias pareadas A - B con IC95%: entre modelos (mismo modo, frente al modelo de
        referencia) y entre modos (mismo modelo, frente a denso_puro). Se marca si el IC excluye 0.
    """
    preguntas, idx, n_cl = _estructura_clusters(filas)
    pesos = _pesos_bootstrap(idx, n_cl, n_boot, semilla)
    totales = pesos.sum(axis=1)

    valores: dict[tuple[str, str], dict[str, np.ndarray]] = {}
    por_clave: dict[tuple[str, str], dict[str, dict[str, float]]] = {}
    for f in filas:
        por_clave.setdefault((f["modelo"], f["modo"]), {})[f["pregunta_id"]] = {
            m: f[m] for m in METRICAS_ESTADISTICA
        }
    for clave, por_preg in por_clave.items():
        valores[clave] = {
            m: np.array([por_preg[p][m] for p in preguntas], dtype=float) for m in METRICAS_ESTADISTICA
        }

    def intervalo(v: np.ndarray) -> tuple[float, float, float]:
        medias_boot = (pesos @ v) / totales
        lo, hi = np.percentile(medias_boot, [2.5, 97.5])
        return float(v.mean()), float(lo), float(hi)

    filas_ic: list[dict[str, Any]] = []
    for (modelo, modo), mets in valores.items():
        for m in METRICAS_ESTADISTICA:
            media, lo, hi = intervalo(mets[m])
            filas_ic.append(
                {
                    "modelo": modelo,
                    "modo": modo,
                    "metrica": m,
                    "media": round(media, 4),
                    "ic95_inf": round(lo, 4),
                    "ic95_sup": round(hi, 4),
                }
            )

    modelos = list(dict.fromkeys(k[0] for k in valores))
    modos = list(dict.fromkeys(k[1] for k in valores))
    pares: list[tuple[str, str, tuple[str, str], tuple[str, str]]] = []
    for modo in modos:
        for m in modelos:
            if m != modelo_ref and (m, modo) in valores and (modelo_ref, modo) in valores:
                pares.append(("entre_modelos", f"{m} vs {modelo_ref} [{modo}]", (m, modo), (modelo_ref, modo)))
    if "denso_puro" in modos:
        for m in modelos:
            for modo in modos:
                if modo != "denso_puro" and (m, modo) in valores and (m, "denso_puro") in valores:
                    pares.append(("entre_modos", f"{m}: {modo} vs denso_puro", (m, modo), (m, "denso_puro")))

    filas_comp: list[dict[str, Any]] = []
    for grupo, etiqueta, a, b in pares:
        for met in METRICAS_ESTADISTICA:
            dif = valores[a][met] - valores[b][met]
            media, lo, hi = intervalo(dif)
            filas_comp.append(
                {
                    "grupo": grupo,
                    "comparacion": etiqueta,
                    "metrica": met,
                    "dif_media_A_menos_B": round(media, 4),
                    "ic95_inf": round(lo, 4),
                    "ic95_sup": round(hi, 4),
                    "ic_excluye_0": bool(lo > 0 or hi < 0),
                }
            )
    return filas_ic, filas_comp


# ==============================================================================
# 9. ORQUESTACION PRINCIPAL
# ==============================================================================
def liberar_memoria() -> None:
    """
    Recolecta basura y vacia la cache de CUDA. OJO: para que el modelo se libere de verdad,
    quien lo creo debe hacer antes `del modelo` (borrar su ultima referencia).
    """
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.synchronize()
        torch.cuda.empty_cache()


def parsear_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Benchmark Fase 0 de embeddings sobre chunks_limpios.json con ChromaDB."
    )
    parser.add_argument(
        "--modelos",
        nargs="+",
        default=list(CATALOGO_MODELOS.keys()),
        choices=list(CATALOGO_MODELOS.keys()) + ["todos"],
        help="Modelos a evaluar (por defecto: todos los del doc).",
    )
    parser.add_argument(
        "--reindexar",
        action="store_true",
        help="Recalcula los embeddings y recrea las colecciones en benchmark/chroma_db/.",
    )
    parser.add_argument(
        "--solo-denso",
        action="store_true",
        help="Evalua unicamente busqueda densa pura (omite filtro por diccionario y BM25).",
    )
    parser.add_argument("--top-k", type=int, default=10, help="Top-k de chunks a evaluar (def: 10).")
    parser.add_argument(
        "--top-candidatos",
        type=int,
        default=40,
        help="Numero de candidatos por rama en modo hibrido (def: 40; doc: 30-50).",
    )
    parser.add_argument(
        "--peso-bm25",
        type=float,
        default=0.5,
        help="Peso de la rama BM25 en el RRF de los modos hibrido_*_v2 (def: 0.5; el denso pesa 1.0).",
    )
    parser.add_argument(
        "--warmup",
        type=int,
        default=3,
        help="Consultas de calentamiento antes de medir latencias (def: 3).",
    )
    parser.add_argument(
        "--n-bootstrap",
        type=int,
        default=2000,
        help="Remuestreos bootstrap para los intervalos de confianza (def: 2000).",
    )
    parser.add_argument(
        "--modelo-referencia",
        choices=list(CATALOGO_MODELOS.keys()),
        default=None,
        help="Modelo frente al que se comparan los demas (def: el de mejor nDCG en denso_puro).",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=0,
        help="Batch size de codificacion (0 = automatico: 32 en GPU, 16 en CPU).",
    )
    parser.add_argument(
        "--dispositivo",
        default="auto",
        choices=["auto", "cuda", "cpu"],
        help="Dispositivo de ejecucion (def: auto).",
    )
    parser.add_argument(
        "--preguntas",
        type=Path,
        default=RUTA_PREGUNTAS,
        help="Ruta al JSON con preguntas y ground truth.",
    )
    parser.add_argument(
        "--chroma-dir",
        type=Path,
        default=DIR_CHROMA,
        help="Directorio persistente para guardar ChromaDB (def: benchmark/chroma_db).",
    )
    return parser.parse_args()


def main() -> None:
    args = parsear_args()
    modelos_elegidos = (
        list(CATALOGO_MODELOS.keys()) if "todos" in args.modelos else list(dict.fromkeys(args.modelos))
    )
    dispositivo = resolver_dispositivo(args.dispositivo)
    usa_cuda = dispositivo == "cuda" and torch.cuda.is_available()
    batch_size = args.batch_size if args.batch_size > 0 else (32 if dispositivo == "cuda" else 16)
    pl.Config.set_tbl_rows(100)
    pl.Config.set_tbl_cols(-1)

    print(f"Dispositivo activo: {dispositivo} | Batch size: {batch_size}")
    if dispositivo == "cpu":
        print(
            "[Aviso] No hay GPU CUDA activa. Los modelos de 4B en CPU seran muy lentos; "
            "para pruebas rapidas en CPU usa `--modelos bge-m3 qwen3-0.6b`."
        )
    if len(modelos_elegidos) > 1 and usa_cuda:
        print(
            "[Nota] La VRAM se mide con el modelo anterior ya liberado. Aun asi, para cifras "
            "100% limpias lanza un proceso por modelo (`--modelos <uno>`)."
        )

    # 1. Cargar corpus limpio, diccionario de necesidades y bateria de preguntas
    chunks, chunks_por_id = cargar_corpus(RUTA_CHUNKS)
    diccionario = cargar_diccionario_necesidades(RUTA_DICCIONARIO)
    with open(args.preguntas, encoding="utf-8") as f:
        preguntas = json.load(f)["preguntas"]

    print(
        f"Corpus cargado: {len(chunks)} chunks | Preguntas: {len(preguntas)} | "
        f"ChromaDB: {args.chroma_dir}"
    )

    # 2. Indices BM25 (clasico y v2), una sola vez
    indice_clasico: IndiceBM25 | None = None
    indice_v2: IndiceBM25 | None = None
    if not args.solo_denso:
        indice_clasico = construir_indice_bm25(chunks, tokenizar_bm25)
        indice_v2 = construir_indice_bm25(chunks, tokenizar_bm25_v2)
        if _STEMMER_ES is None:
            print(
                "[Aviso] snowballstemmer no esta instalado: BM25 v2 usara stopwords pero NO stemming "
                "(pip install snowballstemmer)."
            )

    # 3. Cliente persistente de ChromaDB
    args.chroma_dir.mkdir(parents=True, exist_ok=True)
    DIR_RESULTADOS.mkdir(parents=True, exist_ok=True)
    cliente_chroma = chromadb.PersistentClient(path=str(args.chroma_dir))

    filas_detalle: list[dict[str, Any]] = []
    registros_completos: list[dict[str, Any]] = []

    # 4. Bucle principal: un modelo cada vez, indexar en ChromaDB y evaluar todas las preguntas
    for clave in modelos_elegidos:
        cfg = CATALOGO_MODELOS[clave]

        liberar_memoria()
        base_gib = 0.0
        if usa_cuda:
            torch.cuda.reset_peak_memory_stats()
            base_gib = torch.cuda.memory_allocated() / GIB
            if base_gib > 0.25:
                print(
                    f"[Aviso] Quedan {base_gib:.2f} GiB asignados antes de cargar {clave}; "
                    "se restan del pico de VRAM."
                )

        modelo = cargar_modelo_embedding(cfg, dispositivo)
        inicio_filas = len(filas_detalle)
        try:
            coleccion, seg_indexacion, reutilizada = obtener_o_crear_coleccion(
                cliente_chroma=cliente_chroma,
                cfg=cfg,
                chunks=chunks,
                modelo=modelo,
                batch_size=batch_size,
                reindexar=args.reindexar,
            )
            if reutilizada:
                print(
                    "[Aviso] Coleccion reutilizada: indexacion_s=0 y el pico de VRAM de "
                    f"{clave} NO incluye la fase de indexacion (usa --reindexar para medirla)."
                )

            # Calentamiento: kernels CUDA, caches y primera consulta a Chroma fuera de la medida
            for _ in range(max(args.warmup, 0)):
                vec_w, _ = codificar_consulta_cronometrada(
                    modelo, formatear_consulta(preguntas[0]["consulta"], cfg)
                )
                consultar_chroma(coleccion, vec_w, top_k=args.top_k)

            for preg in preguntas:
                res_modos = recuperar_por_modos(
                    pregunta=preg,
                    cfg=cfg,
                    modelo=modelo,
                    coleccion=coleccion,
                    indice_clasico=indice_clasico,
                    indice_v2=indice_v2,
                    diccionario=diccionario,
                    top_k=args.top_k,
                    top_candidatos=args.top_candidatos,
                    peso_bm25=args.peso_bm25,
                    solo_denso=args.solo_denso,
                )
                for modo, (ids_top, ms_enc, ms_busq) in res_modos.items():
                    metricas = evaluar_pregunta(preg, ids_top, chunks_por_id, args.top_k)
                    fila = {
                        "modelo": cfg.clave,
                        "repo_hf": cfg.repo_hf,
                        "dimension": cfg.dimension,
                        "modo": modo,
                        "pregunta_id": preg["id"],
                        "categoria": preg["categoria"],
                        "par_id": preg.get("par_id"),
                        "latencia_ms": round(ms_enc + ms_busq, 2),
                        "latencia_codificacion_ms": round(ms_enc, 2),
                        "latencia_busqueda_ms": round(ms_busq, 2),
                        "segundos_indexacion": seg_indexacion,
                        "vram_pico_gib": None,  # se rellena al terminar el modelo
                        **metricas,
                    }
                    filas_detalle.append(fila)
                    registros_completos.append(
                        {
                            **fila,
                            "consulta": preg["consulta"],
                            "chunks_relevantes": preg["chunks_relevantes"],
                            "top_k_recuperados": [
                                {
                                    "chunk_id": cid,
                                    "doc_id": chunks_por_id[cid]["doc_id"],
                                    "documento": chunks_por_id[cid]["documento"],
                                    "tipo_necesidad": chunks_por_id[cid]["tipo_necesidad"],
                                    "secciones": chunks_por_id[cid]["secciones"],
                                }
                                for cid in ids_top
                            ],
                        }
                    )
        finally:
            # Borrar la ultima referencia al modelo ANTES de vaciar la cache de CUDA
            del modelo
            liberar_memoria()

        # Pico de VRAM del modelo (indexacion + consultas), medido tras haberlo liberado
        if usa_cuda:
            pico = round(torch.cuda.max_memory_allocated() / GIB - base_gib, 2)
            for k in range(inicio_filas, len(filas_detalle)):
                filas_detalle[k]["vram_pico_gib"] = pico
                registros_completos[k]["vram_pico_gib"] = pico

    # 5. Guardar resumen CSV + detalle JSON e imprimir comparativa
    resumen = resumir_metricas(filas_detalle)
    df_resumen = pl.DataFrame(resumen, infer_schema_length=None).sort(
        ["modo", "nDCG@10"], descending=[False, True]
    )
    ruta_csv = DIR_RESULTADOS / "resumen_benchmark.csv"
    ruta_json = DIR_RESULTADOS / "detalle_consultas.json"

    df_resumen.write_csv(ruta_csv)
    with open(ruta_json, "w", encoding="utf-8") as f:
        json.dump(registros_completos, f, ensure_ascii=False, indent=2)

    print("\n================ RESUMEN BENCHMARK EMBEDDINGS ================")
    print(df_resumen)
    imprimir_desglose_categorias(filas_detalle, modo="denso_puro")

    # 6. Estadistica: IC95% bootstrap (por clusters de par_id) y comparaciones pareadas
    modelo_ref = elegir_modelo_referencia(filas_detalle, args.modelo_referencia)
    filas_ic, filas_comp = calcular_estadistica(filas_detalle, modelo_ref, args.n_bootstrap)
    df_ic = pl.DataFrame(filas_ic)
    df_comp = pl.DataFrame(filas_comp) if filas_comp else None
    ruta_ic = DIR_RESULTADOS / "resumen_ic.csv"
    ruta_comp = DIR_RESULTADOS / "comparaciones_pareadas.csv"
    df_ic.write_csv(ruta_ic)
    if df_comp is not None:
        df_comp.write_csv(ruta_comp)

    print(f"\n=== IC95% bootstrap de nDCG@10 (clusters por par_id, {args.n_bootstrap} remuestreos) ===")
    print(df_ic.filter(pl.col("metrica") == "ndcg_10").drop("metrica").sort(["modo", "media"], descending=[False, True]))
    if df_comp is not None:
        print(f"\n=== Diferencias pareadas en nDCG@10 (A - B; referencia entre modelos: {modelo_ref}) ===")
        print(df_comp.filter(pl.col("metrica") == "ndcg_10").drop("metrica"))
        print("Una diferencia solo es fiable si `ic_excluye_0` es true; con pocas preguntas casi nunca lo sera.")

    print(
        f"\nResultados guardados en:\n  - {ruta_csv}\n  - {ruta_json}\n  - {ruta_ic}\n"
        f"  - {ruta_comp}\n  - ChromaDB: {args.chroma_dir}"
    )


if __name__ == "__main__":
    main()
