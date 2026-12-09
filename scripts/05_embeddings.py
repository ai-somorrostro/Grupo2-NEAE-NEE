"""
05 · Embeddings de los chunks limpios con EmbeddingGemma 2.

Entrada : data/clean/chunks_limpios.json        (salida del 04)
Salida  : data/vectors/chunks_vectores.jsonl    (1 línea = 1 chunk con sus metadatos + su vector)
          data/reports/embeddings_resumen.json  (modelo, nº de chunks, cuántos se recalcularon...)

Cómo se codifica cada chunk (formato de documento de EmbeddingGemma):
    "title: {titulo_documento} | text: {texto_contexto}"
Las preguntas del usuario (parte del RAG) se codifican con otro formato, el de consulta:
    model.encode(pregunta, prompt_name="SearchQuery")
Si una parte usa un formato y la otra otro, la búsqueda funciona peor: hay que respetar los dos.

Es incremental: si un chunk no ha cambiado (mismo texto, mismo título, mismo modelo y mismas
dimensiones) se reutiliza su vector anterior y no se vuelve a calcular.

Uso:
    python scripts/05_embeddings.py                 # incremental
    python scripts/05_embeddings.py --todo          # recalcula todos los vectores
    python scripts/05_embeddings.py --probar "¿qué adaptaciones hay para un alumno con TDAH?"
"""
import argparse
import hashlib
import json
import math
import time
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
ENTRADA = RAIZ / "data" / "clean" / "chunks_limpios.json"
SALIDA = RAIZ / "data" / "vectors" / "chunks_vectores.jsonl"
RESUMEN = RAIZ / "data" / "reports" / "embeddings_resumen.json"

MODELO = "google/embeddinggemma-2"
DIMENSIONES = 768        # EmbeddingGemma permite recortar a 512/256/128 (MRL); 768 = calidad máxima
BATCH = 16               # chunks por lote; si la GPU se queda sin memoria, bajarlo
DECIMALES = 6            # redondeo de cada número del vector (el archivo pesa menos)

# Metadatos que viajan con el vector hasta Elasticsearch (sirven para filtrar y para citar la fuente)
METADATOS = ["chunk_id", "doc_id", "documento", "titulo_documento", "url", "origen",
             "tipo_necesidad", "nombre_necesidad", "subtipo", "tipo_documento", "organismo",
             "publico", "sensible", "secciones", "paginas", "texto", "texto_contexto", "n_tokens",
             "imagen", "grupo", "parte", "partes_total", "anterior", "siguiente"]


# ---------------------------------------------------------------- texto que se codifica
def texto_documento(chunk):
    """Formato de documento de EmbeddingGemma. Sin título se pone 'none' (lo que usa el modelo)."""
    titulo = (chunk.get("titulo_documento") or "").strip() or "none"
    return f"title: {titulo} | text: {chunk['texto_contexto']}"


