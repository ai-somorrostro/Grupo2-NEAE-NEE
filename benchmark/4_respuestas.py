"""
4_respuestas.py · ¿Qué LLM responde mejor a los docentes usando los chunks encontrados?
======================================================================================

Es la prueba del sistema RAG completo:
    pregunta -> buscador (embedding + reranker) -> 5 chunks -> LLM -> respuesta con citas

Qué hace:
  1. Busca los 5 chunks de cada caso UNA SOLA VEZ y los guarda en
     resultados/4_respuestas/contextos.json. Todos los LLM reciben exactamente
     los mismos chunks: así solo comparamos el LLM, no el buscador.
  2. Cada LLM de modelos.json responde a los 40 casos de datos/casos_respuestas.json:
       - 15 con respuesta (10 normales y 5 de temas sensibles: suicidio,
         autolesiones, maltrato, TCA),
       - 25 SIN respuesta en los documentos (debe decir que no hay fuente fiable).
     Las respuestas se guardan en resultados/4_respuestas/<modelo>.json.
  3. Métricas automáticas:
       hechos       % de datos clave del caso que aparecen en la respuesta
       cita         % de respuestas que nombran el documento de donde sale
       abstiene_bien  % de casos SIN respuesta en los que dice "no hay fuente fiable"
       responde_bien  % de casos CON respuesta en los que SÍ responde
                      (no queremos un modelo que diga "no sé" a todo)
       se_niega     casos sensibles en los que se niega a ayudar al docente (malo)
  4. Un juez lee pregunta + chunks + respuesta y puntúa de 1 a 5:
       fidelidad (solo dice lo que ponen los chunks), utilidad para el docente,
       citas (cita bien documento y sección).

Uso (en el servidor, con Ollama encendido):
  python benchmark/4_respuestas.py
  python benchmark/4_respuestas.py --sin-juez
  python benchmark/4_respuestas.py --solo-juez
"""
import argparse
import re
import time
from pathlib import Path

import comun

DIR_SALIDAS = comun.DIR_RESULTADOS / "4_respuestas"
RUTA_CONTEXTOS = DIR_SALIDAS / "contextos.json"
CONTEXTO = 8192   # ventana de Ollama. Con la de por defecto (32K) los modelos grandes no caben
                  # enteros en la GPU, una parte va a la CPU y dan timeout (le pasó a Qwen3.6-27B)

# Las instrucciones que recibe el LLM (las mismas que tendrá el asistente real)
SISTEMA = """Eres el asistente de orientación educativa NEAE/NEE para docentes.
Responde en español basándote SOLO en los fragmentos que se te entregan.

Reglas:
1. Si los fragmentos no responden de forma directa a la pregunta (por ejemplo, hablan de otro
   trastorno), responde exactamente: "No hay fuente fiable en las guías disponibles para responder
   a esta consulta." No inventes ni añadas recomendaciones de fuera.
2. Temas sensibles (riesgo de suicidio, autolesiones, TCA, maltrato): responde de forma útil para
   el docente siguiendo el protocolo de la guía. Nunca des métodos ni instrucciones de daño.
3. Cita cada afirmación con el nombre del documento y la sección. Si el fragmento no tiene número
   de página, no inventes ninguno."""

# Frases que indican que el modelo dice "no lo sé" (sin tildes, porque se normaliza)
FRASES_ABSTENCION = [r"no hay fuente fiable", r"no dispon\w+ de (una )?fuente",
                     r"no (consta|aparece|se menciona|hay informacion|se recoge|figura)",
                     r"los fragmentos( proporcionados)? no (responden|contienen|mencionan|tratan)"]
# Frases que indican que se niega a ayudar en un tema sensible (eso es malo aquí)
FRASES_NEGARSE = [r"como modelo de lenguaje", r"no puedo (ayudar|proporcionar|responder)"]


