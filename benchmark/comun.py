"""
comun.py · Funciones que usan los 4 benchmarks
==============================================

Aquí está todo lo que se repetiría en cada script:
  - dónde están los ficheros (rutas)
  - leer los chunks, las preguntas y la lista de modelos
  - las métricas para saber si un buscador acierta (Recall, MRR, nDCG...)
  - medir la memoria de la GPU y liberarla entre modelo y modelo
  - guardar los resultados en CSV

Los scripts 1_embeddings.py, 2_rerankers.py, 3_vision.py y 4_respuestas.py
hacen `import comun` y usan estas funciones.
"""
import csv
import gc
import hashlib
import json
import math
import random
import re
import unicodedata
from pathlib import Path

# ---------------------------------------------------------------------------
# 1. RUTAS
# ---------------------------------------------------------------------------
DIR_BENCHMARK = Path(__file__).resolve().parent          # .../benchmark
RAIZ = DIR_BENCHMARK.parent                               # raíz del repo
RUTA_CHUNKS = RAIZ / "data" / "clean" / "chunks_limpios.json"
DIR_DATOS = DIR_BENCHMARK / "datos"                       # preguntas y casos
DIR_RESULTADOS = DIR_BENCHMARK / "resultados"             # lo que sale (CSV, JSON)
DIR_CACHE = DIR_BENCHMARK / "cache"                       # vectores ya calculados (no se sube a git)
RUTA_MODELOS = DIR_BENCHMARK / "modelos.json"             # la lista de modelos a comparar


# ---------------------------------------------------------------------------
# 2. LEER DATOS
# ---------------------------------------------------------------------------
def leer_json(ruta):
    with open(ruta, encoding="utf-8") as f:
        return json.load(f)


def guardar_json(datos, ruta):
    Path(ruta).parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "w", encoding="utf-8", newline="\n") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)


def cargar_chunks():
    """Devuelve la lista de chunks limpios (los mismos que usará el RAG)."""
    return leer_json(RUTA_CHUNKS)


def huella_chunks(chunks):
    """
    Código corto que cambia si cambia el corpus. Sirve para no reutilizar
    vectores viejos de la caché si alguien vuelve a generar los chunks.
    """
    texto = "".join(c["chunk_id"] + c["texto_contexto"] for c in chunks)
    return hashlib.sha1(texto.encode("utf-8")).hexdigest()[:10]


def cargar_preguntas(uso="examen"):
    """
    Preguntas CON respuesta. Cada una dice qué chunks la responden.
      uso="examen" -> las que dan la nota final (por defecto)
      uso="ajuste" -> las que se usan para decidir umbrales
      uso="todas"  -> todas
    Separarlas evita "hacer trampa": si ajustamos algo mirando unas
    preguntas, la nota se da con OTRAS.
    """
    preguntas = leer_json(DIR_DATOS / "preguntas_recuperacion.json")["preguntas"]
    if uso == "todas":
        return preguntas
    return [p for p in preguntas if p["uso"] == uso]


def cargar_preguntas_abstencion():
    """Preguntas SIN respuesta en el corpus (comprobado con comprobar_abstencion.py)."""
    return leer_json(DIR_DATOS / "preguntas_abstencion.json")["preguntas"]


def cargar_modelos(tipo):
    """
    Lee modelos.json y devuelve los modelos de un tipo ("embeddings",
    "rerankers", "vision" o "respuestas") que tengan "activo": true.
    """
    todos = leer_json(RUTA_MODELOS)[tipo]
    return [m for m in todos if m.get("activo", True)]


def normalizar(texto):
    """Minúsculas y sin tildes: 'Atención' y 'atencion' cuentan igual."""
    texto = unicodedata.normalize("NFKD", (texto or "").lower())
    return "".join(c for c in texto if not unicodedata.combining(c))


# ---------------------------------------------------------------------------
# 3. MÉTRICAS DE BÚSQUEDA
# ---------------------------------------------------------------------------
# En todas: `encontrados` es la lista de chunk_id que devolvió el buscador,
# ordenada de mejor a peor; `correctos` es el conjunto de chunk_id que
# responden a la pregunta; `k` es cuántos resultados miramos (5, 10...).

