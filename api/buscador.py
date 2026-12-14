"""
buscador.py · La búsqueda del RAG: pregunta -> fragmentos + ¿hay respuesta?

  1. Embedding de la pregunta con pplx-embed-context (las mismas funciones del 05:
     si la pregunta se codificara distinto que los chunks, la búsqueda fallaría).
  2. Búsqueda kNN en Elasticsearch: CANDIDATOS fragmentos (filtro opcional por necesidad).
  3. Reranker Qwen3-Reranker-0.6B: puntúa cada candidato de 0 a 1 ("¿responde a la pregunta?").
  4. Se devuelven los k mejores; hay respuesta si el mejor supera el umbral.

El umbral (0.988) sale del benchmark (benchmark/2_rerankers.py) y SOLO vale con la misma
plantilla e instrucción del reranker y el mismo texto de cada fragmento: no cambiarlas sin
volver a calcularlo.
"""
import importlib.util
import logging
import threading
import time

from config import RAIZ

log = logging.getLogger("api.buscador")

# Campos de cada fragmento que se devuelven (el vector no: pesa mucho y no le sirve a nadie)
CAMPOS = ["chunk_id", "doc_id", "titulo_documento", "url", "tipo_necesidad", "nombre_necesidad",
          "tipo_documento", "organismo", "publico", "sensible", "secciones", "paginas",
          "texto", "texto_contexto", "anterior", "siguiente"]

# Texto de cada fragmento que lee el reranker. Debe ser el mismo que en el benchmark.
CAMPO_RERANKER = "texto_contexto"


# ---------------------------------------------------------------- reranker
class RerankerQwen:
    """
    Qwen3-Reranker: un LLM al que se pregunta "¿este documento responde?" y se mira la
    probabilidad de "yes". Plantilla e instrucción copiadas de benchmark/comun.py
    (RerankerQwenSiNo): con otras, el umbral del benchmark deja de valer.
    """
    INICIO = ('<|im_start|>system\nJudge whether the Document meets the requirements based on the '
              'Query and the Instruct provided. Note that the answer can only be "yes" or "no".'
              '<|im_end|>\n<|im_start|>user\n')
    FINAL = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
    INSTRUCCION = ("Dada la pregunta de un docente, decide si el fragmento de una guía educativa "
                   "la responde")
    LOTE = 4

    def __init__(self, repo):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.torch = torch
        self.dispositivo = "cuda" if torch.cuda.is_available() else "cpu"
        self.tok = AutoTokenizer.from_pretrained(repo, padding_side="left")
        self.modelo = AutoModelForCausalLM.from_pretrained(
            repo, dtype=torch.bfloat16 if self.dispositivo == "cuda" else torch.float32
        ).to(self.dispositivo).eval()
        self.id_si = self.tok.convert_tokens_to_ids("yes")
        self.id_no = self.tok.convert_tokens_to_ids("no")

    def puntuar(self, consulta, textos):
        notas = []
        for i in range(0, len(textos), self.LOTE):
            entradas = [f"{self.INICIO}<Instruct>: {self.INSTRUCCION}\n<Query>: {consulta}\n"
                        f"<Document>: {t}{self.FINAL}" for t in textos[i:i + self.LOTE]]
            lote = self.tok(entradas, padding=True, truncation=True, max_length=4096,
                            return_tensors="pt").to(self.dispositivo)
            with self.torch.no_grad():
                ultimo = self.modelo(**lote).logits[:, -1, :]
            si_no = ultimo[:, [self.id_no, self.id_si]].float()
            notas += self.torch.softmax(si_no, dim=1)[:, 1].tolist()
        return notas


# ---------------------------------------------------------------- conexión
def conectar_elastic(cfg):
    """Cliente de Elasticsearch con API key y certificado (como el 06)."""
    from elasticsearch import Elasticsearch
    opciones = {"request_timeout": 30, "retry_on_timeout": True, "max_retries": 2}
    if cfg.es_api_key:
        opciones["api_key"] = cfg.es_api_key
    if cfg.es_ca_cert:
        opciones["ca_certs"] = cfg.es_ca_cert
    return Elasticsearch(list(cfg.es_nodos), **opciones)


