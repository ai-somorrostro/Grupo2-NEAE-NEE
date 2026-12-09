"""
benchmark_rerankers.py · Fase 0B: Benchmark de Rerankers (DataMind / NEAE-NEE)
------------------------------------------------------------------------------
Evalua los rerankers propuestos en la Fase 0B sobre los candidatos Top-K (por defecto
Top-20) recuperados desde ChromaDB (`benchmark/chroma_db/`) SIN reindexar el corpus.

Recuperadores base incluidos (seleccionables con `--recuperadores`):
  1. `embeddinggemma2_denso_filtrado` -> Ganador de Fase 0A (EmbeddingGemma 2 + filtro)
  2. `bge_m3_denso_filtrado`          -> Segundo clasificado de Fase 0A (bge-m3 + filtro)
  3. `embeddinggemma2_hibrido_bm25`    -> Control del doc v8 (comprueba si el reranker
                                          corrige la caida de MRR del modo hibrido)

Correccion multi-etiqueta TGD (sin reindexar ChromaDB):
  En Fase 0A, `ausente_tgd` fallo en `denso_filtrado` porque `TGD + LENGUAJE.pdf`
  (`doc_id = 02c7df85f679`) esta etiquetado solo como `tel`. Aqui, cuando el diccionario
  detecta `tea` o `tel`, la consulta a ChromaDB incluye tambien ese documento mediante
  `$or: [{"tipo_necesidad": tipo_det}, {"doc_id": "02c7df85f679"}]`.

Rerankers comparados (seleccionables con `--modelos`):
  1. `qwen3-reranker-4b`   -> Qwen/Qwen3-Reranker-4B   (principal · ChatML completa)
  2. `bge-reranker-v2-m3`  -> BAAI/bge-reranker-v2-m3  (linea base · CrossEncoder)
  3. `qwen3-reranker-0.6b` -> Qwen/Qwen3-Reranker-0.6B (opcional ligero · ChatML)

Salidas generadas en `benchmark/reranker/`:
  - `candidatos_cache.json`                (cache de candidatos Top-K para no recargar embeddings)
  - `resultados/resumen_rerankers.csv`     (comparativa sin_rerank vs rerankers en @5 y ruido AACC)
  - `resultados/resumen_abstencion.csv`    (separacion de scores y umbral sugerido)
  - `resultados/detalle_rerankers.json`    (traza completa por pregunta y top-5 final)
  - `resultados/resumen_cortes_score.csv`  (efecto de un corte de score por chunk sobre
                                            recall, tamano del contexto y ruido AACC)
(Si se cambia `--instruccion`, `--top-rerank` o se pasa `--etiqueta`, los ficheros de
resultados llevan un sufijo para no sobrescribir los de la ejecucion anterior.)

Uso:
  python benchmark/reranker/benchmark_rerankers.py
  python benchmark/reranker/benchmark_rerankers.py --modelos bge-reranker-v2-m3
  python benchmark/reranker/benchmark_rerankers.py --usar-cache-candidatos
  python benchmark/reranker/benchmark_rerankers.py --top-candidatos 15
  python benchmark/reranker/benchmark_rerankers.py --usar-cache-candidatos --instruccion laxa
  python benchmark/reranker/benchmark_rerankers.py --usar-cache-candidatos --top-rerank 10
  python benchmark/reranker/benchmark_rerankers.py --cortes-score 0.5 0.7 0.9

Cambios de la v2 respecto a la version anterior (ver README de cambios):
  1. Umbral de abstencion en el PUNTO MEDIO del hueco entre negativos y positivos (antes caia
     en el borde del mayor negativo), mas margen del hueco y accuracy leave-one-out.
  2. `--instruccion {estricta,laxa}`: la estricta es la original ("directly answers").
  3. Qwen3-Reranker: solo se calcula el logit de la ultima posicion (`logits_to_keep=1`) y
     los pares se ordenan por longitud antes de formar los lotes (menos VRAM y latencia).
  4. VRAM: pico medido por consulta (con reset) y reportado como maximo, mas la VRAM del modelo.
  5. Calentamiento previo a la medicion de latencia; se informa tambien la mediana.
  6. `--top-rerank N`: reordena solo los N primeros candidatos.
  7. Cortes de score por chunk (`--cortes-score`) y `resumen_cortes_score.csv`.
"""

from __future__ import annotations

import argparse
import gc
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import chromadb
import numpy as np
import polars as pl
import torch
import torch.nn.functional as F
from sentence_transformers import CrossEncoder
from transformers import AutoModelForCausalLM, AutoTokenizer

# ==============================================================================
# 1. RUTAS E IMPORTACION DE UTILIDADES DE FASE 0A (SIN DUPLICAR LOGICA)
# ==============================================================================
DIR_RERANKER = Path(__file__).resolve().parent
RAIZ = DIR_RERANKER.parent.parent
DIR_EMBEDDING = RAIZ / "benchmark" / "embedding"

if str(DIR_EMBEDDING) not in sys.path:
    sys.path.insert(0, str(DIR_EMBEDDING))

import benchmark_embeddings as fase0a  # noqa: E402

RUTA_CHUNKS = fase0a.RUTA_CHUNKS
RUTA_DICCIONARIO = fase0a.RUTA_DICCIONARIO
RUTA_PREGUNTAS_EVAL = DIR_EMBEDDING / "preguntas_eval.json"
RUTA_PREGUNTAS_ABSTENCION = DIR_RERANKER / "preguntas_abstencion.json"
DIR_CHROMA = RAIZ / "benchmark" / "chroma_db"
RUTA_CACHE_CANDIDATOS = DIR_RERANKER / "candidatos_cache.json"
DIR_RESULTADOS = DIR_RERANKER / "resultados"

# Documento TGD + LENGUAJE.pdf que debe responder tanto a filtros de "tel" como de "tea"
DOC_ID_TGD = "02c7df85f679"