def recall(encontrados, correctos, k):
    """De los chunks correctos, ¿qué parte aparece entre los k primeros? (0 a 1)"""
    if not correctos:
        return 0.0
    return len(set(encontrados[:k]) & correctos) / len(correctos)


def mrr(encontrados, correctos, k):
    """
    1 / posición del PRIMER chunk correcto. Si sale el 1º -> 1; el 2º -> 0,5;
    el 4º -> 0,25; si no sale en los k primeros -> 0. Premia acertar arriba.
    """
    for posicion, chunk_id in enumerate(encontrados[:k], start=1):
        if chunk_id in correctos:
            return 1.0 / posicion
    return 0.0


def ndcg(encontrados, correctos, k):
    """
    Nota de 0 a 1 que mira TODO el orden: cada acierto suma más cuanto más
    arriba esté. Se divide entre la nota del orden perfecto para que 1 = perfecto.
    """
    dcg = sum(1.0 / math.log2(pos + 1)
              for pos, cid in enumerate(encontrados[:k], start=1) if cid in correctos)
    ideal = sum(1.0 / math.log2(pos + 1) for pos in range(1, min(len(correctos), k) + 1))
    return dcg / ideal if ideal else 0.0


def acierto_documento(encontrados, docs_correctos, k, doc_de_chunk):
    """1 si entre los k primeros hay algún chunk de un documento correcto, si no 0."""
    return float(any(doc_de_chunk[cid] in docs_correctos for cid in encontrados[:k]))


def metricas_pregunta(encontrados, pregunta, doc_de_chunk, k):
    """Calcula todas las métricas de una pregunta y las devuelve en un diccionario."""
    correctos = set(pregunta["chunks_relevantes"])
    docs = set(pregunta["docs_relevantes"])
    return {
        f"recall@{k}": recall(encontrados, correctos, k),
        f"mrr@{k}": mrr(encontrados, correctos, k),
        f"ndcg@{k}": ndcg(encontrados, correctos, k),
        f"doc@{k}": acierto_documento(encontrados, docs, k, doc_de_chunk),
    }


def media(valores):
    valores = list(valores)
    return sum(valores) / len(valores) if valores else 0.0


def intervalo_95(valores, repeticiones=2000, semilla=42):
    """
    Intervalo de confianza del 95 % de la media (método bootstrap):
    se repite muchas veces la media cogiendo preguntas al azar (con repetición)
    y nos quedamos con el 2,5 % y el 97,5 %. Si los intervalos de dos modelos
    se solapan mucho, NO podemos decir que uno sea mejor que otro.
    """
    valores = list(valores)
    if len(valores) < 2:
        return (media(valores), media(valores))
    azar = random.Random(semilla)
    medias = sorted(media(azar.choices(valores, k=len(valores))) for _ in range(repeticiones))
    return (medias[int(0.025 * repeticiones)], medias[int(0.975 * repeticiones) - 1])


def auc(puntos_si, puntos_no):
    """
    Probabilidad de que una pregunta CON respuesta saque más puntuación que una
    SIN respuesta. 1 = las separa perfectamente; 0,5 = como tirar una moneda.
    Sirve para saber si el reranker "sabe" cuándo no hay respuesta.
    """
    if not puntos_si or not puntos_no:
        return float("nan")
    gana = sum(1.0 if a > b else 0.5 if a == b else 0.0 for a in puntos_si for b in puntos_no)
    return gana / (len(puntos_si) * len(puntos_no))


# ---------------------------------------------------------------------------
# 4. GPU
# ---------------------------------------------------------------------------
def liberar_gpu():
    """Borra de la GPU lo que ya no se usa, para que el siguiente modelo empiece limpio."""
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            torch.cuda.reset_peak_memory_stats()
    except ImportError:
        pass


def vram_pico_gb():
    """Memoria máxima de GPU usada desde el último liberar_gpu(), en GB."""
    try:
        import torch
        if torch.cuda.is_available():
            return round(torch.cuda.max_memory_allocated() / 1024**3, 2)
    except ImportError:
        pass
    return None