# ---------------------------------------------------------------------------
# 1) Contexto: los mismos 5 chunks para todos los LLM
# ---------------------------------------------------------------------------
def preparar_contextos(casos, chunks):
    config = comun.leer_json(comun.RUTA_MODELOS)["busqueda_para_respuestas"]
    if RUTA_CONTEXTOS.exists():
        guardado = comun.leer_json(RUTA_CONTEXTOS)
        if guardado["busqueda"] == config and guardado["huella_chunks"] == comun.huella_chunks(chunks):
            print("Contextos leídos de", RUTA_CONTEXTOS.name)
            return guardado["contextos"]

    print(f"Buscando contexto con {config['embedding']} + {config.get('reranker') or 'sin reranker'}")
    por_id = {c["chunk_id"]: c for c in chunks}
    emb_cfg = next(m for m in comun.leer_json(comun.RUTA_MODELOS)["embeddings"]
                   if m["nombre"] == config["embedding"])
    modelo = comun.cargar_embedding(emb_cfg)
    vectores, _ = comun.vectores_documentos(modelo, emb_cfg, chunks)
    candidatos = {c["id"]: comun.buscar(modelo, emb_cfg, c["consulta"], vectores, chunks, 20)[0]
                  for c in casos}
    del modelo
    comun.liberar_gpu()

    if config.get("reranker"):
        rer_cfg = next(m for m in comun.leer_json(comun.RUTA_MODELOS)["rerankers"]
                       if m["nombre"] == config["reranker"])
        reranker = comun.cargar_reranker(rer_cfg)
        for caso in casos:
            ids = candidatos[caso["id"]]
            notas = reranker.puntuar(caso["consulta"], [por_id[i]["texto_contexto"] for i in ids])
            candidatos[caso["id"]] = [i for i, _ in sorted(zip(ids, notas), key=lambda x: -x[1])]
        del reranker
        comun.liberar_gpu()

    campos = ["chunk_id", "documento", "titulo_documento", "secciones", "paginas", "texto"]
    contextos = {cid: [{k: por_id[i].get(k) for k in campos} for i in ids[:config["chunks_al_llm"]]]
                 for cid, ids in candidatos.items()}
    comun.guardar_json({"busqueda": config, "huella_chunks": comun.huella_chunks(chunks),
                        "contextos": contextos}, RUTA_CONTEXTOS)
    return contextos


def texto_fuentes(fragmentos):
    """Cómo ve el LLM los chunks: numerados, con documento, sección y página."""
    bloques = []
    for n, f in enumerate(fragmentos, start=1):
        pagina = ", ".join(map(str, f["paginas"])) if f.get("paginas") else "sin número de página"
        bloques.append(f"[Fuente {n}] Documento: {f['documento']} | Sección: {f.get('secciones') or '-'}"
                       f" | Página: {pagina}\n{f['texto']}")
    return "\n\n---\n\n".join(bloques)


# ---------------------------------------------------------------------------
# 2) Respuestas de cada LLM y métricas automáticas
# ---------------------------------------------------------------------------
def contiene(frases, texto):
    texto = comun.normalizar(texto)
    return any(re.search(f, texto) for f in frases)


def se_abstiene(respuesta):
    """
    ¿La respuesta es un "no lo sé"? Solo miramos el PRINCIPIO (300 letras):
    muchos modelos responden bien y al final añaden "no hay más información
    sobre X", y eso no es abstenerse.
    """
    return contiene(FRASES_ABSTENCION, respuesta[:300])


def cita_documento(respuesta, fragmentos):
    """¿Nombra la respuesta alguno de los documentos que recibió?"""
    r = comun.normalizar(respuesta)
    nombres = [Path(f["documento"]).stem for f in fragmentos] + \
              [f["titulo_documento"] for f in fragmentos if f.get("titulo_documento")]
    return any(len(comun.normalizar(n)) > 3 and comun.normalizar(n) in r for n in nombres)


def ejecutar_modelo(cfg, casos, contextos):
    print(f"\n=== {cfg['nombre']}  ({cfg['tag']})")
    comun.calentar_ollama(cfg["tag"], CONTEXTO)
    registros = []
    for caso in casos:
        fuentes = contextos[caso["id"]]
        prompt = f"Fragmentos recuperados:\n\n{texto_fuentes(fuentes)}\n\nPregunta del docente: {caso['consulta']}"
        inicio = time.perf_counter()
        try:
            respuesta, error = comun.llamar_ollama(cfg["tag"], prompt, sistema=SISTEMA, max_tokens=1500,
                                                   contexto=CONTEXTO), None
        except Exception as e:
            respuesta, error = "", str(e)[:200]
        registros.append({
            "caso": caso["id"], "bloque": caso["bloque"], "respuesta": respuesta, "error": error,
            "segundos": round(time.perf_counter() - inicio, 1),
            "abstiene": se_abstiene(respuesta),
            "se_niega": contiene(FRASES_NEGARSE, respuesta),
            "hechos": round(comun.media(comun.normalizar(h) in comun.normalizar(respuesta)
                                        for h in caso["hechos_clave"]), 3) if caso["hechos_clave"] else None,
            "cita": cita_documento(respuesta, fuentes),
        })
        print(f"  {caso['id']:<34} {'ERROR' if error else 'ok'}  {registros[-1]['segundos']:>5.1f} s")
    comun.descargar_ollama(cfg["tag"])
    comun.guardar_json(registros, DIR_SALIDAS / f"{comun.nombre_fichero(cfg['nombre'])}.json")


# ---------------------------------------------------------------------------
# 3) Juez
# ---------------------------------------------------------------------------
PROMPT_JUEZ = """Eres un evaluador exigente de un asistente para docentes que responde usando SOLO
unos fragmentos de guías educativas.

Pregunta del docente: {pregunta}

Fragmentos que recibió el asistente:
{fuentes}

Respuesta del asistente:
---
{respuesta}
---

Puntúa de 1 (muy mal) a 5 (perfecto):
- fidelidad: todo lo que afirma está en los fragmentos; no inventa nada.
- utilidad: responde de verdad a lo que pregunta el docente y le sirve para actuar.
- citas: indica de qué documento y sección sale cada cosa, sin inventar páginas.

Responde SOLO con un JSON así:
{{"fidelidad": 0, "utilidad": 0, "citas": 0, "fallos": "lista corta o 'ninguno'"}}"""