# Instruccion para Qwen3-Reranker (equivalente al criterio de relevancia docente del doc)
INSTRUCCIONES: dict[str, str] = {
    # Original de la Fase 0B: criterio estricto (tiende a descartar chunks de contexto/introduccion)
    "estricta": (
        "Given a teacher's question in Spanish about educational support needs (NEAE/NEE), "
        "judge whether the passage contains concrete guidelines or information that directly answers it"
    ),
    # Variante laxa: admite definiciones y contexto util para responder
    "laxa": (
        "Given a teacher's question in Spanish about educational support needs (NEAE/NEE), "
        "judge whether the passage contains information useful to answer it, including "
        "definitions, context or guidelines that are relevant to the question"
    ),
}
INSTRUCCION_RERANK_QWEN = INSTRUCCIONES["estricta"]  # compatibilidad con la version anterior


# ==============================================================================
# 2. CATALOGOS DE RECUPERADORES BASE Y RERANKERS
# ==============================================================================
@dataclass(frozen=True)
class ConfigRecuperador:
    """Define un recuperador base de Fase 0A que alimenta al reranker."""

    clave: str
    clave_embedding: str
    modo: str  # "denso_filtrado" | "hibrido_bm25"


CATALOGO_RECUPERADORES: dict[str, ConfigRecuperador] = {
    "embeddinggemma2_denso_filtrado": ConfigRecuperador(
        clave="embeddinggemma2_denso_filtrado",
        clave_embedding="embeddinggemma-2",
        modo="denso_filtrado",
    ),
    "bge_m3_denso_filtrado": ConfigRecuperador(
        clave="bge_m3_denso_filtrado",
        clave_embedding="bge-m3",
        modo="denso_filtrado",
    ),
    "embeddinggemma2_hibrido_bm25": ConfigRecuperador(
        clave="embeddinggemma2_hibrido_bm25",
        clave_embedding="embeddinggemma-2",
        modo="hibrido_bm25",
    ),
}


@dataclass(frozen=True)
class ConfigReranker:
    """Define un modelo reranker y su protocolo de inferencia."""

    clave: str
    repo_hf: str
    tipo: str  # "qwen3_chatml" | "cross_encoder"
    max_length: int


CATALOGO_RERANKERS: dict[str, ConfigReranker] = {
    "qwen3-reranker-4b": ConfigReranker(
        clave="qwen3-reranker-4b",
        repo_hf="Qwen/Qwen3-Reranker-4B",
        tipo="qwen3_chatml",
        max_length=2048,
    ),
    "bge-reranker-v2-m3": ConfigReranker(
        clave="bge-reranker-v2-m3",
        repo_hf="BAAI/bge-reranker-v2-m3",
        tipo="cross_encoder",
        max_length=1024,
    ),
    "qwen3-reranker-0.6b": ConfigReranker(
        clave="qwen3-reranker-0.6b",
        repo_hf="Qwen/Qwen3-Reranker-0.6B",
        tipo="qwen3_chatml",
        max_length=2048,
    ),
}


# ==============================================================================
# 3. FASE 1: RECUPERACION DE CANDIDATOS TOP-K DESDE CHROMADB (SIN REINDEXAR)
# ==============================================================================
def construir_filtro_chroma_con_tgd(tipo_det: str | None) -> dict[str, Any] | None:
    """
    Construye la clausula `where` de ChromaDB aplicando la correccion multi-etiqueta
    para TGD + LENGUAJE.pdf (`["tel", "tea"]`) sin modificar el indice en disco.
    """
    if not tipo_det:
        return None
    if tipo_det in {"tea", "tel"}:
        return {"$or": [{"tipo_necesidad": tipo_det}, {"doc_id": DOC_ID_TGD}]}
    return {"tipo_necesidad": tipo_det}


