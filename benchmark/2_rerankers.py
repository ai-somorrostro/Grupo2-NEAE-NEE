"""
2_rerankers.py · ¿Reordenar con un reranker mejora la búsqueda? ¿Sabe cuándo NO hay respuesta?
==============================================================================================

Un reranker es un segundo modelo, más lento pero más fino, que lee la pregunta
y cada chunk JUNTOS y les pone una nota de 0 a 1. Se usa así:
    embedding -> 20 candidatos -> reranker los reordena -> nos quedamos con los 5 mejores

Qué hace este script:
  1. Con el embedding base (el ganador de 1_embeddings.py) busca 20 candidatos
     para cada pregunta. Son los MISMOS candidatos para todos los rerankers,
     así la comparación es justa.
  2. Cada reranker reordena esos 20 y miramos los 5 primeros (lo que leerá el LLM).
  3. Abstención: con las preguntas SIN respuesta (datos/preguntas_abstencion.json)
     miramos la nota más alta que da el reranker. Si es buen reranker, las
     preguntas sin respuesta deben sacar notas bajas y las demás, altas.
     - auc_abstencion: 1 = separa perfecto; 0,5 = no sabe distinguir.
     - umbral: nota mínima para responder. Se elige con las preguntas de AJUSTE
       y se comprueba con las de EXAMEN (así no hacemos trampa).
     - aciertos_abstencion: % de preguntas de examen (con y sin respuesta) en las
       que el umbral acierta si hay que responder o decir "no lo sé".
  4. La línea "sin reranker" es el embedding solo: si un reranker no la mejora,
     no compensa (es más lento).

Uso (en el servidor con GPU):
  python benchmark/2_rerankers.py
  python benchmark/2_rerankers.py --embedding bge-m3
"""
import argparse
import time

import comun

CANDIDATOS = 20   # cuántos chunks trae el embedding
K = 5             # cuántos pasan al LLM


# ---------------------------------------------------------------------------
# Pasos del benchmark
# ---------------------------------------------------------------------------
def buscar_candidatos(nombre_embedding, chunks, consultas):
    """Busca los 20 candidatos de cada pregunta con el embedding base (una sola vez)."""
    cfg = next(m for m in comun.leer_json(comun.RUTA_MODELOS)["embeddings"]
               if m["nombre"] == nombre_embedding)
    modelo = comun.cargar_embedding(cfg)
    vectores, _ = comun.vectores_documentos(modelo, cfg, chunks)
    candidatos = {}
    for id_pregunta, consulta in consultas.items():
        ids, notas = comun.buscar(modelo, cfg, consulta, vectores, chunks, CANDIDATOS)
        candidatos[id_pregunta] = list(zip(ids, notas))
    del modelo
    comun.liberar_gpu()
    return candidatos


def mejor_umbral(notas_si, notas_no):
    """
    Busca la nota de corte que mejor separa "con respuesta" de "sin respuesta"
    (la que acierta más, dando el mismo peso a los dos grupos).
    """
    mejor, mejor_acierto = 0.0, -1.0
    for umbral in sorted(set(notas_si + notas_no)):
        acierto = (comun.media(n >= umbral for n in notas_si) +
                   comun.media(n < umbral for n in notas_no)) / 2
        if acierto > mejor_acierto:
            mejor, mejor_acierto = umbral, acierto
    return mejor