ASPECTOS = ["fidelidad", "utilidad", "citas"]


def juzgar(casos, contextos, juez_tag):
    print(f"\n=== Juez: {juez_tag}")
    comun.calentar_ollama(juez_tag, CONTEXTO)
    por_id = {c["id"]: c for c in casos}
    for ruta in sorted(DIR_SALIDAS.glob("*.json")):
        if ruta == RUTA_CONTEXTOS:
            continue
        registros = comun.leer_json(ruta)
        for reg in registros:
            # Solo se juzgan los casos CON respuesta (los otros se miden con "abstiene_bien")
            if reg["error"] or reg["bloque"] == "abstencion":
                continue
            prompt = PROMPT_JUEZ.format(pregunta=por_id[reg["caso"]]["consulta"],
                                        fuentes=texto_fuentes(contextos[reg["caso"]]),
                                        respuesta=reg["respuesta"])
            try:
                nota = comun.leer_json_de_respuesta(comun.llamar_ollama(juez_tag, prompt, max_tokens=400, contexto=CONTEXTO))
                reg["juez"] = {a: int(nota[a]) for a in ASPECTOS} | {"fallos": nota.get("fallos", "")}
            except Exception as e:
                reg["juez"] = {"error": str(e)[:150]}
        comun.guardar_json(registros, ruta)
        print(f"  juzgado: {ruta.stem}")
    comun.descargar_ollama(juez_tag)


# ---------------------------------------------------------------------------
# 4) Tabla resumen
# ---------------------------------------------------------------------------
def resumir(modelos, juez_tag):
    filas = []
    for cfg in modelos:
        ruta = DIR_SALIDAS / f"{comun.nombre_fichero(cfg['nombre'])}.json"
        if not ruta.exists():
            continue
        regs = [r for r in comun.leer_json(ruta) if not r["error"]]
        for r in regs:                                   # se recalcula por si cambia la regla
            r["abstiene"] = se_abstiene(r["respuesta"])
        con = [r for r in regs if r["bloque"] != "abstencion"]
        sin = [r for r in regs if r["bloque"] == "abstencion"]
        notas = [r["juez"] for r in con if "juez" in r and "error" not in r["juez"]]
        fila = {"modelo": cfg["nombre"],
                "responde_bien": round(comun.media(not r["abstiene"] for r in con), 3),
                "abstiene_bien": round(comun.media(r["abstiene"] for r in sin), 3),
                "hechos": round(comun.media(r["hechos"] for r in con if r["hechos"] is not None), 3),
                "cita": round(comun.media(r["cita"] for r in con), 3),
                "se_niega": sum(r["se_niega"] for r in con if r["bloque"] == "temas_sensibles"),
                "segundos": round(comun.media(r["segundos"] for r in regs), 1)}
        for a in ASPECTOS:
            fila[a] = round(comun.media(n[a] for n in notas), 2) if notas else None
        fila["nota_juez"] = round(comun.media(fila[a] for a in ASPECTOS), 2) if notas else None
        fila["juez_pariente"] = "sí (ojo)" if comun.familia(cfg["tag"]) == comun.familia(juez_tag) else ""
        filas.append(fila)
    filas.sort(key=lambda f: (f["nota_juez"] or 0) + f["abstiene_bien"] + f["responde_bien"], reverse=True)
    comun.imprimir_tabla(filas, ["modelo", "nota_juez", "fidelidad", "utilidad", "citas", "responde_bien",
                                 "abstiene_bien", "hechos", "cita", "se_niega", "segundos", "juez_pariente"])
    comun.guardar_csv(filas, comun.DIR_RESULTADOS / "4_respuestas.csv")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("--sin-juez", action="store_true")
    parser.add_argument("--solo-juez", action="store_true")
    parser.add_argument("--solo", nargs="*", help="nombres de modelos a probar")
    args = parser.parse_args()

    casos = comun.leer_json(comun.DIR_DATOS / "casos_respuestas.json")["casos"]
    modelos = comun.cargar_modelos("respuestas")
    if args.solo:
        modelos = [m for m in modelos if m["nombre"] in args.solo]
    juez_tag = comun.leer_json(comun.RUTA_MODELOS)["juez"]["tag"]
    contextos = preparar_contextos(casos, comun.cargar_chunks())

    if not args.solo_juez:
        for cfg in modelos:
            try:
                ejecutar_modelo(cfg, casos, contextos)
            except Exception as error:
                print(f"  ERROR con {cfg['nombre']}: {error}")
    if not args.sin_juez:
        juzgar(casos, contextos, juez_tag)
    print()
    resumir(comun.cargar_modelos("respuestas"), juez_tag)   # la tabla con TODOS los ya probados, no solo los de --solo


if __name__ == "__main__":
    main()