def recuperar_candidatos_base(
    preguntas: list[dict[str, Any]],
    recuperadores_elegidos: list[str],
    chunks: list[dict[str, Any]],
    diccionario: list[dict[str, Any]],
    chroma_dir: Path,
    top_candidatos: int,
    dispositivo: str,
) -> dict[str, dict[str, list[str]]]:
    """
    Consulta `benchmark/chroma_db/` usando los modelos de embedding ya indexados
    para obtener los Top-K candidatos (p. ej. 20) de cada pregunta.
    Libera cada modelo de embedding inmediatamente antes de pasar al siguiente.

    Devuelve: `{clave_recuperador: {pregunta_id: [chunk_id_1, ..., chunk_id_K]}}`.
    """
    if not chroma_dir.exists():
        raise FileNotFoundError(
            f"No existe {chroma_dir}. Ejecuta primero Fase 0A (benchmark_embeddings.py) "
            "para generar las colecciones en ChromaDB."
        )

    cliente_chroma = chromadb.PersistentClient(path=str(chroma_dir))
    colecciones_disponibles = {c.name for c in cliente_chroma.list_collections()}

    # Construir BM25 solo si alguno de los recuperadores pedidos es hibrido
    necesita_bm25 = any(
        CATALOGO_RECUPERADORES[r].modo == "hibrido_bm25" for r in recuperadores_elegidos
    )
    bm25, ids_bm25 = fase0a.construir_bm25(chunks) if necesita_bm25 else (None, [])

    # Agrupar recuperadores por modelo de embedding para cargar cada embedding una sola vez
    por_emb: dict[str, list[ConfigRecuperador]] = {}
    for clave_rec in recuperadores_elegidos:
        cfg_rec = CATALOGO_RECUPERADORES[clave_rec]
        por_emb.setdefault(cfg_rec.clave_embedding, []).append(cfg_rec)

    candidatos_por_rec: dict[str, dict[str, list[str]]] = {r: {} for r in recuperadores_elegidos}

    for clave_emb, lista_recs in por_emb.items():
        cfg_emb = fase0a.CATALOGO_MODELOS[clave_emb]
        if cfg_emb.coleccion_chroma not in colecciones_disponibles:
            raise RuntimeError(
                f"Falta la coleccion '{cfg_emb.coleccion_chroma}' en {chroma_dir}. "
                f"Ejecuta primero `benchmark_embeddings.py --modelos {clave_emb}`."
            )

        coleccion = cliente_chroma.get_collection(cfg_emb.coleccion_chroma)
        modelo_emb = fase0a.cargar_modelo_embedding(cfg_emb, dispositivo)
        try:
            for preg in preguntas:
                consulta = preg["consulta"]
                tipo_det, nombre_det, consulta_exp = fase0a.analizar_consulta_con_diccionario(
                    consulta, diccionario
                )
                texto_q = fase0a.formatear_consulta(consulta, cfg_emb, nombre_necesidad=None)
                vec_q = fase0a.codificar_textos(modelo_emb, [texto_q], batch_size=1)[0].tolist()

                for cfg_rec in lista_recs:
                    if cfg_rec.modo == "denso_filtrado":
                        where = construir_filtro_chroma_con_tgd(tipo_det)
                        ids = fase0a.consultar_chroma(
                            coleccion, vec_q, top_k=top_candidatos, where=where
                        )
                        # Rellenar con busqueda global si una categoria tiene pocos chunks (ej. PAS/CIL)
                        if where is not None and len(ids) < top_candidatos:
                            vistos = set(ids)
                            for cid in fase0a.consultar_chroma(
                                coleccion, vec_q, top_k=top_candidatos
                            ):
                                if cid not in vistos:
                                    ids.append(cid)
                                    vistos.add(cid)
                                if len(ids) == top_candidatos:
                                    break
                    elif cfg_rec.modo == "hibrido_bm25":
                        # Rama densa + rama lexica expandida con el diccionario (k=40 -> RRF -> Top-K)
                        cand_denso = fase0a.consultar_chroma(
                            coleccion, vec_q, top_k=max(40, top_candidatos)
                        )
                        scores_bm25 = bm25.get_scores(fase0a.tokenizar_bm25(consulta_exp))
                        top_idx = np.argsort(scores_bm25)[::-1][: max(40, top_candidatos)]
                        cand_bm25 = [ids_bm25[i] for i in top_idx if scores_bm25[i] > 0]
                        ids = fase0a.fusion_rrf([cand_denso, cand_bm25], top_k=top_candidatos)
                    else:
                        raise ValueError(f"Modo de recuperacion no soportado: {cfg_rec.modo}")

                    candidatos_por_rec[cfg_rec.clave][preg["id"]] = ids
        finally:
            fase0a.liberar_memoria(modelo_emb)

    return candidatos_por_rec


# ==============================================================================
# 4. CARGA E INFERENCIA DE RERANKERS (QWEN3 CHATML vs CROSS-ENCODER)
# ==============================================================================
class WrapperQwen3Reranker:
    """
    Implementa la plantilla ChatML completa oficial de Qwen3-Reranker:
      - System prompt exigiendo respuesta binaria "yes" / "no".
      - Formato `<Instruct>: ...\n<Query>: ...\n<Document>: ...`.
      - Sufijo obligatorio con bloque `<think>\n\n</think>\n\n` antes de predecir el logit.
      - Puntuacion final en [0, 1] mediante `exp(log_softmax([logit_no, logit_yes])[1])`.
    """

    PREFIX = (
        "<|im_start|>system\n"
        "Judge whether the Document meets the requirements based on the Query and the "
        'Instruct provided. Note that the answer can only be "yes" or "no".<|im_end|>\n'
        "<|im_start|>user\n"
    )
    SUFFIX = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"

    def __init__(
        self,
        repo_hf: str,
        dispositivo: str,
        max_length: int,
        instruccion: str = INSTRUCCION_RERANK_QWEN,
    ) -> None:
        dtype = torch.bfloat16 if dispositivo == "cuda" else torch.float32
        print(f"\n[Reranker] Cargando {repo_hf} en {dispositivo} (dtype={dtype}, ChatML)...")
        self.dispositivo = dispositivo
        self.max_length = max_length
        self.instruccion = instruccion
        self._usa_logits_to_keep = True
        self.tokenizer = AutoTokenizer.from_pretrained(repo_hf, padding_side="left")
        if self.tokenizer.pad_token is None:
            self.tokenizer.pad_token = self.tokenizer.eos_token

        self.model = AutoModelForCausalLM.from_pretrained(repo_hf, dtype=dtype).to(dispositivo)
        self.model.eval()

        self.token_false_id = self.tokenizer.convert_tokens_to_ids("no")
        self.token_true_id = self.tokenizer.convert_tokens_to_ids("yes")
        self.prefix_tokens = self.tokenizer.encode(self.PREFIX, add_special_tokens=False)
        self.suffix_tokens = self.tokenizer.encode(self.SUFFIX, add_special_tokens=False)

    def _logits_ultima_posicion(self, batch: dict[str, Any]) -> torch.Tensor:
        """
        Devuelve los logits de la ultima posicion (con padding a la izquierda es siempre un
        token real). Pide al modelo calcular solo esa posicion (`logits_to_keep=1`), lo que
        evita materializar `lote x longitud x vocabulario`; si la version de transformers no
        lo admite, vuelve al calculo completo.
        """
        if self._usa_logits_to_keep:
            try:
                return self.model(**batch, logits_to_keep=1).logits[:, -1, :]
            except TypeError:
                self._usa_logits_to_keep = False
                print("[Reranker] Esta version de transformers no admite logits_to_keep; "
                      "se calculan los logits completos.")
        return self.model(**batch).logits[:, -1, :]

    def puntuar(
        self, consulta: str, documentos: list[str], batch_size: int
    ) -> list[float]:
        """
        Calcula una puntuacion calibrada en [0, 1] para cada (consulta, documento).
        Los pares se ordenan por longitud antes de formar los lotes (menos relleno) y las
        puntuaciones se devuelven en el orden original de `documentos`.
        """
        pares = [
            f"<Instruct>: {self.instruccion}\n<Query>: {consulta}\n<Document>: {doc}"
            for doc in documentos
        ]
        limite_cuerpo = self.max_length - len(self.prefix_tokens) - len(self.suffix_tokens)
        enc = self.tokenizer(
            pares,
            padding=False,
            truncation="longest_first",
            return_attention_mask=False,
            max_length=limite_cuerpo,
        )
        ids_completos = [self.prefix_tokens + ids + self.suffix_tokens for ids in enc["input_ids"]]

        orden = sorted(range(len(ids_completos)), key=lambda i: len(ids_completos[i]))
        scores_totales: list[float] = [0.0] * len(ids_completos)

        for ini in range(0, len(orden), batch_size):
            idx_lote = orden[ini : ini + batch_size]
            batch = self.tokenizer.pad(
                {"input_ids": [ids_completos[i] for i in idx_lote]},
                padding=True,
                return_tensors="pt",
            )
            batch = {k: v.to(self.dispositivo) for k, v in batch.items()}

            with torch.no_grad():
                logits = self._logits_ultima_posicion(batch)
                v_false = logits[:, self.token_false_id].float()
                v_true = logits[:, self.token_true_id].float()
                probs = F.log_softmax(torch.stack([v_false, v_true], dim=1), dim=1)[:, 1].exp()
                for i, p in zip(idx_lote, probs.cpu().tolist()):
                    scores_totales[i] = p

        return scores_totales

    def liberar(self) -> None:
        del self.model
        del self.tokenizer


