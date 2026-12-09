"""
marcar_relevantes.py · Marca TODOS los chunks que responden a cada pregunta
===========================================================================

Problema: cada pregunta se escribió mirando 1-3 chunks, pero en el corpus
puede haber más chunks que también la responden. Si no se marcan, un modelo
que encuentra uno de esos chunks "no marcados" sale penalizado sin motivo.

Qué hace (la técnica se llama "pooling", es la que usan los concursos TREC):
  1. Para cada pregunta junta los 20 primeros chunks de 4 buscadores distintos
     (bm25 + 3 embeddings). Así ningún modelo sale favorecido: se mira todo lo
     que encuentra cualquiera de ellos.
  2. Añade los chunks ya marcados y sus vecinos (anterior y siguiente).
  3. Un LLM juez lee la pregunta y los chunks (de 8 en 8) y dice cuáles la
     responden, total o parcialmente.
  4. chunks_relevantes = los que ya había + los que dice el juez.
     Se guarda en "juez" lo que añadió, para poder revisarlo a mano.

Se puede cortar y volver a lanzar: salta las preguntas que ya tienen "juez".

Uso (en el servidor, desde la raíz del repo):
  python benchmark/marcar_relevantes.py
  python benchmark/marcar_relevantes.py --juez gemma4:31b
  python benchmark/marcar_relevantes.py --rehacer      # vuelve a juzgar todas
"""
import argparse

import comun

BUSCADORES = ["embeddinggemma-2", "pplx-context-0.6b", "harrier-0.6b"]   # + bm25
POR_BUSCADOR = 20
CHUNKS_POR_LLAMADA = 8
JUEZ = "hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:UD-Q4_K_XL"   # rápido (MoE) y no es familia de los embeddings

PROMPT = """Eres un experto en atención a la diversidad (NEAE/NEE) en centros educativos.
Te doy una PREGUNTA de un docente o de una familia y varios FRAGMENTOS de documentos.

Para cada fragmento decide si contiene información que RESPONDE a la pregunta,
aunque sea solo en parte. Un fragmento que solo habla del mismo tema, pero no
responde a lo que se pregunta, NO cuenta. Un índice, una bibliografía o una lista
de teléfonos NO cuentan salvo que la pregunta pida justo eso.

PREGUNTA: {pregunta}

{fragmentos}

Responde SOLO con un JSON: {{"responden": [números de los fragmentos que responden]}}
Si ninguno responde: {{"responden": []}}"""


def candidatos_por_pregunta(chunks, preguntas, modelos_cfg):
    """Pooling: los 20 primeros de cada buscador para cada pregunta."""
    from rank_bm25 import BM25Okapi

    pool = {p["id"]: set() for p in preguntas}

    palabras = lambda t: comun.normalizar(t).split()
    bm25 = BM25Okapi([palabras(c["texto_contexto"]) for c in chunks])
    for p in preguntas:
        mejores = bm25.get_scores(palabras(p["consulta"])).argsort()[::-1][:POR_BUSCADOR]
        pool[p["id"]].update(chunks[i]["chunk_id"] for i in mejores)

    for nombre in BUSCADORES:
        cfg = modelos_cfg[nombre]
        comun.liberar_gpu()
        modelo = comun.cargar_embedding(cfg)
        vectores, _ = comun.vectores_documentos(modelo, cfg, chunks)
        for p in preguntas:
            ids, _ = comun.buscar(modelo, cfg, p["consulta"], vectores, chunks, POR_BUSCADOR)
            pool[p["id"]].update(ids)
        del modelo
    comun.liberar_gpu()
    return pool


def juzgar(juez, pregunta, ids, por_id):
    """Devuelve los chunk_id que, según el juez, responden a la pregunta."""
    elegidos = []
    for inicio in range(0, len(ids), CHUNKS_POR_LLAMADA):
        tanda = ids[inicio:inicio + CHUNKS_POR_LLAMADA]
        fragmentos = "\n\n".join(
            f"[{n}] (documento: {por_id[cid]['titulo_documento']})\n{por_id[cid]['texto_contexto'][:1500]}"
            for n, cid in enumerate(tanda, 1)
        )
        respuesta = comun.llamar_ollama(juez, PROMPT.format(pregunta=pregunta, fragmentos=fragmentos),
                                        max_tokens=200)
        try:
            datos = comun.leer_json_de_respuesta(respuesta)
        except (AttributeError, ValueError):                   # no devolvió un JSON válido
            print(f"    respuesta no válida, se ignora esta tanda: {respuesta[:80]!r}")
            datos = {}
        for n in datos.get("responden", []):
            if isinstance(n, int) and 1 <= n <= len(tanda):
                elegidos.append(tanda[n - 1])
    return elegidos


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--juez", default=JUEZ)
    parser.add_argument("--rehacer", action="store_true")
    args = parser.parse_args()

    ruta = comun.DIR_DATOS / "preguntas_recuperacion.json"
    datos = comun.leer_json(ruta)
    chunks = comun.cargar_chunks()
    por_id = {c["chunk_id"]: c for c in chunks}
    modelos_cfg = {m["nombre"]: m for m in comun.leer_json(comun.RUTA_MODELOS)["embeddings"]}

    pendientes = [p for p in datos["preguntas"] if args.rehacer or "juez" not in p]
    print(f"{len(pendientes)} preguntas por marcar")
    if not pendientes:
        return

    pool = candidatos_por_pregunta(chunks, pendientes, modelos_cfg)

    comun.calentar_ollama(args.juez)
    for n, p in enumerate(pendientes, 1):
        candidatos = set(pool[p["id"]]) | set(p["chunks_relevantes"])
        for cid in p["chunks_relevantes"]:                     # vecinos de los ya marcados
            for vecino in (por_id[cid].get("anterior"), por_id[cid].get("siguiente")):
                if vecino in por_id:
                    candidatos.add(vecino)
        candidatos = sorted(candidatos)

        elegidos = juzgar(args.juez, p["consulta"], candidatos, por_id)
        antes = list(p.get("chunks_marcados_a_mano", p["chunks_relevantes"]))
        p["chunks_marcados_a_mano"] = antes
        p["chunks_relevantes"] = sorted(set(antes) | set(elegidos))
        p["docs_relevantes"] = sorted({por_id[c]["doc_id"] for c in p["chunks_relevantes"]})
        p["juez"] = {
            "modelo": args.juez,
            "candidatos_mirados": len(candidatos),
            "anadidos": sorted(set(elegidos) - set(antes)),
            "a_mano_que_el_juez_no_marco": sorted(set(antes) - set(elegidos)),
        }
        print(f"[{n}/{len(pendientes)}] {p['id']}: {len(candidatos)} mirados, "
              f"{len(antes)} a mano -> {len(p['chunks_relevantes'])} relevantes")
        comun.guardar_json(datos, ruta)                        # se guarda cada vez: se puede cortar

    comun.descargar_ollama(args.juez)


if __name__ == "__main__":
    main()