def modulo_05():
    """scripts/05_embeddings.py como módulo: cargar_modelo y codificar_consulta."""
    spec = importlib.util.spec_from_file_location("emb05", RAIZ / "scripts" / "05_embeddings.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# ---------------------------------------------------------------- buscador
class Buscador:
    def __init__(self, cfg, es, codificar, reranker):
        """
        cfg        Config
        es         cliente de Elasticsearch
        codificar  función pregunta -> vector (lista de floats)
        reranker   objeto con .puntuar(pregunta, textos) -> lista de notas 0..1
        """
        self.cfg, self.es, self.codificar, self.reranker = cfg, es, codificar, reranker
        self._gpu = threading.Lock()     # los modelos no admiten dos peticiones a la vez

    @classmethod
    def desde_config(cls, cfg):
        """Carga los modelos (una vez, al arrancar la API) y conecta con Elasticsearch."""
        emb = modulo_05()
        modelo = emb.cargar_modelo()
        log.info("Cargando reranker %s", cfg.reranker_modelo)
        reranker = RerankerQwen(cfg.reranker_modelo)
        return cls(cfg, conectar_elastic(cfg),
                   lambda pregunta: emb.codificar_consulta(modelo, pregunta), reranker)

    def buscar(self, pregunta, k=5, tipo_necesidad=None, modo="semantica", tipo_documento=None,
               organismo=None, desde=None, hasta=None):
        """
        modo  semantica       kNN con el embedding (entiende sinónimos y paráfrasis)
              palabras_clave  BM25 sobre texto, título y secciones (siglas, nombres exactos),
                              con fuzziness para erratas
              hibrida         las dos: se juntan los candidatos antes del reranker
        Filtros (opcionales): tipo_necesidad, tipo_documento, organismo (la fuente) y
        desde/hasta (fecha de carga en el índice, campo cargado_en).
        Sea cual sea el modo, el reranker puntúa todos los candidatos con la misma escala,
        así que el umbral de "hay respuesta" vale igual.
        """
        ms = {}
        filtro = filtros(tipo_necesidad, tipo_documento, organismo, desde, hasta)
        hits = {}

        if modo in ("semantica", "hibrida"):
            t = time.perf_counter()
            with self._gpu:
                vector = self.codificar(pregunta)
            ms["embedding"] = _ms(t)
            t = time.perf_counter()
            r = self.es.search(
                index=self.cfg.es_indice,
                knn={"field": "embedding", "query_vector": vector, "k": self.cfg.candidatos,
                     "num_candidates": max(100, self.cfg.candidatos * 5), "filter": filtro},
                size=self.cfg.candidatos, source=CAMPOS)
            ms["elastic"] = _ms(t)
            for h in r["hits"]["hits"]:
                hits.setdefault(h["_source"]["chunk_id"], h)

        if modo in ("palabras_clave", "hibrida"):
            t = time.perf_counter()
            r = self.es.search(
                index=self.cfg.es_indice,
                query={"bool": {
                    "must": [{"multi_match": {
                        "query": pregunta,
                        "fields": ["texto", "titulo_documento^2", "secciones^1.5",
                                   "nombre_necesidad^2"],
                        "fuzziness": "AUTO", "prefix_length": 2}}],
                    "filter": filtro}},
                size=self.cfg.candidatos, source=CAMPOS)
            ms["elastic_bm25"] = _ms(t)
            for h in r["hits"]["hits"]:
                hits.setdefault(h["_source"]["chunk_id"], h)

        candidatos = list(hits.values())
        if not candidatos:
            return {"hay_respuesta": False, "puntuacion_max": None,
                    "umbral": self.cfg.reranker_umbral, "fragmentos": [], "ms": ms}

        t = time.perf_counter()
        textos = [h["_source"].get(CAMPO_RERANKER) or h["_source"].get("texto") or ""
                  for h in candidatos]
        with self._gpu:
            notas = self.reranker.puntuar(pregunta, textos)
        ms["reranker"] = _ms(t)

        orden = sorted(zip(candidatos, notas), key=lambda par: par[1], reverse=True)[:k]
        fragmentos = [{**{c: h["_source"].get(c) for c in CAMPOS},
                       "puntuacion_vector": round(h["_score"], 4),
                       "puntuacion_reranker": round(nota, 4)} for h, nota in orden]
        mejor = fragmentos[0]["puntuacion_reranker"]
        return {"hay_respuesta": mejor >= self.cfg.reranker_umbral, "puntuacion_max": mejor,
                "umbral": self.cfg.reranker_umbral, "fragmentos": fragmentos, "ms": ms}

    def necesidades(self):
        r = self.es.search(index=self.cfg.es_indice, size=0, aggs={
            "tipos": {"terms": {"field": "tipo_necesidad", "size": 50},
                      "aggs": {"nombre": {"terms": {"field": "nombre_necesidad.raw", "size": 1}}}}})
        return [{"tipo_necesidad": b["key"], "chunks": b["doc_count"],
                 "nombre": (b["nombre"]["buckets"] or [{"key": None}])[0]["key"]}
                for b in r["aggregations"]["tipos"]["buckets"]]

    def estadisticas(self, campo="tipo_necesidad", tipo_necesidad=None, tipo_documento=None,
                     organismo=None, desde=None, hasta=None):
        """
        Agregación para preguntas de "cuántos": cuántos fragmentos y cuántos documentos
        distintos hay por cada valor de `campo` (necesidad, tipo de documento, fuente o
        público), con los filtros que se pidan. Sub-agregación: documentos distintos.
        """
        if campo not in CAMPOS_ESTADISTICAS:
            raise ValueError(f"campo no permitido: {campo}")
        r = self.es.search(
            index=self.cfg.es_indice, size=0,
            query={"bool": {"filter": filtros(tipo_necesidad, tipo_documento, organismo,
                                              desde, hasta)}},
            aggs={"grupos": {"terms": {"field": campo, "size": 60},
                             "aggs": {"documentos": {"cardinality": {"field": "doc_id"}}}},
                  "documentos": {"cardinality": {"field": "doc_id"}}})
        a = r["aggregations"]
        return {"campo": campo,
                "total_fragmentos": r["hits"]["total"]["value"],
                "total_documentos": a["documentos"]["value"],
                "grupos": [{"valor": b["key"], "fragmentos": b["doc_count"],
                            "documentos": b["documentos"]["value"]}
                           for b in a["grupos"]["buckets"]]}

    def evolucion(self, intervalo="month", campo=None, tipo_necesidad=None, tipo_documento=None,
                  organismo=None, desde=None, hasta=None):
        """
        Comparativa entre periodos: cuántos fragmentos y documentos distintos entraron en el
        corpus en cada periodo (date_histogram sobre `cargado_en`). Con `campo`, cada periodo
        se reparte además por necesidad, tipo de documento, fuente... (sub-agregación terms).
        Los periodos sin datos también salen (con 0), para que la comparación sea honesta.
        """
        if intervalo not in INTERVALOS:
            raise ValueError(f"intervalo no permitido: {intervalo}")
        if campo is not None and campo not in CAMPOS_ESTADISTICAS:
            raise ValueError(f"campo no permitido: {campo}")
        histograma = {"field": "cargado_en", "calendar_interval": intervalo,
                      "format": INTERVALOS[intervalo], "min_doc_count": 0}
        if desde or hasta:
            # extended_bounds se lee con el "format" del histograma (yyyy-MM, yyyy...): una fecha
            # completa con intervalo mes daba error 400. Se recorta al formato del intervalo.
            largo = len(INTERVALOS[intervalo])
            histograma["extended_bounds"] = {k: str(v)[:largo] for k, v in
                                             (("min", desde), ("max", hasta)) if v}
        sub = {"documentos": {"cardinality": {"field": "doc_id"}}}
        if campo:
            sub["grupos"] = {"terms": {"field": campo, "size": 20},
                             "aggs": {"documentos": {"cardinality": {"field": "doc_id"}}}}
        r = self.es.search(
            index=self.cfg.es_indice, size=0,
            query={"bool": {"filter": filtros(tipo_necesidad, tipo_documento, organismo,
                                              desde, hasta)}},
            aggs={"periodos": {"date_histogram": histograma, "aggs": sub},
                  "documentos": {"cardinality": {"field": "doc_id"}}})
        a = r["aggregations"]
        periodos = []
        for b in a["periodos"]["buckets"]:
            periodo = {"periodo": b.get("key_as_string", b["key"]), "fragmentos": b["doc_count"],
                       "documentos": b["documentos"]["value"]}
            if campo:
                periodo["grupos"] = [{"valor": g["key"], "fragmentos": g["doc_count"],
                                      "documentos": g["documentos"]["value"]}
                                     for g in b["grupos"]["buckets"]]
            periodos.append(periodo)
        return {"intervalo": intervalo, "campo": campo,
                "total_fragmentos": r["hits"]["total"]["value"],
                "total_documentos": a["documentos"]["value"], "periodos": periodos}

    def documentos_en_indice(self):
        return self.es.count(index=self.cfg.es_indice)["count"]


# Campos por los que se puede agrupar en /estadisticas (todos keyword en el índice)
CAMPOS_ESTADISTICAS = ("tipo_necesidad", "tipo_documento", "organismo", "publico", "origen")

# Intervalos de /evolucion (calendar_interval de Elasticsearch) y cómo se escribe cada periodo
INTERVALOS = {"day": "yyyy-MM-dd", "week": "yyyy-MM-dd", "month": "yyyy-MM", "year": "yyyy"}


def filtros(tipo_necesidad=None, tipo_documento=None, organismo=None, desde=None, hasta=None):
    """Filtros de Elasticsearch (van en `filter`: no puntúan y se cachean)."""
    f = []
    if tipo_necesidad:
        f.append({"term": {"tipo_necesidad": tipo_necesidad}})
    if tipo_documento:
        f.append({"term": {"tipo_documento": tipo_documento}})
    if organismo:
        f.append({"term": {"organismo": organismo}})
    if desde or hasta:
        rango = {}
        if desde:
            rango["gte"] = desde
        if hasta:
            rango["lte"] = hasta
        f.append({"range": {"cargado_en": rango}})
    return f


def _ms(inicio):
    return round((time.perf_counter() - inicio) * 1000)
