"""
benchmark_embeddings.py · Fase 0: Benchmark de modelos de embedding (DataMind / NEAE-NEE)
------------------------------------------------------------------------------------------
Compara los modelos de embedding propuestos en la Fase 0 sobre el corpus limpio
(`data/clean/chunks_limpios.json`, 1.202 chunks) y persiste las colecciones en
ChromaDB (`benchmark/chroma_db/`) para poder reutilizarlas sin reindexar.

Modelos contemplados (seleccionables con `--modelos`):
  1. `qwen3-4b`         -> Qwen/Qwen3-Embedding-4B   (2560 dims · principal · instruccion en query)
  2. `bge-m3`           -> BAAI/bge-m3              (1024 dims · linea base · sin prefijos)
  3. `embeddinggemma-2` -> google/embeddinggemma-2  ( 768 dims · control ligero · solo texto, bf16/fp32)
  4. `qwen3-0.6b`       -> Qwen/Qwen3-Embedding-0.6B(1024 dims · opcional ligero · instruccion en query)

Modos de recuperacion evaluados por modelo:
  - `denso_puro`:     busqueda vectorial pura en ChromaDB (embedding vs embedding).
  - `denso_filtrado`: detecta `tipo_necesidad` con `config/diccionario_necesidades.csv`
                      y filtra por metadatos en ChromaDB (con fallback global).
  - `hibrido_bm25`:   fusiona ranking denso (ChromaDB) + ranking lexico (BM25 con
                      expansion de sinonimos del diccionario) mediante RRF.

Metricas calculadas:
  - Nivel chunk:     Recall@5, Recall@10, MRR, nDCG@10.
  - Nivel documento: DocRecall@10 (util cuando las secciones estan partidas sin solape).
  - Desbalance AACC: % de chunks de `altas_capacidades` en el top-10 de consultas NO-AACC.
  - Eficiencia:      tiempo de indexacion (s), latencia media por consulta (ms) y VRAM pico (GiB).

Uso:
  python benchmark/embedding/benchmark_embeddings.py
  python benchmark/embedding/benchmark_embeddings.py --modelos bge-m3 qwen3-0.6b
  python benchmark/embedding/benchmark_embeddings.py --modelos qwen3-4b --reindexar
  python benchmark/embedding/benchmark_embeddings.py --solo-denso --top-k 10
"""

from __future__ import annotations

import argparse
import csv
import gc
import json
import math
import re
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import chromadb
import numpy as np
import polars as pl
import torch
from rank_bm25 import BM25Okapi
from sentence_transformers import SentenceTransformer

# ==============================================================================
# 1. RUTAS DEL PROYECTO
# ==============================================================================
RAIZ = Path(__file__).resolve().parent.parent.parent
RUTA_CHUNKS = RAIZ / "data" / "clean" / "chunks_limpios.json"
RUTA_DICCIONARIO = RAIZ / "config" / "diccionario_necesidades.csv"
RUTA_PREGUNTAS = Path(__file__).resolve().parent / "preguntas_eval.json"
DIR_CHROMA = RAIZ / "benchmark" / "chroma_db"
DIR_RESULTADOS = Path(__file__).resolve().parent / "resultados"

# Instruccion base recomendada para Qwen3-Embedding en este dominio (solo en consultas).
INSTRUCCION_QWEN_BASE = (
    "Dada la pregunta de un docente, recupera fragmentos de guías de atención "
    "a la diversidad que la respondan"
)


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
    """Tokenizacion sencilla en minusculas y sin tildes para el indice lexico BM25."""
    return normalizar_texto(texto).split()