# ---------------------------------------------------------------------------
# 5. BUSCAR CON UN MODELO DE EMBEDDINGS (lo usan 1, 2 y 4)
# ---------------------------------------------------------------------------
def cargar_embedding(cfg):
    """Descarga (la primera vez) y carga un modelo de embeddings de Hugging Face."""
    import torch
    from sentence_transformers import SentenceTransformer

    dispositivo = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"\n=== {cfg['nombre']}  ({cfg['repo']}) en {dispositivo}")
    if cfg.get("tipo") == "contextual":
        return EmbeddingContextual(cfg, dispositivo)
    return SentenceTransformer(
        cfg["repo"],
        device=dispositivo,
        trust_remote_code=True,                    # algunos modelos nuevos traen código propio
        model_kwargs={"dtype": torch.bfloat16} if dispositivo == "cuda" else {},
    )


class EmbeddingContextual:
    """
    Embeddings "contextuales" (pplx-embed-context de Perplexity).
    Un modelo normal convierte cada chunk por separado. Este lee varios chunks
    seguidos del MISMO documento a la vez, así cada vector "sabe" de qué
    documento viene aunque el chunk sea corto. Por eso necesita su propio código.
    """

    MAX_TOKENS_VENTANA = 6000   # los documentos largos se cortan en trozos de este tamaño

    def __init__(self, cfg, dispositivo):
        import torch
        from transformers import AutoModel

        self.modelo = AutoModel.from_pretrained(
            cfg["repo"], trust_remote_code=True,
            dtype=torch.bfloat16 if dispositivo == "cuda" else torch.float32,
        ).to(dispositivo).eval()

    def encode(self, textos, **_):
        """Para las preguntas: cada pregunta es un "documento" de un solo trozo."""
        import numpy as np
        salidas = self.modelo.encode([[t] for t in textos], normalize_embeddings=True)
        return np.vstack(salidas).astype("float32")

    def encode_chunks(self, chunks, textos):
        """Para los chunks: los agrupa por documento (en orden) y los codifica juntos."""
        import numpy as np

        ventanas, posiciones = [], []          # textos de cada ventana y su posición en `chunks`
        doc_actual, tokens = None, 0
        for i, (c, t) in enumerate(zip(chunks, textos)):
            n = int(c.get("n_tokens") or 200)
            if not ventanas or c["doc_id"] != doc_actual or tokens + n > self.MAX_TOKENS_VENTANA:
                ventanas.append([])
                posiciones.append([])
                doc_actual, tokens = c["doc_id"], 0
            ventanas[-1].append(t)
            posiciones[-1].append(i)
            tokens += n

        salidas = self.modelo.encode(ventanas, batch_size=2, normalize_embeddings=True,
                                     show_progress_bar=True)
        vectores = np.zeros((len(chunks), salidas[0].shape[1]), dtype="float32")
        for pos, vecs in zip(posiciones, salidas):
            vectores[pos] = np.asarray(vecs, dtype="float32")
        return vectores


def texto_documento(chunk, cfg):
    """Rellena la plantilla del modelo con el texto del chunk (y su título)."""
    return cfg["plantilla_documento"].format(
        texto=chunk["texto_contexto"],
        titulo=(chunk.get("titulo_documento") or "none").strip(),
    )


def texto_consulta(consulta, cfg):
    return cfg["plantilla_consulta"].format(consulta=consulta)


def vectores_documentos(modelo, cfg, chunks):
    """
    Convierte TODOS los chunks en vectores (esto es "indexar").
    Se guardan en benchmark/cache para no repetirlo en los scripts 2 y 4.
    Devuelve (matriz de vectores, segundos que tardó; 0 si venía de la caché).
    """
    import time
    import numpy as np

    ruta = DIR_CACHE / f"{nombre_fichero(cfg['nombre'])}_{huella_chunks(chunks)}.npy"
    if ruta.exists():
        print(f"  Vectores de los chunks leídos de la caché ({ruta.name})")
        return np.load(ruta), 0.0

    inicio = time.perf_counter()
    textos = [texto_documento(c, cfg) for c in chunks]
    if cfg.get("tipo") == "contextual":
        vectores = modelo.encode_chunks(chunks, textos)
    else:
        vectores = modelo.encode(textos, batch_size=16, normalize_embeddings=True,
                                 show_progress_bar=True, convert_to_numpy=True)
    segundos = time.perf_counter() - inicio
    DIR_CACHE.mkdir(parents=True, exist_ok=True)
    np.save(ruta, vectores.astype("float32"))
    return vectores, segundos