class WrapperCrossEncoder:
    """
    Wrapper para modelos CrossEncoder clasicos (`BAAI/bge-reranker-v2-m3`) mediante
    `sentence_transformers.CrossEncoder`. Con `num_labels=1`, aplica Sigmoid por defecto
    y devuelve puntuaciones en [0, 1].
    """

    def __init__(self, repo_hf: str, dispositivo: str, max_length: int) -> None:
        dtype = torch.bfloat16 if dispositivo == "cuda" else torch.float32
        print(f"\n[Reranker] Cargando {repo_hf} en {dispositivo} (dtype={dtype}, CrossEncoder)...")
        self.model = CrossEncoder(
            repo_hf,
            device=dispositivo,
            max_length=max_length,
            model_kwargs={"dtype": dtype},
        )

    def puntuar(
        self, consulta: str, documentos: list[str], batch_size: int
    ) -> list[float]:
        pares = [(consulta, doc) for doc in documentos]
        scores = self.model.predict(pares, batch_size=batch_size, show_progress_bar=False)
        return [float(s) for s in scores]

    def liberar(self) -> None:
        del self.model


def cargar_reranker(
    cfg: ConfigReranker, dispositivo: str, instruccion: str = INSTRUCCION_RERANK_QWEN
) -> WrapperQwen3Reranker | WrapperCrossEncoder:
    if cfg.tipo == "qwen3_chatml":
        return WrapperQwen3Reranker(cfg.repo_hf, dispositivo, cfg.max_length, instruccion)
    if cfg.tipo == "cross_encoder":
        return WrapperCrossEncoder(cfg.repo_hf, dispositivo, cfg.max_length)
    raise ValueError(f"Tipo de reranker desconocido: {cfg.tipo}")


def liberar_reranker(reranker: WrapperQwen3Reranker | WrapperCrossEncoder | None) -> None:
    if reranker is not None:
        reranker.liberar()
        del reranker
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


# ==============================================================================
# 5. METRICAS OBJETIVO DE FASE 0B (@5, REDUCCION DE AACC Y CALIBRACION ABSTENCION)
# ==============================================================================
def evaluar_top_k_rerank(
    pregunta: dict[str, Any],
    ids_ordenados: list[str],
    chunks_por_id: dict[str, dict[str, Any]],
    k_eval: int = 5,
    k_ref: int = 10,
) -> dict[str, Any]:
    """
    Calcula las metricas objetivo del doc v8:
      - Recall@5, Hit@5, DocHit@5, MRR@5, nDCG@5 (lo que realmente entra al contexto del LLM).
      - MRR@10 y nDCG@10 (comparables con Fase 0A).
      - `pct_aacc_no_aacc_5`: ruido de AACC en Top-5 en consultas NO-AACC.
      - `pct_aacc_ausentes_5`: ruido de AACC en Top-5 especificamente en `terminos_ausentes`.
    """
    relevantes_chunks = set(pregunta["chunks_relevantes"])
    relevantes_docs = set(pregunta["docs_relevantes"])
    docs_ordenados = [chunks_por_id[cid]["doc_id"] for cid in ids_ordenados]

    aacc_5: float | None = None
    aacc_ausentes_5: float | None = None
    if pregunta.get("tipo_necesidad_esperado") != "altas_capacidades":
        top5 = ids_ordenados[:k_eval]
        aacc_5 = sum(
            1 for cid in top5 if chunks_por_id[cid]["tipo_necesidad"] == "altas_capacidades"
        ) / max(len(top5), 1)
        if pregunta.get("categoria") == "terminos_ausentes":
            aacc_ausentes_5 = aacc_5

    return {
        "recall_5": fase0a.recall_en_k(ids_ordenados, relevantes_chunks, k_eval),
        "hit_5": fase0a.hit_en_k(ids_ordenados, relevantes_chunks, k_eval),
        "doc_hit_5": fase0a.hit_en_k(docs_ordenados, relevantes_docs, k_eval),
        "mrr_5": fase0a.mrr_en_k(ids_ordenados, relevantes_chunks, k_eval),
        "ndcg_5": fase0a.ndcg_en_k(ids_ordenados, relevantes_chunks, k_eval),
        "mrr_10": fase0a.mrr_en_k(ids_ordenados, relevantes_chunks, k_ref),
        "ndcg_10": fase0a.ndcg_en_k(ids_ordenados, relevantes_chunks, k_ref),
        "pct_aacc_no_aacc_5": aacc_5,
        "pct_aacc_ausentes_5": aacc_ausentes_5,
    }