def cargar_diccionario_necesidades(ruta: Path) -> list[dict[str, Any]]:
    """
    Lee config/diccionario_necesidades.csv y prepara patrones de coincidencia.
    Sirve para dos cosas descritas en el doc:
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
# 4. CARGA DEL CORPUS Y CONSTRUCCION DEL INDICE LEXICO BM25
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


def construir_bm25(chunks: list[dict[str, Any]]) -> tuple[BM25Okapi, list[str]]:
    """Construye el indice lexico BM25 sobre `texto_contexto` para la comparativa hibrida."""
    tokens_corpus = [tokenizar_bm25(c["texto_contexto"]) for c in chunks]
    ids_corpus = [c["chunk_id"] for c in chunks]
    return BM25Okapi(tokens_corpus), ids_corpus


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


def obtener_o_crear_coleccion(
    cliente_chroma: chromadb.PersistentClient,
    cfg: ConfigModelo,
    chunks: list[dict[str, Any]],
    modelo: SentenceTransformer,
    batch_size: int,
    reindexar: bool,
) -> tuple[chromadb.Collection, float]:
    """
    Obtiene la coleccion persistente en `benchmark/chroma_db/`.
    Si ya contiene los mismos chunks y no se pide `--reindexar`, la reutiliza.
    Si no existe o se pide `--reindexar`, calcula los embeddings y los inserta por lotes.
    Devuelve `(coleccion, segundos_indexacion)`.
    """
    colecciones_existentes = {c.name for c in cliente_chroma.list_collections()}
    if cfg.coleccion_chroma in colecciones_existentes and not reindexar:
        coleccion = cliente_chroma.get_collection(cfg.coleccion_chroma)
        if coleccion.count() == len(chunks):
            print(
                f"[ChromaDB] Reutilizando coleccion existente '{cfg.coleccion_chroma}' "
                f"({coleccion.count()} chunks) en {DIR_CHROMA}"
            )
            return coleccion, 0.0
        print(
            f"[ChromaDB] La coleccion '{cfg.coleccion_chroma}' tiene {coleccion.count()} "
            f"chunks (esperados {len(chunks)}); se reindexara."
        )

    if cfg.coleccion_chroma in colecciones_existentes:
        cliente_chroma.delete_collection(cfg.coleccion_chroma)

    coleccion = cliente_chroma.create_collection(
        name=cfg.coleccion_chroma,
        metadata={
            "hnsw:space": "cosine",
            "modelo_hf": cfg.repo_hf,
            "dimension": cfg.dimension,
        },
    )

    t0 = time.perf_counter()
    textos_doc = [formatear_documento(c, cfg) for c in chunks]
    vectores = codificar_textos(modelo, textos_doc, batch_size=batch_size, mostrar_progreso=True)

    ids = [c["chunk_id"] for c in chunks]
    documentos_chroma = [c["texto_contexto"] for c in chunks]
    metadatos = [preparar_metadato_chroma(c) for c in chunks]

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
    return coleccion, segundos


# ==============================================================================
# 6. MODOS DE RECUPERACION: DENSO PURO, DENSO FILTRADO E HIBRIDO (BM25 + RRF)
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


def fusion_rrf(rankings: list[list[str]], k_rrf: int = 60, top_k: int = 10) -> list[str]:
    """
    Reciprocal Rank Fusion (RRF): combina varios rankings sin depender de escalas
    de puntuacion incompatibles (coseno vs BM25).
    """
    puntuaciones: dict[str, float] = {}
    for ranking in rankings:
        for pos, cid in enumerate(ranking, start=1):
            puntuaciones[cid] = puntuaciones.get(cid, 0.0) + 1.0 / (k_rrf + pos)
    ordenados = sorted(puntuaciones.items(), key=lambda x: x[1], reverse=True)
    return [cid for cid, _ in ordenados[:top_k]]


def recuperar_por_modos(
    pregunta: dict[str, Any],
    cfg: ConfigModelo,
    modelo: SentenceTransformer,
    coleccion: chromadb.Collection,
    bm25: BM25Okapi,
    ids_bm25: list[str],
    diccionario: list[dict[str, Any]],
    top_k: int,
    top_candidatos: int,
    solo_denso: bool,
) -> dict[str, tuple[list[str], float]]:
    """
    Ejecuta los modos de recuperacion configurados para una pregunta.
    Devuelve `{nombre_modo: (lista_chunk_ids_top_k, latencia_ms)}`.
    """
    consulta = pregunta["consulta"]
    resultados: dict[str, tuple[list[str], float]] = {}

    # 1) Denso puro (sin informacion del diccionario)
    t0 = time.perf_counter()
    texto_q_base = formatear_consulta(consulta, cfg, nombre_necesidad=None)
    vec_base = codificar_textos(modelo, [texto_q_base], batch_size=1)[0].tolist()
    ids_denso = consultar_chroma(coleccion, vec_base, top_k=top_k)
    resultados["denso_puro"] = (ids_denso, (time.perf_counter() - t0) * 1000.0)

    if solo_denso:
        return resultados

    # Analisis con diccionario_necesidades.csv (para filtro e instruccion/BM25)
    tipo_det, nombre_det, consulta_exp = analizar_consulta_con_diccionario(consulta, diccionario)

    # 2) Denso con filtro de metadatos + instruccion enriquecida (si se detecta necesidad)
    t1 = time.perf_counter()
    if nombre_det and cfg.tipo_formato == "qwen_instruct":
        texto_q_det = formatear_consulta(consulta, cfg, nombre_necesidad=nombre_det)
        vec_det = codificar_textos(modelo, [texto_q_det], batch_size=1)[0].tolist()
    else:
        vec_det = vec_base

    if tipo_det:
        ids_filtrados = consultar_chroma(
            coleccion, vec_det, top_k=top_k, where={"tipo_necesidad": tipo_det}
        )
        # Si una necesidad tiene pocos chunks (ej. PAS=1, CIL=2), completamos con global sin duplicar
        if len(ids_filtrados) < top_k:
            vistos = set(ids_filtrados)
            for cid in consultar_chroma(coleccion, vec_det, top_k=top_k):
                if cid not in vistos:
                    ids_filtrados.append(cid)
                    vistos.add(cid)
                if len(ids_filtrados) == top_k:
                    break
    else:
        ids_filtrados = consultar_chroma(coleccion, vec_det, top_k=top_k)
    resultados["denso_filtrado"] = (ids_filtrados, (time.perf_counter() - t1) * 1000.0)

    # 3) Hibrido (denso ChromaDB + BM25 con expansion del diccionario, fusionado con RRF)
    t2 = time.perf_counter()
    cand_denso = consultar_chroma(coleccion, vec_det, top_k=top_candidatos)
    scores_bm25 = bm25.get_scores(tokenizar_bm25(consulta_exp))
    top_idx_bm25 = np.argsort(scores_bm25)[::-1][:top_candidatos]
    cand_bm25 = [ids_bm25[i] for i in top_idx_bm25 if scores_bm25[i] > 0]
    ids_hibrido = fusion_rrf([cand_denso, cand_bm25], top_k=top_k)
    resultados["hibrido_bm25"] = (ids_hibrido, (time.perf_counter() - t2) * 1000.0)

    return resultados


# ==============================================================================
# 7. CALCULO DE METRICAS (Recall@k, MRR, nDCG@10, DocRecall@10, Desbalance AACC)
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
    df = pl.DataFrame(filas_detalle)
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
    df = pl.DataFrame(sub)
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
# 8. ORQUESTACION PRINCIPAL
# ==============================================================================
def liberar_memoria(modelo: SentenceTransformer | None) -> None:
    """Descarga el modelo de RAM/VRAM antes de pasar al siguiente candidato."""
    if modelo is not None:
        del modelo
    gc.collect()
    if torch.cuda.is_available():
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
    batch_size = args.batch_size if args.batch_size > 0 else (32 if dispositivo == "cuda" else 16)

    print(f"Dispositivo activo: {dispositivo} | Batch size: {batch_size}")
    if dispositivo == "cpu":
        print(
            "[Aviso] No hay GPU CUDA activa. Los modelos de 4B en CPU seran muy lentos; "
            "para pruebas rapidas en CPU usa `--modelos bge-m3 qwen3-0.6b`."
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

    # 2. Construir el indice BM25 una sola vez (si se evalua modo hibrido)
    bm25, ids_bm25 = (None, []) if args.solo_denso else construir_bm25(chunks)

    # 3. Inicializar cliente persistente de ChromaDB dentro de benchmark/
    args.chroma_dir.mkdir(parents=True, exist_ok=True)
    DIR_RESULTADOS.mkdir(parents=True, exist_ok=True)
    cliente_chroma = chromadb.PersistentClient(path=str(args.chroma_dir))

    filas_detalle: list[dict[str, Any]] = []
    registros_completos: list[dict[str, Any]] = []

    # 4. Bucle principal: cargar un modelo cada vez, indexar en ChromaDB y evaluar todas las preguntas
    for clave in modelos_elegidos:
        cfg = CATALOGO_MODELOS[clave]
        if torch.cuda.is_available():
            torch.cuda.reset_peak_memory_stats()

        modelo = cargar_modelo_embedding(cfg, dispositivo)
        try:
            coleccion, seg_indexacion = obtener_o_crear_coleccion(
                cliente_chroma=cliente_chroma,
                cfg=cfg,
                chunks=chunks,
                modelo=modelo,
                batch_size=batch_size,
                reindexar=args.reindexar,
            )

            vram_pico_gib = (
                round(torch.cuda.max_memory_allocated() / (1024**3), 2)
                if dispositivo == "cuda" and torch.cuda.is_available()
                else None
            )

            for preg in preguntas:
                res_modos = recuperar_por_modos(
                    pregunta=preg,
                    cfg=cfg,
                    modelo=modelo,
                    coleccion=coleccion,
                    bm25=bm25,
                    ids_bm25=ids_bm25,
                    diccionario=diccionario,
                    top_k=args.top_k,
                    top_candidatos=args.top_candidatos,
                    solo_denso=args.solo_denso,
                )
                for modo, (ids_top, latencia_ms) in res_modos.items():
                    metricas = evaluar_pregunta(preg, ids_top, chunks_por_id, args.top_k)
                    fila = {
                        "modelo": cfg.clave,
                        "repo_hf": cfg.repo_hf,
                        "dimension": cfg.dimension,
                        "modo": modo,
                        "pregunta_id": preg["id"],
                        "categoria": preg["categoria"],
                        "par_id": preg.get("par_id"),
                        "latencia_ms": round(latencia_ms, 2),
                        "segundos_indexacion": seg_indexacion,
                        "vram_pico_gib": vram_pico_gib,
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
            liberar_memoria(modelo)

    # 5. Guardar resumen CSV + detalle JSON e imprimir comparativa
    resumen = resumir_metricas(filas_detalle)
    df_resumen = pl.DataFrame(resumen).sort(["modo", "nDCG@10"], descending=[False, True])
    ruta_csv = DIR_RESULTADOS / "resumen_benchmark.csv"
    ruta_json = DIR_RESULTADOS / "detalle_consultas.json"

    df_resumen.write_csv(ruta_csv)
    with open(ruta_json, "w", encoding="utf-8") as f:
        json.dump(registros_completos, f, ensure_ascii=False, indent=2)

    print("\n================ RESUMEN BENCHMARK EMBEDDINGS ================")
    print(df_resumen)
    imprimir_desglose_categorias(filas_detalle, modo="denso_puro")
    print(f"\nResultados guardados en:\n  - {ruta_csv}\n  - {ruta_json}\n  - ChromaDB: {args.chroma_dir}")


if __name__ == "__main__":
    main()