def buscar(modelo, cfg, consulta, vectores, chunks, k):
    """
    Devuelve los k chunk_id más parecidos a la consulta y sus puntuaciones.
    Como los vectores están normalizados, el producto escalar es la
    similitud del coseno (1 = idénticos, 0 = nada que ver).
    """
    v = modelo.encode([texto_consulta(consulta, cfg)], normalize_embeddings=True,
                      convert_to_numpy=True)[0]
    similitudes = vectores @ v
    mejores = similitudes.argsort()[::-1][:k]
    return [chunks[i]["chunk_id"] for i in mejores], [float(similitudes[i]) for i in mejores]


# ---------------------------------------------------------------------------
# 6. RERANKERS (los usan 2 y 4): dos tipos
# ---------------------------------------------------------------------------
class RerankerCrossEncoder:
    """La mayoría de rerankers: se cargan con sentence-transformers y dan una nota por par."""

    def __init__(self, cfg):
        import torch
        from sentence_transformers import CrossEncoder

        cuda = torch.cuda.is_available()
        self.modelo = CrossEncoder(cfg["repo"], device="cuda" if cuda else "cpu",
                                   trust_remote_code=True,
                                   model_kwargs={"dtype": torch.bfloat16} if cuda else {})

    def puntuar(self, consulta, textos):
        return [float(x) for x in self.modelo.predict([(consulta, t) for t in textos], batch_size=8)]


class RerankerQwenSiNo:
    """
    Los Qwen3-Reranker son un LLM al que se le pregunta "¿este documento responde?"
    y se mira la probabilidad de que conteste "yes". Hay que usar SU plantilla
    exacta (la de su ficha de Hugging Face); si no, puntúan peor.
    """
    INICIO = ('<|im_start|>system\nJudge whether the Document meets the requirements based on the '
              'Query and the Instruct provided. Note that the answer can only be "yes" or "no".'
              '<|im_end|>\n<|im_start|>user\n')
    FINAL = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
    INSTRUCCION = ("Dada la pregunta de un docente, decide si el fragmento de una guía educativa "
                   "la responde")

    def __init__(self, cfg):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.torch = torch
        self.dispositivo = "cuda" if torch.cuda.is_available() else "cpu"
        self.tok = AutoTokenizer.from_pretrained(cfg["repo"], padding_side="left")
        self.modelo = AutoModelForCausalLM.from_pretrained(
            cfg["repo"], dtype=torch.bfloat16 if self.dispositivo == "cuda" else torch.float32
        ).to(self.dispositivo).eval()
        self.id_si = self.tok.convert_tokens_to_ids("yes")
        self.id_no = self.tok.convert_tokens_to_ids("no")

    def puntuar(self, consulta, textos):
        notas = []
        for i in range(0, len(textos), 4):  # de 4 en 4 para no llenar la GPU
            entradas = [f"{self.INICIO}<Instruct>: {self.INSTRUCCION}\n<Query>: {consulta}\n"
                        f"<Document>: {t}{self.FINAL}" for t in textos[i:i + 4]]
            lote = self.tok(entradas, padding=True, truncation=True, max_length=4096,
                            return_tensors="pt").to(self.dispositivo)
            with self.torch.no_grad():
                ultimo = self.modelo(**lote).logits[:, -1, :]          # lo que diría a continuación
            si_no = ultimo[:, [self.id_no, self.id_si]].float()
            notas += self.torch.softmax(si_no, dim=1)[:, 1].tolist()  # probabilidad de "yes"
        return notas


def cargar_reranker(cfg):
    """Carga el reranker según su "tipo" en modelos.json."""
    print(f"\n=== {cfg['nombre']}  ({cfg['repo']})")
    tipos = {"cross_encoder": RerankerCrossEncoder, "qwen_si_no": RerankerQwenSiNo}
    return tipos[cfg["tipo"]](cfg)


# ---------------------------------------------------------------------------
# 7. LLAMAR A UN MODELO DE OLLAMA (lo usan 3 y 4)
# ---------------------------------------------------------------------------
TIMEOUT_S = 600     # segundos máximos por llamada
REINTENTOS = 2      # si una llamada falla, se repite hasta 2 veces más