def huella(texto, modelo, dimensiones):
    """Hash que cambia si cambia el texto codificado, el modelo o las dimensiones."""
    return hashlib.sha256(f"{modelo}|{dimensiones}|{texto}".encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------- modelo
def cargar_modelo(nombre=MODELO, dimensiones=DIMENSIONES):
    """Carga EmbeddingGemma 2 con sentence-transformers.

    Precisión: bfloat16 si la GPU lo admite, si no float32.
    NUNCA float16: con EmbeddingGemma da vectores con NaN.
    """
    import torch
    from sentence_transformers import SentenceTransformer

    if torch.cuda.is_available():
        dispositivo = "cuda"
        dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float32
    else:
        dispositivo, dtype = "cpu", torch.float32
    print(f"Cargando {nombre} en {dispositivo} ({str(dtype).replace('torch.', '')})...")
    modelo = SentenceTransformer(nombre, device=dispositivo,
                                 truncate_dim=dimensiones,
                                 model_kwargs={"torch_dtype": dtype})
    return modelo


def codificar(modelo, textos, batch=BATCH):
    """Textos de documento -> lista de vectores normalizados (longitud 1, para similitud coseno)."""
    vectores = modelo.encode(textos, batch_size=batch, normalize_embeddings=True,
                             convert_to_numpy=True, show_progress_bar=True)
    return [v.astype("float32").tolist() for v in vectores]


def codificar_consulta(modelo, pregunta):
    """Cómo debe codificar las preguntas el RAG (parte PIA): con el prompt de consulta."""
    v = modelo.encode(pregunta, prompt_name="SearchQuery", normalize_embeddings=True,
                      convert_to_numpy=True)
    return v.astype("float32").tolist()


# ---------------------------------------------------------------- comprobaciones
def comprobar_vector(v, dimensiones=DIMENSIONES):
    """Devuelve el problema del vector, o None si está bien."""
    if len(v) != dimensiones:
        return f"tiene {len(v)} dimensiones en vez de {dimensiones}"
    if any(math.isnan(x) or math.isinf(x) for x in v):
        return "tiene NaN o infinito"
    norma = math.sqrt(sum(x * x for x in v))
    if abs(norma - 1) > 1e-2:
        return f"no está normalizado (norma {norma:.3f})"
    return None


# ---------------------------------------------------------------- lectura / escritura
def cargar_chunks(ruta=None):
    with open(ruta or ENTRADA, encoding="utf-8") as f:
        return json.load(f)


def cargar_anteriores(ruta=None):
    """Vectores de la ejecución anterior, por chunk_id (para no recalcular lo que no cambió)."""
    ruta = ruta or SALIDA
    if not ruta.exists():
        return {}
    anteriores = {}
    with open(ruta, encoding="utf-8") as f:
        for linea in f:
            if linea.strip():
                fila = json.loads(linea)
                anteriores[fila["chunk_id"]] = fila
    return anteriores


def guardar(filas, ruta=None):
    """Escribe a un temporal y lo renombra: si el script falla a mitad, no deja el archivo roto."""
    ruta = ruta or SALIDA
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_suffix(".tmp")
    with open(temporal, "w", encoding="utf-8") as f:
        for fila in filas:
            f.write(json.dumps(fila, ensure_ascii=False) + "\n")
    temporal.replace(ruta)


# ---------------------------------------------------------------- proceso
def generar(todo=False, modelo=None, nombre_modelo=MODELO, dimensiones=DIMENSIONES, batch=BATCH):
    inicio = time.time()
    chunks = cargar_chunks()
    anteriores = {} if todo else cargar_anteriores()
    print(f"{len(chunks)} chunks en {ENTRADA.relative_to(RAIZ)}")

    filas, pendientes = [], []                 # pendientes = posiciones de filas sin vector
    for chunk in chunks:
        texto = texto_documento(chunk)
        h = huella(texto, nombre_modelo, dimensiones)
        fila = {k: chunk.get(k) for k in METADATOS}
        fila.update(texto_embedding=texto, huella=h, modelo=nombre_modelo, dimensiones=dimensiones)
        previo = anteriores.get(chunk["chunk_id"])
        if previo and previo.get("huella") == h:
            fila["embedding"] = previo["embedding"]
        else:
            fila["embedding"] = None
            pendientes.append(len(filas))
        filas.append(fila)

    reutilizados = len(filas) - len(pendientes)
    print(f"  reutilizados: {reutilizados} · a calcular: {len(pendientes)}")

    if pendientes:
        modelo = modelo or cargar_modelo(nombre_modelo, dimensiones)
        vectores = codificar(modelo, [filas[i]["texto_embedding"] for i in pendientes], batch)
        for i, v in zip(pendientes, vectores):
            filas[i]["embedding"] = [round(x, DECIMALES) for x in v]

    problemas = [(f["chunk_id"], p) for f in filas
                 if (p := comprobar_vector(f["embedding"], dimensiones))]
    if problemas:
        for cid, p in problemas[:10]:
            print(f"  ✗ {cid}: {p}")
        raise ValueError(f"{len(problemas)} vectores incorrectos: no se guarda nada")

    eliminados = len(set(anteriores) - {f["chunk_id"] for f in filas})
    guardar(filas)
    resumen = {
        "fecha": datetime.now().astimezone().isoformat(timespec="seconds"),
        "modelo": nombre_modelo, "dimensiones": dimensiones,
        "formato_documento": "title: {titulo_documento} | text: {texto_contexto}",
        "formato_consulta": "prompt_name='SearchQuery'",
        "chunks": len(filas), "documentos": len({f["doc_id"] for f in filas}),
        "calculados": len(pendientes), "reutilizados": reutilizados, "eliminados": eliminados,
        "segundos": round(time.time() - inicio, 1),
    }
    RESUMEN.parent.mkdir(parents=True, exist_ok=True)
    RESUMEN.write_text(json.dumps(resumen, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"✓ {len(filas)} vectores de {dimensiones} dimensiones en {SALIDA.relative_to(RAIZ)} "
          f"({resumen['segundos']} s)")
    return resumen


def probar(pregunta, k=5):
    """Búsqueda de prueba sin Elasticsearch: la pregunta contra todos los vectores guardados."""
    import numpy as np
    filas = list(cargar_anteriores().values())
    if not filas:
        raise SystemExit("No hay vectores: ejecuta primero el script sin --probar")
    modelo = cargar_modelo(filas[0]["modelo"], filas[0]["dimensiones"])
    q = np.array(codificar_consulta(modelo, pregunta))
    matriz = np.array([f["embedding"] for f in filas])
    similitudes = matriz @ q                   # vectores normalizados: producto = coseno
    print(f"\nPregunta: {pregunta}\n")
    for i in np.argsort(-similitudes)[:k]:
        f = filas[i]
        print(f"{similitudes[i]:.3f}  {f['chunk_id']}  [{f['tipo_necesidad']}]  {f['titulo_documento']}")
        print(f"       {f['secciones'] or '-'}")
        print(f"       {f['texto'][:160].replace(chr(10), ' ')}...\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Embeddings de los chunks limpios con EmbeddingGemma 2")
    p.add_argument("--todo", action="store_true", help="recalcula todos los vectores")
    p.add_argument("--batch", type=int, default=BATCH, help=f"chunks por lote (por defecto {BATCH})")
    p.add_argument("--probar", metavar="PREGUNTA", help="búsqueda de prueba con los vectores guardados")
    p.add_argument("-k", type=int, default=5, help="resultados de --probar")
    a = p.parse_args()
    if a.probar:
        probar(a.probar, a.k)
    else:
        generar(todo=a.todo, batch=a.batch)