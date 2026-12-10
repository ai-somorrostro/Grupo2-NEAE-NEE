"""
05 · Embeddings de los chunks limpios con pplx-embed-context-v1-0.6b (Perplexity).

Entrada : data/clean/chunks_limpios.json        (salida del 04)
Salida  : data/vectors/chunks_vectores.jsonl    (1 línea = 1 chunk con sus metadatos + su vector)
          data/reports/embeddings_resumen.json  (modelo, nº de chunks, cuántos se recalcularon...)

Es un modelo "contextual": no codifica cada chunk por separado, sino varios chunks
seguidos del MISMO documento a la vez. Así el vector de un chunk corto también
"sabe" de qué documento viene. Por eso:
  - los chunks se agrupan por documento, en orden, en ventanas de hasta 6000 tokens
    (la misma regla que el benchmark, benchmark/comun.py · EmbeddingContextual);
  - si cambia un chunk, cambian los vectores de todo su documento, así que lo
    incremental va por documento: si un documento no ha cambiado (mismos chunks,
    mismos textos, mismo modelo) se reutilizan sus vectores.

Sin prefijos: el modelo no usa "title: ... | text: ..." ni prompt de consulta.
Las preguntas del usuario (parte del RAG) se codifican como un documento de un solo
chunk, igual que en el benchmark:  codificar_consulta(modelo, pregunta)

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

MODELO = "perplexity-ai/pplx-embed-context-v1-0.6b"
# Versión fija del repositorio: el modelo ejecuta código propio (trust_remote_code), así
# que se fija el commit revisado para que un cambio en Hugging Face no entre sin darnos cuenta.
REVISION = "b42df969d4d78d1840769e45c68c4e4ce763768b"
DIMENSIONES = 1024       # tamaño nativo del modelo
PLANTILLA = "{texto}"    # texto que se codifica; debe coincidir con plantilla_documento de benchmark/modelos.json
MAX_TOKENS_VENTANA = 6000  # los documentos largos se parten en ventanas de este tamaño (como el benchmark)
BATCH = 2                # ventanas por lote; si la GPU se queda sin memoria, bajarlo a 1
DECIMALES = 6            # redondeo de cada número del vector (el archivo pesa menos)

# Metadatos que viajan con el vector hasta Elasticsearch (sirven para filtrar y para citar la fuente)
METADATOS = ["chunk_id", "doc_id", "documento", "titulo_documento", "url", "origen",
             "tipo_necesidad", "nombre_necesidad", "subtipo", "tipo_documento", "organismo",
             "publico", "sensible", "secciones", "paginas", "texto", "texto_contexto", "n_tokens",
             "imagen", "grupo", "parte", "partes_total", "anterior", "siguiente"]


# ---------------------------------------------------------------- texto que se codifica
def texto_documento(chunk):
    """Texto de un chunk tal como se le pasa al modelo."""
    return PLANTILLA.format(texto=chunk["texto_contexto"],
                            titulo=(chunk.get("titulo_documento") or "none").strip())


def huella_documento(chunks_doc, modelo, dimensiones):
    """Hash de un documento entero: cambia si cambia cualquiera de sus chunks, su orden o el modelo."""
    partes = [f"{modelo}|{dimensiones}|{MAX_TOKENS_VENTANA}"]
    partes += [f"{c['chunk_id']}|{c.get('n_tokens')}|{texto_documento(c)}" for c in chunks_doc]
    return hashlib.sha256("\n".join(partes).encode("utf-8")).hexdigest()[:16]


def huella(huella_doc, chunk_id):
    """Huella de cada chunk (la usa el 06): cambia cuando cambia su documento."""
    return hashlib.sha256(f"{huella_doc}|{chunk_id}".encode("utf-8")).hexdigest()[:16]


def por_documento(chunks):
    """{doc_id: [chunks en orden]}. Se respeta el orden de chunks_limpios.json."""
    docs = {}
    for c in chunks:
        docs.setdefault(c["doc_id"], []).append(c)
    return docs


def ventanas_de(chunks_doc, max_tokens=MAX_TOKENS_VENTANA):
    """Parte los chunks de UN documento en ventanas de hasta max_tokens (n_tokens del 04)."""
    ventanas, tokens = [], 0
    for c in chunks_doc:
        n = int(c.get("n_tokens") or 200)
        if not ventanas or tokens + n > max_tokens:
            ventanas.append([])
            tokens = 0
        ventanas[-1].append(c)
        tokens += n
    return ventanas


# ---------------------------------------------------------------- modelo
def cargar_modelo(nombre=MODELO, dimensiones=DIMENSIONES):
    """Carga el modelo con transformers (trae su propio código: trust_remote_code).

    Precisión: bfloat16 en GPU, float32 en CPU (como en el benchmark).
    `dimensiones` se mantiene por compatibilidad con el 06; el modelo da siempre 1024.
    """
    import torch
    from transformers import AutoModel

    from transformers import AutoTokenizer

    dispositivo = "cuda" if torch.cuda.is_available() else "cpu"
    dtype = torch.bfloat16 if dispositivo == "cuda" else torch.float32
    print(f"Cargando {nombre} en {dispositivo} ({str(dtype).replace('torch.', '')})...")

    # El código del modelo carga su tokenizador con AutoTokenizer.from_pretrained(ruta) sin
    # trust_remote_code, y transformers pregunta "[y/N]" por la terminal: en Prefect se quedaría
    # esperando. Mientras se carga, se añade trust_remote_code=True (y la misma revisión).
    original = vars(AutoTokenizer)["from_pretrained"]

    def tokenizador_con_confianza(ruta, *args, **kwargs):
        kwargs.setdefault("trust_remote_code", True)
        kwargs.setdefault("revision", REVISION)
        return original.__func__(AutoTokenizer, ruta, *args, **kwargs)

    AutoTokenizer.from_pretrained = tokenizador_con_confianza
    try:
        modelo = AutoModel.from_pretrained(nombre, trust_remote_code=True, revision=REVISION,
                                           dtype=dtype)
    finally:
        AutoTokenizer.from_pretrained = original
    return modelo.to(dispositivo).eval()


def codificar(modelo, ventanas, batch=BATCH):
    """Lista de ventanas (cada una, lista de textos de un documento) -> lista de matrices."""
    import numpy as np
    salidas = modelo.encode(ventanas, batch_size=batch, normalize_embeddings=True,
                            show_progress_bar=True)
    return [np.asarray(s, dtype="float32") for s in salidas]


def codificar_consulta(modelo, pregunta):
    """Cómo debe codificar las preguntas el RAG (parte PIA): un documento de un solo chunk."""
    import numpy as np
    salida = modelo.encode([[pregunta]], normalize_embeddings=True)
    return np.asarray(salida[0], dtype="float32")[0].tolist()


# ---------------------------------------------------------------- comprobaciones
def comprobar_vector(v, dimensiones=DIMENSIONES):
    """Devuelve el problema del vector, o None si está bien."""
    if v is None:
        return "no tiene vector"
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
    docs = por_documento(chunks)
    print(f"{len(chunks)} chunks de {len(docs)} documentos en {ENTRADA.relative_to(RAIZ)}")

    filas = {}                                  # chunk_id -> fila
    docs_pendientes = []                        # documentos que hay que codificar
    for doc_id, chunks_doc in docs.items():
        h_doc = huella_documento(chunks_doc, nombre_modelo, dimensiones)
        reutilizable = all((anteriores.get(c["chunk_id"]) or {}).get("huella_documento") == h_doc
                           for c in chunks_doc)
        for c in chunks_doc:
            fila = {k: c.get(k) for k in METADATOS}
            fila.update(texto_embedding=texto_documento(c), huella_documento=h_doc,
                        huella=huella(h_doc, c["chunk_id"]), modelo=nombre_modelo,
                        dimensiones=dimensiones,
                        embedding=anteriores[c["chunk_id"]]["embedding"] if reutilizable else None)
            filas[c["chunk_id"]] = fila
        if not reutilizable:
            docs_pendientes.append(doc_id)

    a_calcular = sum(len(docs[d]) for d in docs_pendientes)
    print(f"  documentos reutilizados: {len(docs) - len(docs_pendientes)} · "
          f"a calcular: {len(docs_pendientes)} ({a_calcular} chunks)")

    ventanas = [v for d in docs_pendientes for v in ventanas_de(docs[d])]
    if ventanas:
        print(f"  {len(ventanas)} ventanas de hasta {MAX_TOKENS_VENTANA} tokens")
        modelo = modelo or cargar_modelo(nombre_modelo, dimensiones)
        matrices = codificar(modelo, [[filas[c["chunk_id"]]["texto_embedding"] for c in v]
                                      for v in ventanas], batch)
        for v, matriz in zip(ventanas, matrices):
            if len(matriz) != len(v):
                raise ValueError(f"la ventana de {v[0]['doc_id']} tiene {len(v)} chunks "
                                 f"pero el modelo devolvió {len(matriz)} vectores")
            for c, vec in zip(v, matriz):
                filas[c["chunk_id"]]["embedding"] = [round(float(x), DECIMALES) for x in vec]

    filas = [filas[c["chunk_id"]] for c in chunks]      # mismo orden que chunks_limpios.json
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
        "tipo": "contextual (chunks de un mismo documento codificados juntos)",
        "plantilla_documento": PLANTILLA, "max_tokens_ventana": MAX_TOKENS_VENTANA,
        "formato_consulta": "documento de un solo chunk, sin prefijo",
        "chunks": len(filas), "documentos": len(docs), "ventanas": len(ventanas),
        "documentos_calculados": len(docs_pendientes), "calculados": a_calcular,
        "reutilizados": len(filas) - a_calcular, "eliminados": eliminados,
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
    p = argparse.ArgumentParser(description="Embeddings de los chunks limpios con pplx-embed-context")
    p.add_argument("--todo", action="store_true", help="recalcula todos los vectores")
    p.add_argument("--batch", type=int, default=BATCH, help=f"ventanas por lote (por defecto {BATCH})")
    p.add_argument("--probar", metavar="PREGUNTA", help="búsqueda de prueba con los vectores guardados")
    p.add_argument("-k", type=int, default=5, help="resultados de --probar")
    a = p.parse_args()
    if a.probar:
        probar(a.probar, a.k)
    else:
        generar(todo=a.todo, batch=a.batch) 