def _umbral_punto_medio(
    pos: np.ndarray, neg: np.ndarray, paso: float = 0.001
) -> tuple[float, float]:
    """
    Busca el umbral que maximiza la accuracy balanceada y devuelve el PUNTO MEDIO del tramo
    de umbrales que alcanzan ese maximo (el mas largo si hay varios). Asi, si hay separacion
    perfecta, el umbral queda en mitad del hueco entre el mayor negativo y el menor positivo,
    y no pegado al mayor negativo como ocurria al quedarse con el primero que empata.

    Devuelve `(umbral, accuracy_balanceada_maxima)`.
    """
    umbrales = np.arange(0.0, 1.0 + paso, paso)
    tpr = (pos[None, :] >= umbrales[:, None]).mean(axis=1)
    tnr = (neg[None, :] < umbrales[:, None]).mean(axis=1)
    bacc = 0.5 * (tpr + tnr)
    mejor = float(bacc.max())
    idx = np.flatnonzero(bacc >= mejor - 1e-12)
    tramos = np.split(idx, np.flatnonzero(np.diff(idx) > 1) + 1)
    tramo = max(tramos, key=len)
    return float(0.5 * (umbrales[tramo[0]] + umbrales[tramo[-1]])), mejor


def _bacc_leave_one_out(pos: np.ndarray, neg: np.ndarray) -> float | None:
    """
    Accuracy balanceada con validacion leave-one-out: para cada pregunta se calcula el umbral
    SIN ella y se comprueba si la clasifica bien. Es una estimacion menos optimista que la
    accuracy calculada sobre los mismos puntos con los que se eligio el umbral.
    """
    if len(pos) < 2 or len(neg) < 2:
        return None
    ok_pos = 0
    for i in range(len(pos)):
        u, _ = _umbral_punto_medio(np.delete(pos, i), neg)
        ok_pos += int(pos[i] >= u)
    ok_neg = 0
    for j in range(len(neg)):
        u, _ = _umbral_punto_medio(pos, np.delete(neg, j))
        ok_neg += int(neg[j] < u)
    return 0.5 * (ok_pos / len(pos) + ok_neg / len(neg))


