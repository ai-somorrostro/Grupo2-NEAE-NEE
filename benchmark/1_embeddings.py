"""
1_embeddings.py · ¿Qué modelo de embeddings encuentra mejor los chunks correctos?
=================================================================================

Qué hace, paso a paso:
  1. Lee los chunks limpios y las preguntas de examen (cada pregunta dice qué
     chunks la responden).
  2. Para cada modelo de modelos.json:
       a) convierte todos los chunks en vectores ("indexar"),
       b) convierte cada pregunta en vector y busca los 10 chunks más parecidos,
       c) mira si los chunks correctos están entre esos 10 y en qué posición.
  3. Añade una línea "bm25 (palabras clave)": un buscador sin IA que solo cuenta
     palabras repetidas. Si un modelo no le gana, no merece la pena.
  4. Guarda la tabla en resultados/1_embeddings.csv y los chunks encontrados
     en resultados/1_embeddings_detalle.json.

Cómo leer la tabla:
  recall@10  parte de los chunks correctos que salen entre los 10 primeros
  mrr@10     lo arriba que sale el primer chunk correcto (1 = el primero)
  ndcg@10    nota global del orden (1 = perfecto)          <- la principal
  doc@10     % de preguntas en las que sale algún trozo del documento correcto
  ic95       margen de la nota principal: si se solapa con el de otro modelo,
             la diferencia puede ser casualidad (hay pocas preguntas)
  ms_consulta  milisegundos por pregunta    vram_gb  memoria de GPU

Uso (desde la raíz del repo, en el servidor con GPU):
  python benchmark/1_embeddings.py                 # preguntas de examen
  python benchmark/1_embeddings.py --uso todas     # todas las preguntas
  python benchmark/1_embeddings.py --solo bge-m3   # un modelo concreto
"""
import argparse
import time

import comun

K = 10  # cuántos chunks miramos por pregunta


def evaluar_bm25(chunks, preguntas, doc_de_chunk):
    """Buscador por palabras clave (sin IA), como punto de comparación."""
    from rank_bm25 import BM25Okapi

    palabras = lambda t: comun.normalizar(t).split()
    bm25 = BM25Okapi([palabras(c["texto_contexto"]) for c in chunks])
    filas, detalle = [], {}
    for p in preguntas:
        puntuaciones = bm25.get_scores(palabras(p["consulta"]))
        mejores = puntuaciones.argsort()[::-1][:K]
        encontrados = [chunks[i]["chunk_id"] for i in mejores]
        detalle[p["id"]] = encontrados
        filas.append(comun.metricas_pregunta(encontrados, p, doc_de_chunk, K))
    return filas, detalle


def evaluar_modelo(cfg, chunks, preguntas, doc_de_chunk):
    """Indexa los chunks con un modelo y responde todas las preguntas."""
    comun.liberar_gpu()
    modelo = comun.cargar_embedding(cfg)
    vectores, seg_indexar = comun.vectores_documentos(modelo, cfg, chunks)

    # Una pregunta de calentamiento que no se cronometra (la primera siempre es lenta)
    comun.buscar(modelo, cfg, "pregunta de prueba", vectores, chunks, K)

    filas, detalle, tiempos = [], {}, []
    for p in preguntas:
        inicio = time.perf_counter()
        encontrados, _ = comun.buscar(modelo, cfg, p["consulta"], vectores, chunks, K)
        tiempos.append((time.perf_counter() - inicio) * 1000)
        detalle[p["id"]] = encontrados
        filas.append(comun.metricas_pregunta(encontrados, p, doc_de_chunk, K))

    extra = {
        "ms_consulta": round(sorted(tiempos)[len(tiempos) // 2], 1),   # mediana
        "indexar_s": round(seg_indexar, 1),
        "vram_gb": comun.vram_pico_gb(),
    }
    del modelo
    comun.liberar_gpu()
    return filas, detalle, extra


def resumir(nombre, filas, extra=None):
    """Hace la media de cada métrica sobre todas las preguntas."""
    resumen = {"modelo": nombre, "preguntas": len(filas)}
    for metrica in filas[0]:
        resumen[metrica] = round(comun.media(f[metrica] for f in filas), 3)
    bajo, alto = comun.intervalo_95([f[f"ndcg@{K}"] for f in filas])
    resumen["ic95_ndcg"] = f"{bajo:.2f}-{alto:.2f}"
    resumen.update(extra or {})
    return resumen


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("--uso", default="examen", choices=["examen", "ajuste", "todas"])
    parser.add_argument("--solo", nargs="*", help="nombres de modelos a probar (por defecto, todos los activos)")
    args = parser.parse_args()

    chunks = comun.cargar_chunks()
    doc_de_chunk = {c["chunk_id"]: c["doc_id"] for c in chunks}
    preguntas = comun.cargar_preguntas(args.uso)
    modelos = comun.cargar_modelos("embeddings")
    if args.solo:
        modelos = [m for m in modelos if m["nombre"] in args.solo]
    print(f"{len(chunks)} chunks · {len(preguntas)} preguntas ({args.uso}) · {len(modelos)} modelos")

    resumenes, detalles = [], {}

    filas, detalles["bm25"] = evaluar_bm25(chunks, preguntas, doc_de_chunk)
    resumenes.append(resumir("bm25 (palabras clave)", filas))

    for cfg in modelos:
        try:
            filas, detalles[cfg["nombre"]], extra = evaluar_modelo(cfg, chunks, preguntas, doc_de_chunk)
            resumenes.append(resumir(cfg["nombre"], filas, extra))
        except Exception as error:  # un modelo que falla no para el resto
            print(f"  ERROR con {cfg['nombre']}: {error}")
            resumenes.append({"modelo": cfg["nombre"], "error": str(error)[:200]})
            comun.liberar_gpu()

    resumenes.sort(key=lambda r: r.get(f"ndcg@{K}", -1), reverse=True)
    print()
    comun.imprimir_tabla(resumenes, ["modelo", f"ndcg@{K}", "ic95_ndcg", f"recall@{K}",
                                     f"mrr@{K}", f"doc@{K}", "ms_consulta", "vram_gb"])
    comun.guardar_csv(resumenes, comun.DIR_RESULTADOS / "1_embeddings.csv")
    comun.guardar_json(detalles, comun.DIR_RESULTADOS / "1_embeddings_detalle.json")


if __name__ == "__main__":
    main()