def evaluar(nombre, puntuar, candidatos, consultas, textos, preguntas, abstencion, doc_de_chunk):
    """
    Reordena los candidatos con `puntuar` y calcula todas las métricas.
    `puntuar` es None para la línea "sin reranker" (se usa la nota del embedding).
    """
    orden, nota_maxima, tiempos = {}, {}, []
    for id_pregunta, lista in candidatos.items():
        ids = [cid for cid, _ in lista]
        if puntuar is None:
            notas = [nota for _, nota in lista]
        else:
            inicio = time.perf_counter()
            notas = puntuar(consultas[id_pregunta], [textos[cid] for cid in ids])
            tiempos.append((time.perf_counter() - inicio) * 1000)
        pares = sorted(zip(ids, notas), key=lambda x: x[1], reverse=True)
        orden[id_pregunta] = [cid for cid, _ in pares]
        nota_maxima[id_pregunta] = pares[0][1]

    examen = [p for p in preguntas if p["uso"] == "examen"]
    filas = [comun.metricas_pregunta(orden[p["id"]], p, doc_de_chunk, K) for p in examen]
    resumen = {"reranker": nombre}
    for metrica in filas[0]:
        resumen[metrica] = round(comun.media(f[metrica] for f in filas), 3)

    # --- Abstención: umbral con preguntas de ajuste, nota con las de examen
    abs_ajuste, abs_examen = abstencion[0::2], abstencion[1::2]   # mitad y mitad
    si = lambda grupo: [nota_maxima[p["id"]] for p in grupo]
    umbral = mejor_umbral(si([p for p in preguntas if p["uso"] == "ajuste"]), si(abs_ajuste))
    resumen["auc_abstencion"] = round(comun.auc(si(examen), si(abs_examen)), 3)
    resumen["umbral"] = round(umbral, 3)
    resumen["aciertos_abstencion"] = round(
        (comun.media(n >= umbral for n in si(examen)) + comun.media(n < umbral for n in si(abs_examen))) / 2, 3)
    resumen["ms_pregunta"] = round(sorted(tiempos)[len(tiempos) // 2], 1) if tiempos else 0
    resumen["vram_gb"] = comun.vram_pico_gb() if puntuar else None
    return resumen


def main():
    config = comun.leer_json(comun.RUTA_MODELOS)
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("--embedding", default=config["busqueda_para_respuestas"]["embedding"],
                        help="embedding que trae los candidatos (el ganador de 1_embeddings.py)")
    args = parser.parse_args()

    chunks = comun.cargar_chunks()
    doc_de_chunk = {c["chunk_id"]: c["doc_id"] for c in chunks}
    textos = {c["chunk_id"]: c["texto_contexto"] for c in chunks}
    preguntas = comun.cargar_preguntas("todas")
    abstencion = comun.cargar_preguntas_abstencion()
    consultas = {p["id"]: p["consulta"] for p in preguntas + abstencion}
    print(f"{len(preguntas)} preguntas con respuesta · {len(abstencion)} sin respuesta · "
          f"candidatos de {args.embedding}")

    candidatos = buscar_candidatos(args.embedding, chunks, consultas)
    resultados = [evaluar("sin reranker", None, candidatos, consultas, textos, preguntas, abstencion, doc_de_chunk)]

    for cfg in comun.cargar_modelos("rerankers"):
        comun.liberar_gpu()
        try:
            reranker = comun.cargar_reranker(cfg)
            reranker.puntuar("calentamiento", ["texto de prueba"])   # la primera llamada no cuenta
            resultados.append(evaluar(cfg["nombre"], reranker.puntuar, candidatos, consultas, textos,
                                      preguntas, abstencion, doc_de_chunk))
            del reranker
        except Exception as error:
            print(f"  ERROR con {cfg['nombre']}: {error}")
            resultados.append({"reranker": cfg["nombre"], "error": str(error)[:200]})
        comun.liberar_gpu()

    resultados.sort(key=lambda r: r.get(f"ndcg@{K}", -1), reverse=True)
    print(f"\nCandidatos: {args.embedding} (top {CANDIDATOS}) · métricas sobre los {K} primeros")
    comun.imprimir_tabla(resultados, ["reranker", f"ndcg@{K}", f"recall@{K}", f"mrr@{K}", f"doc@{K}",
                                      "auc_abstencion", "umbral", "aciertos_abstencion",
                                      "ms_pregunta", "vram_gb"])
    comun.guardar_csv(resultados, comun.DIR_RESULTADOS / "2_rerankers.csv")


if __name__ == "__main__":
    main()