def calibrar_umbral_abstencion(
    registros_scores: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Analiza la distribucion de `max_score` (puntuacion mas alta del Top-K por consulta)
    entre las preguntas CON respuesta (`preguntas_eval.json`) y las preguntas SIN
    respuesta (`preguntas_abstencion.json`) para sugerir el umbral de corte.

    Respecto a la version anterior:
      - `umbral_sugerido` es el punto medio del tramo optimo (no el primer umbral que empata).
      - `margen_hueco` = pos_min - neg_max (> 0 si hay separacion perfecta; cuanto mayor, mas robusto).
      - `bacc_loo`: accuracy balanceada leave-one-out (estimacion fuera de muestra).
    """
    df = pl.DataFrame(registros_scores)
    resumen_umbrales: list[dict[str, Any]] = []

    for (rec, rer), grupo in df.group_by(["recuperador", "reranker"], maintain_order=True):
        pos = grupo.filter(pl.col("es_contestable"))["max_score"].to_numpy()
        neg = grupo.filter(~pl.col("es_contestable"))["max_score"].to_numpy()
        if len(pos) == 0 or len(neg) == 0:
            continue

        umbral, bacc = _umbral_punto_medio(pos, neg)
        tpr = float(np.mean(pos >= umbral))
        tnr = float(np.mean(neg < umbral))
        bacc_loo = _bacc_leave_one_out(pos, neg)

        resumen_umbrales.append(
            {
                "recuperador": rec,
                "reranker": rer,
                "n_pos": int(len(pos)),
                "pos_min": round(float(np.min(pos)), 4),
                "pos_p10": round(float(np.percentile(pos, 10)), 4),
                "pos_mediana": round(float(np.median(pos)), 4),
                "n_neg": int(len(neg)),
                "neg_mediana": round(float(np.median(neg)), 4),
                "neg_max": round(float(np.max(neg)), 4),
                "margen_hueco": round(float(np.min(pos) - np.max(neg)), 4),
                "umbral_sugerido": round(umbral, 3),
                "acc_balanceada": round(bacc, 4),
                "acierto_pos": round(tpr, 4),
                "rechazo_neg": round(tnr, 4),
                "bacc_loo": None if bacc_loo is None else round(bacc_loo, 4),
            }
        )

    return resumen_umbrales


def evaluar_con_corte(
    pregunta: dict[str, Any],
    pares_ordenados: list[tuple[str, float]],
    chunks_por_id: dict[str, dict[str, Any]],
    corte: float,
    k_eval: int = 5,
) -> dict[str, Any]:
    """
    Metricas del Top-5 cuando se descartan los chunks cuyo score de reranker es < `corte`.
    Un contexto puede quedar con menos de 5 chunks (o vacio). El ruido AACC se calcula sobre
    los chunks que se conservan (0 si no queda ninguno, igual que en `evaluar_top_k_rerank`).
    """
    ids = [cid for cid, sc in pares_ordenados[:k_eval] if sc >= corte]
    relevantes = set(pregunta["chunks_relevantes"])
    if ids:
        recall = fase0a.recall_en_k(ids, relevantes, k_eval)
        mrr = fase0a.mrr_en_k(ids, relevantes, k_eval)
        ndcg = fase0a.ndcg_en_k(ids, relevantes, k_eval)
    else:
        recall = mrr = ndcg = 0.0

    aacc_5: float | None = None
    aacc_ausentes_5: float | None = None
    if pregunta.get("tipo_necesidad_esperado") != "altas_capacidades":
        aacc_5 = sum(
            1 for cid in ids if chunks_por_id[cid]["tipo_necesidad"] == "altas_capacidades"
        ) / max(len(ids), 1)
        if pregunta.get("categoria") == "terminos_ausentes":
            aacc_ausentes_5 = aacc_5

    return {
        "corte": corte,
        "n_chunks": len(ids),
        "recall_5": recall,
        "mrr_5": mrr,
        "ndcg_5": ndcg,
        "pct_aacc_no_aacc_5": aacc_5,
        "pct_aacc_ausentes_5": aacc_ausentes_5,
    }


def resumir_cortes(filas_cortes: list[dict[str, Any]]) -> pl.DataFrame:
    """Agrupa por (recuperador, reranker, corte) el efecto del corte de score por chunk."""
    df = pl.DataFrame(filas_cortes, infer_schema_length=None)
    return (
        df.group_by(["recuperador", "reranker", "corte"], maintain_order=True)
        .agg(
            pl.len().alias("n_preguntas"),
            pl.col("recall_5").mean().round(4).alias("Recall@5"),
            pl.col("mrr_5").mean().round(4).alias("MRR@5"),
            pl.col("ndcg_5").mean().round(4).alias("nDCG@5"),
            pl.col("n_chunks").mean().round(2).alias("chunks_medios"),
            (pl.col("n_chunks") == 0).mean().round(4).alias("pct_sin_contexto"),
            pl.col("pct_aacc_ausentes_5")
            .cast(pl.Float64)
            .drop_nulls()
            .mean()
            .round(4)
            .alias("AACC_ausentes@5"),
        )
        .sort(["recuperador", "reranker", "corte"])
    )


def resumir_resultados(filas_detalle: list[dict[str, Any]]) -> pl.DataFrame:
    """Agrupa las metricas de Fase 0B por (recuperador, reranker) con Polars."""
    df = pl.DataFrame(filas_detalle, infer_schema_length=None)
    return (
        df.group_by(["recuperador", "reranker"], maintain_order=True)
        .agg(
            pl.len().alias("n_preguntas"),
            pl.col("recall_5").mean().round(4).alias("Recall@5"),
            pl.col("hit_5").mean().round(4).alias("Hit@5"),
            pl.col("doc_hit_5").mean().round(4).alias("DocHit@5"),
            pl.col("mrr_5").mean().round(4).alias("MRR@5"),
            pl.col("ndcg_5").mean().round(4).alias("nDCG@5"),
            pl.col("ndcg_10").mean().round(4).alias("nDCG@10"),
            pl.col("pct_aacc_no_aacc_5")
            .cast(pl.Float64)
            .drop_nulls()
            .mean()
            .round(4)
            .alias("AACC@5"),
            pl.col("pct_aacc_ausentes_5")
            .cast(pl.Float64)
            .drop_nulls()
            .mean()
            .round(4)
            .alias("AACC_ausentes@5"),
            pl.col("latencia_rerank_ms").mean().round(1).alias("latencia_ms"),
            pl.col("latencia_rerank_ms").median().round(1).alias("latencia_mediana_ms"),
            pl.col("vram_modelo_gib").first().alias("vram_modelo_gib"),
            pl.col("vram_pico_gib").max().alias("vram_pico_gib"),
        )
        .sort(["recuperador", "nDCG@5"], descending=[False, True])
    )


# ==============================================================================
# 6. ORQUESTACION PRINCIPAL
# ==============================================================================
def parsear_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Benchmark Fase 0B de rerankers sobre candidatos de ChromaDB."
    )
    parser.add_argument(
        "--modelos",
        nargs="+",
        default=list(CATALOGO_RERANKERS.keys()),
        choices=list(CATALOGO_RERANKERS.keys()) + ["todos"],
        help="Rerankers a evaluar (por defecto: todos).",
    )
    parser.add_argument(
        "--recuperadores",
        nargs="+",
        default=list(CATALOGO_RECUPERADORES.keys()),
        choices=list(CATALOGO_RECUPERADORES.keys()) + ["todos"],
        help="Recuperadores base de Fase 0A que aportan los candidatos.",
    )
    parser.add_argument(
        "--top-candidatos",
        type=int,
        default=20,
        help="Numero de candidatos Top-K enviados al reranker (def: 20; doc: 15-20).",
    )
    parser.add_argument(
        "--instruccion",
        default="estricta",
        choices=list(INSTRUCCIONES.keys()),
        help="Instruccion de relevancia para Qwen3-Reranker (def: estricta = la original).",
    )
    parser.add_argument(
        "--top-rerank",
        type=int,
        default=0,
        help="Reordena solo los N primeros candidatos (0 = todos). Con N < 10 las metricas @10 "
        "no son comparables con las del baseline.",
    )
    parser.add_argument(
        "--cortes-score",
        type=float,
        nargs="+",
        default=[0.5, 0.7, 0.9],
        help="Cortes de score por chunk a evaluar en resumen_cortes_score.csv.",
    )
    parser.add_argument(
        "--etiqueta",
        default="",
        help="Texto libre que se anade como sufijo a los ficheros de resultados.",
    )
    parser.add_argument(
        "--usar-cache-candidatos",
        action="store_true",
        help="Reutiliza benchmark/reranker/candidatos_cache.json si ya existe.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=0,
        help="Batch size de inferencia del reranker (0 = auto: 8 en GPU, 4 en CPU).",
    )
    parser.add_argument(
        "--dispositivo",
        default="auto",
        choices=["auto", "cuda", "cpu"],
        help="Dispositivo de ejecucion (def: auto).",
    )
    parser.add_argument(
        "--chroma-dir",
        type=Path,
        default=DIR_CHROMA,
        help="Directorio persistente de ChromaDB creado en Fase 0A.",
    )
    return parser.parse_args()


def construir_sufijo(args: argparse.Namespace) -> str:
    """Sufijo para los ficheros de resultados cuando se sale de la configuracion por defecto."""
    partes: list[str] = []
    if args.instruccion != "estricta":
        partes.append(args.instruccion)
    if args.top_rerank > 0:
        partes.append(f"top{args.top_rerank}")
    if args.etiqueta:
        partes.append(args.etiqueta)
    return ("_" + "_".join(partes)) if partes else ""


def main() -> None:
    args = parsear_args()
    rerankers_elegidos = (
        list(CATALOGO_RERANKERS.keys())
        if "todos" in args.modelos
        else list(dict.fromkeys(args.modelos))
    )
    recuperadores_elegidos = (
        list(CATALOGO_RECUPERADORES.keys())
        if "todos" in args.recuperadores
        else list(dict.fromkeys(args.recuperadores))
    )
    dispositivo = fase0a.resolver_dispositivo(args.dispositivo)
    batch_size = args.batch_size if args.batch_size > 0 else (8 if dispositivo == "cuda" else 4)
    instruccion = INSTRUCCIONES[args.instruccion]
    sufijo = construir_sufijo(args)
    cortes = sorted(set(args.cortes_score))

    print(
        f"Dispositivo activo: {dispositivo} | Batch size reranker: {batch_size} | "
        f"Top candidatos: {args.top_candidatos} | Top rerank: {args.top_rerank or 'todos'} | "
        f"Instruccion: {args.instruccion}"
    )

    # 1. Cargar corpus limpio, diccionario, preguntas de evaluacion y preguntas de abstencion
    chunks, chunks_por_id = fase0a.cargar_corpus(RUTA_CHUNKS)
    diccionario = fase0a.cargar_diccionario_necesidades(RUTA_DICCIONARIO)
    with open(RUTA_PREGUNTAS_EVAL, encoding="utf-8") as f:
        preguntas_eval = json.load(f)["preguntas"]
    with open(RUTA_PREGUNTAS_ABSTENCION, encoding="utf-8") as f:
        preguntas_abs = json.load(f)["preguntas"]

    todas_preguntas = preguntas_eval + preguntas_abs
    print(
        f"Corpus: {len(chunks)} chunks | Preguntas eval: {len(preguntas_eval)} | "
        f"Preguntas abstencion: {len(preguntas_abs)}"
    )
    if len(preguntas_abs) < 20:
        print(
            f"[Aviso] Solo hay {len(preguntas_abs)} preguntas de abstencion: el umbral sugerido "
            "es poco fiable. Conviene ampliar a 20-30 con casos cercanos al corpus."
        )

    # 2. Fase 1: Obtener o cargar cache de candidatos Top-K (con correccion multi-etiqueta TGD)
    if args.usar_cache_candidatos and RUTA_CACHE_CANDIDATOS.exists():
        print(f"[Cache] Reutilizando candidatos guardados en {RUTA_CACHE_CANDIDATOS}")
        with open(RUTA_CACHE_CANDIDATOS, encoding="utf-8") as f:
            candidatos_por_rec = json.load(f)
        faltan = [r for r in recuperadores_elegidos if r not in candidatos_por_rec]
        if faltan:
            raise RuntimeError(
                f"La cache no contiene los recuperadores {faltan}. "
                "Ejecuta sin --usar-cache-candidatos para regenerarla."
            )
        longitudes = {
            len(ids) for r in recuperadores_elegidos for ids in candidatos_por_rec[r].values()
        }
        if longitudes != {args.top_candidatos}:
            print(
                f"[Aviso] La cache tiene listas de longitud {sorted(longitudes)} y "
                f"--top-candidatos es {args.top_candidatos}; se usan las de la cache."
            )
    else:
        candidatos_por_rec = recuperar_candidatos_base(
            preguntas=todas_preguntas,
            recuperadores_elegidos=recuperadores_elegidos,
            chunks=chunks,
            diccionario=diccionario,
            chroma_dir=args.chroma_dir,
            top_candidatos=args.top_candidatos,
            dispositivo=dispositivo,
        )
        with open(RUTA_CACHE_CANDIDATOS, "w", encoding="utf-8") as f:
            json.dump(candidatos_por_rec, f, ensure_ascii=False, indent=2)
        print(f"[Cache] Candidatos guardados en {RUTA_CACHE_CANDIDATOS}")

    # 3. Baseline sin rerank (orden original devuelto por cada recuperador base)
    filas_detalle: list[dict[str, Any]] = []
    filas_cortes: list[dict[str, Any]] = []
    registros_completos: list[dict[str, Any]] = []
    registros_scores_abstencion: list[dict[str, Any]] = []

    for rec in recuperadores_elegidos:
        for preg in preguntas_eval:
            ids_base = candidatos_por_rec[rec][preg["id"]]
            metricas = evaluar_top_k_rerank(preg, ids_base, chunks_por_id)
            filas_detalle.append(
                {
                    "recuperador": rec,
                    "reranker": "sin_rerank",
                    "pregunta_id": preg["id"],
                    "categoria": preg["categoria"],
                    "latencia_rerank_ms": 0.0,
                    "vram_modelo_gib": None,
                    "vram_pico_gib": None,
                    **metricas,
                }
            )

    # 4. Fase 2: Cargar un reranker cada vez, reordenar los candidatos y medir abstencion
    usa_cuda = dispositivo == "cuda" and torch.cuda.is_available()
    gib = 1024**3

    for clave_rer in rerankers_elegidos:
        cfg_rer = CATALOGO_RERANKERS[clave_rer]
        if usa_cuda:
            torch.cuda.empty_cache()
            torch.cuda.reset_peak_memory_stats()

        reranker = cargar_reranker(cfg_rer, dispositivo, instruccion)
        try:
            # VRAM ocupada solo por el modelo (pesos), antes de inferir
            vram_modelo_gib = round(torch.cuda.memory_allocated() / gib, 2) if usa_cuda else None

            # Calentamiento: la primera inferencia incluye inicializaciones que falsean la latencia
            p0 = todas_preguntas[0]
            ids_calentamiento = candidatos_por_rec[recuperadores_elegidos[0]][p0["id"]][:4]
            reranker.puntuar(
                p0["consulta"],
                [chunks_por_id[cid]["texto_contexto"] for cid in ids_calentamiento],
                batch_size=batch_size,
            )

            for rec in recuperadores_elegidos:
                for preg in todas_preguntas:
                    ids_cand = candidatos_por_rec[rec][preg["id"]]
                    if args.top_rerank > 0:
                        ids_cand = ids_cand[: args.top_rerank]
                    docs_cand = [chunks_por_id[cid]["texto_contexto"] for cid in ids_cand]

                    if usa_cuda:
                        torch.cuda.reset_peak_memory_stats()
                    t0 = time.perf_counter()
                    scores = reranker.puntuar(preg["consulta"], docs_cand, batch_size=batch_size)
                    latencia_ms = (time.perf_counter() - t0) * 1000.0

                    # Pico de VRAM de ESTA consulta (se reporta el maximo por grupo en el resumen)
                    vram_pico_gib = (
                        round(torch.cuda.max_memory_allocated() / gib, 2) if usa_cuda else None
                    )

                    pares_ordenados = sorted(
                        zip(ids_cand, scores), key=lambda x: x[1], reverse=True
                    )
                    ids_ordenados = [cid for cid, _ in pares_ordenados]
                    max_score = float(pares_ordenados[0][1]) if pares_ordenados else 0.0
                    es_contestable = bool(preg.get("chunks_relevantes"))

                    registros_scores_abstencion.append(
                        {
                            "recuperador": rec,
                            "reranker": cfg_rer.clave,
                            "pregunta_id": preg["id"],
                            "es_contestable": es_contestable,
                            "max_score": round(max_score, 4),
                            "top5_scores": [round(s, 4) for _, s in pares_ordenados[:5]],
                        }
                    )

                    fila = {
                        "recuperador": rec,
                        "reranker": cfg_rer.clave,
                        "pregunta_id": preg["id"],
                        "categoria": preg["categoria"],
                        "latencia_rerank_ms": round(latencia_ms, 2),
                        "vram_modelo_gib": vram_modelo_gib,
                        "vram_pico_gib": vram_pico_gib,
                    }
                    if es_contestable:
                        fila.update(evaluar_top_k_rerank(preg, ids_ordenados, chunks_por_id))
                        filas_detalle.append(dict(fila))
                        for corte in cortes:
                            filas_cortes.append(
                                {
                                    "recuperador": rec,
                                    "reranker": cfg_rer.clave,
                                    "pregunta_id": preg["id"],
                                    "categoria": preg["categoria"],
                                    **evaluar_con_corte(
                                        preg, pares_ordenados, chunks_por_id, corte
                                    ),
                                }
                            )

                    registros_completos.append(
                        {
                            **fila,
                            "es_contestable": es_contestable,
                            "consulta": preg["consulta"],
                            "max_score": round(max_score, 4),
                            "chunks_relevantes": preg.get("chunks_relevantes", []),
                            "top5_rerankeados": [
                                {
                                    "chunk_id": cid,
                                    "score": round(sc, 4),
                                    "doc_id": chunks_por_id[cid]["doc_id"],
                                    "documento": chunks_por_id[cid]["documento"],
                                    "tipo_necesidad": chunks_por_id[cid]["tipo_necesidad"],
                                    "secciones": chunks_por_id[cid]["secciones"],
                                }
                                for cid, sc in pares_ordenados[:5]
                            ],
                        }
                    )
        finally:
            liberar_reranker(reranker)

    # 5. Guardar tablas y detalle en benchmark/reranker/resultados/
    DIR_RESULTADOS.mkdir(parents=True, exist_ok=True)
    df_resumen = resumir_resultados(filas_detalle)
    umbrales = calibrar_umbral_abstencion(registros_scores_abstencion)
    df_abstencion = pl.DataFrame(umbrales, infer_schema_length=None).sort(
        ["recuperador", "acc_balanceada"], descending=[False, True]
    )
    df_cortes = resumir_cortes(filas_cortes)

    ruta_csv = DIR_RESULTADOS / f"resumen_rerankers{sufijo}.csv"
    ruta_abs_csv = DIR_RESULTADOS / f"resumen_abstencion{sufijo}.csv"
    ruta_cortes_csv = DIR_RESULTADOS / f"resumen_cortes_score{sufijo}.csv"
    ruta_json = DIR_RESULTADOS / f"detalle_rerankers{sufijo}.json"

    df_resumen.write_csv(ruta_csv)
    df_abstencion.write_csv(ruta_abs_csv)
    df_cortes.write_csv(ruta_cortes_csv)
    with open(ruta_json, "w", encoding="utf-8") as f:
        json.dump(registros_completos, f, ensure_ascii=False, indent=2)

    print("\n================ RESUMEN BENCHMARK RERANKERS (FASE 0B) ================")
    print(df_resumen)
    print("\n================ CALIBRACION UMBRAL ABSTENCION ========================")
    print(df_abstencion)
    print("\n================ CORTE DE SCORE POR CHUNK =============================")
    print(df_cortes)
    print(
        f"\nResultados guardados en:\n  - {ruta_csv}\n  - {ruta_abs_csv}\n"
        f"  - {ruta_cortes_csv}\n  - {ruta_json}"
    )


if __name__ == "__main__":
    main()