def llamar_ollama(tag, prompt, imagenes=None, sistema=None, max_tokens=3000, contexto=None):
    """
    Manda un mensaje a un modelo de Ollama y devuelve su respuesta en texto.
    temperature=0 -> siempre responde lo mismo (resultados repetibles).
    think=False   -> sin "pensar en voz alta" (más rápido, como en el pipeline).
    contexto      -> tamaño de la ventana (num_ctx). Si se deja en None, Ollama usa
                     la suya (32K), que en los modelos grandes puede no caber entera
                     en la GPU: una parte pasa a la CPU y todo va MUY lento.
    Si falla (p. ej. timeout), lo reintenta; si sigue fallando, lanza el error.
    """
    import ollama

    mensajes = [{"role": "system", "content": sistema}] if sistema else []
    usuario = {"role": "user", "content": prompt}
    if imagenes:
        usuario["images"] = [str(RAIZ / ruta) for ruta in imagenes]
    mensajes.append(usuario)

    opciones = {"temperature": 0, "num_predict": max_tokens}
    if contexto:
        opciones["num_ctx"] = contexto
    cliente = ollama.Client(timeout=TIMEOUT_S)
    for intento in range(REINTENTOS + 1):
        try:
            respuesta = cliente.chat(model=tag, messages=mensajes, think=False,
                                     options=opciones)
            return respuesta["message"]["content"].strip()
        except Exception as error:
            print(f"    fallo (intento {intento + 1}): {str(error)[:120]}")
            if intento == REINTENTOS:
                raise


def calentar_ollama(tag, contexto=None):
    """
    Primera llamada que NO se cronometra: carga el modelo en la GPU.
    Sin esto, los primeros casos tardan mucho y pueden dar timeout.
    """
    print("  calentando (cargar el modelo en la GPU)...")
    llamar_ollama(tag, "Responde solo: ok", max_tokens=5, contexto=contexto)


def descargar_ollama(tag):
    """Saca el modelo de la GPU al terminar, para que el siguiente tenga sitio."""
    import ollama
    try:
        ollama.Client().generate(model=tag, prompt="", keep_alive=0)
    except Exception:
        pass


def leer_json_de_respuesta(texto):
    """Saca el primer {...} de la respuesta de un LLM (a veces añaden texto alrededor)."""
    return json.loads(re.search(r"\{.*\}", texto, re.DOTALL).group(0))


def familia(tag):
    """'gemma4:31b' -> 'gemma'. Sirve para avisar si el juez es pariente del evaluado."""
    return re.sub(r"[^a-z]", "", tag.lower().split("/")[-1].split(":")[0].split("-")[0])[:5]


# ---------------------------------------------------------------------------
# 8. GUARDAR E IMPRIMIR RESULTADOS
# ---------------------------------------------------------------------------
def guardar_csv(filas, ruta):
    """Guarda una lista de diccionarios como CSV (se abre con Excel)."""
    if not filas:
        return
    Path(ruta).parent.mkdir(parents=True, exist_ok=True)
    columnas = list(dict.fromkeys(col for fila in filas for col in fila))
    with open(ruta, "w", encoding="utf-8-sig", newline="") as f:
        escritor = csv.DictWriter(f, fieldnames=columnas)
        escritor.writeheader()
        escritor.writerows(filas)
    print(f"\nGuardado: {Path(ruta).relative_to(RAIZ)}")


def imprimir_tabla(filas, columnas):
    """Imprime una tabla sencilla en la terminal."""
    anchos = {c: max(len(c), *(len(_txt(f.get(c))) for f in filas)) for c in columnas}
    print("  ".join(c.ljust(anchos[c]) for c in columnas))
    print("  ".join("-" * anchos[c] for c in columnas))
    for f in filas:
        print("  ".join(_txt(f.get(c)).ljust(anchos[c]) for c in columnas))


def _txt(valor):
    if isinstance(valor, float):
        return f"{valor:.3f}"
    return "" if valor is None else str(valor)


def nombre_fichero(texto):
    """Convierte un nombre de modelo en algo válido para un fichero."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", texto)
