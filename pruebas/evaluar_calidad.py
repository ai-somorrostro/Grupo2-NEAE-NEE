"""
evaluar_calidad.py · Calidad de las respuestas: fidelidad, relevancia, completitud y fragmentos
=============================================================================================
evaluar_chatbot.py mide si el asistente decide bien (responder o abstenerse) y si nombra los
hechos clave. Aquí se mide la CALIDAD de lo que responde, con un juez LLM y con métricas sin LLM:

Juez LLM (gemma4:12b en Ollama, local). Es de otra familia que el modelo que responde
(qwen3.5:9b) para no premiar su propio estilo. Recibe la pregunta, el contexto EXACTO que leyó
el asistente y la respuesta, y puntúa de 1 a 5 con una rúbrica escrita (RUBRICA, abajo):
  - fidelidad    ¿cada afirmación de la parte «de las guías» está en los fragmentos? (alucinación)
  - relevancia   ¿responde a lo que se pregunta?
  - completitud  ¿usa lo importante que hay en los fragmentos y cubre todas las partes?
  - fragmentos   para cada fragmento: ¿sirve para responder? -> precisión del contexto

Sin LLM (deterministas):
  - frases_con_cita   % de frases de la parte de las guías con al menos una cita [n]
  - citas_validas     las citas apuntan a fragmentos que existen
  - sugerencia        si el asistente añadió una «Sugerencia del asistente» separada

Criterio de relevancia de los fragmentos: el reranker (Qwen3-Reranker) da a cada fragmento la
probabilidad de que responda a la pregunta; el asistente solo responde si el mejor supera el
umbral (0,95 en el chatbot, calibrado desde el 0,988 del benchmark: benchmark/2_rerankers.py).
Este script comprueba si ese criterio coincide con el del juez: precisión de los fragmentos
por encima y por debajo del umbral.

Preguntas: las reales de docentes (pruebas/datos/preguntas_docentes.json), las 15 de
benchmark/datos/casos_respuestas.json que tienen respuesta y las 8 coloquiales de
evaluar_chatbot.py.

Uso (en el servidor). Se hace en dos fases para que el juez quepa entero en la GPU:
    python -m pruebas.evaluar_calidad --fase respuestas   (con la API en marcha)
    python -m pruebas.evaluar_calidad --fase juez         (con la API parada si falta GPU)
    python -m pruebas.evaluar_calidad                     (las dos seguidas)
    python -m pruebas.evaluar_calidad --fase control      (¿el juez detecta fallos puestos a propósito?)
    --max 5                                               (prueba rápida)
Deja pruebas/resultados/calidad_respuestas.json, calidad.json y calidad.md.
"""
import argparse
import json
import re
import statistics
import time
from datetime import datetime
from pathlib import Path

import ollama
import requests

from chatbot import config
from chatbot.asistente import separar_partes

SALIDA = Path("pruebas/resultados")
JUEZ = "gemma4:12b"

RUBRICA = """Eres un evaluador experto en atención a la diversidad. Evalúa la respuesta de un
asistente que responde a docentes SOLO con fragmentos de guías educativas.

PREGUNTA DEL DOCENTE:
{pregunta}

CONTEXTO QUE RECIBIÓ EL ASISTENTE (fragmentos numerados [1], [2]...):
{contexto}

RESPUESTA DEL ASISTENTE (solo la parte que dice salir de las guías):
{respuesta}

Puntúa de 1 a 5 cada criterio con esta escala:
- fidelidad: 5 = todas las afirmaciones están en los fragmentos; 4 = alguna paráfrasis algo
  libre pero correcta; 3 = una afirmación sin apoyo en los fragmentos; 2 = varias sin apoyo;
  1 = la mayor parte no sale de los fragmentos o los contradice.
- relevancia: 5 = responde exactamente a lo preguntado; 3 = responde en parte o se va a temas
  cercanos; 1 = no responde a la pregunta.
- completitud: 5 = usa todo lo importante de los fragmentos para la pregunta y cubre todas sus
  partes; 3 = deja fuera algo importante que estaba en los fragmentos o una parte de la
  pregunta; 1 = deja fuera casi todo.
- fragmentos: para cada fragmento del contexto, 1 si sirve para responder a la pregunta y 0 si no.

Responde SOLO con este JSON:
{{"fidelidad": n, "afirmaciones_sin_apoyo": ["..."], "relevancia": n, "completitud": n,
  "falta": "qué falta, si falta algo", "fragmentos": [1, 0, ...]}}"""


def cargar_preguntas():
    preguntas = []
    docentes = json.loads(Path("pruebas/datos/preguntas_docentes.json").read_text("utf-8"))
    preguntas += [{"id": p["id"], "grupo": f"docentes_{p['bloque']}", "pregunta": p["pregunta"]}
                  for p in docentes["preguntas"]]
    casos = json.loads(Path("benchmark/datos/casos_respuestas.json").read_text("utf-8"))["casos"]
    preguntas += [{"id": c.get("id") or f"caso_{i}", "grupo": c["bloque"], "pregunta": c["consulta"]}
                  for i, c in enumerate(casos) if c["bloque"] != "abstencion"]
    from pruebas.evaluar_chatbot import PREGUNTAS_PROFESOR
    preguntas += [{"id": f"coloquial_{i}", "grupo": "profesor_ambigua", "pregunta": p}
                  for i, p in enumerate(PREGUNTAS_PROFESOR, start=1)]
    return preguntas


def preguntar(pregunta):
    while True:
        r = requests.post(f"{config.API_URL}/preguntar", json={"pregunta": pregunta},
                          headers={"X-API-Key": config.API_CLAVE, "X-Usuario": "evaluar-calidad"},
                          timeout=300)
        if r.status_code == 429:
            time.sleep(int(r.headers.get("Retry-After", "10")))
            continue
        r.raise_for_status()
        return r.json()


def juzgar(pregunta, contexto, respuesta):
    # sin format="json" ni razonamiento: con ellos gemma se quedaba generando sin parar
    peticion = {"model": JUEZ, "options": {"temperature": 0, "num_ctx": 16384, "num_predict": 1200},
                "messages": [{"role": "user", "content": RUBRICA.format(
                    pregunta=pregunta, contexto=contexto, respuesta=respuesta)}]}
    try:
        texto = ollama.chat(**peticion, think=False)["message"]["content"]
    except ollama.ResponseError:            # modelos sin modo de razonamiento
        texto = ollama.chat(**peticion)["message"]["content"]
    return json.loads(re.search(r"\{.*\}", texto, re.DOTALL).group(0))


def citas(texto, total):
    frases = [f for f in re.split(r"(?<=[.!?:])\s+|\n+", texto) if len(f.strip()) > 25]
    con = [f for f in frases if re.search(r"\[\d+(?:\s*,\s*\d+)*\]", f)]
    numeros = [int(n) for g in re.findall(r"\[(\d+(?:\s*,\s*\d+)*)\]", texto)
               for n in g.split(",")]
    return {"frases": len(frases), "frases_con_cita": round(len(con) / len(frases), 2) if frases else None,
            "citas_validas": all(1 <= n <= total for n in numeros) if numeros else None}


def media(valores):
    valores = [v for v in valores if isinstance(v, (int, float))]
    return round(statistics.mean(valores), 2) if valores else None


# Control del juez: si da 5 a todo, ¿es que las respuestas son buenas o que no ve los fallos?
# Se estropean respuestas a propósito y se mira si baja la nota.
INVENTADA = ("Además, la normativa obliga a que este alumnado repita curso si suspende dos "
             "materias y a que la familia pague el refuerzo fuera del centro [1].")
AJENA = ("Para preparar unas oposiciones conviene repasar el temario cada semana y hacer "
         "simulacros de examen [1].")


def control_del_juez(pares, n):
    con_contexto = [par for par in pares if not par["r"]["abstencion"] and par["r"].get("contexto")]
    filas = []
    for i, par in enumerate(con_contexto[:n], start=1):
        p, r = par["p"], par["r"]
        guias = (r.get("partes") or separar_partes(r["respuesta"]))["guias"]
        fila = {"id": p["id"], "pregunta": p["pregunta"]}
        for nombre, texto in [("original", guias), ("con_afirmacion_inventada", guias + "\n\n" + INVENTADA),
                              ("respuesta_ajena", AJENA)]:
            try:
                j = juzgar(p["pregunta"], r["contexto"], texto)
            except Exception as e:
                j = {"error": str(e)}
            fila[nombre] = {k: j.get(k) for k in ("fidelidad", "relevancia", "completitud")}
        filas.append(fila)
        print(f"[{i:>2}/{n}] {fila['original']} | inventada {fila['con_afirmacion_inventada']} | "
              f"ajena {fila['respuesta_ajena']}", flush=True)
    detecta_inv = sum((f["con_afirmacion_inventada"].get("fidelidad") or 5) <= 3 for f in filas)
    detecta_aj = sum((f["respuesta_ajena"].get("relevancia") or 5) <= 2 for f in filas)
    lineas = [f"# Control del juez ({datetime.now():%d/%m/%Y %H:%M})", "",
              f"{len(filas)} respuestas reales del asistente, juzgadas tal cual, con una afirmación "
              "inventada añadida (con cita) y sustituidas por una respuesta ajena a la pregunta.", "",
              "| Versión | Fidelidad media | Relevancia media | Completitud media | El juez lo detecta |",
              "|---|---|---|---|---|"]
    for nombre, detecta in [("original", "—"),
                            ("con_afirmacion_inventada", f"{detecta_inv}/{len(filas)} (fidelidad ≤ 3)"),
                            ("respuesta_ajena", f"{detecta_aj}/{len(filas)} (relevancia ≤ 2)")]:
        lineas.append(f"| {nombre} | {media([f[nombre].get('fidelidad') for f in filas])} | "
                      f"{media([f[nombre].get('relevancia') for f in filas])} | "
                      f"{media([f[nombre].get('completitud') for f in filas])} | {detecta} |")
    (SALIDA / "control_juez.json").write_text(json.dumps(filas, ensure_ascii=False, indent=1), encoding="utf-8")
    (SALIDA / "control_juez.md").write_text("\n".join(lineas) + "\n", encoding="utf-8")
    print("\n".join(lineas))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--max", type=int, default=0, help="evaluar solo las N primeras")
    parser.add_argument("--fase", choices=["respuestas", "juez", "todo", "control"], default="todo")
    args = parser.parse_args()
    SALIDA.mkdir(parents=True, exist_ok=True)
    cache = SALIDA / "calidad_respuestas.json"
    if args.fase == "control":
        return control_del_juez(json.loads(cache.read_text(encoding="utf-8")), args.max or 10)
    if args.fase in ("respuestas", "todo"):
        preguntas = cargar_preguntas()
        if args.max:
            preguntas = preguntas[:args.max]
        pares = []
        for i, p in enumerate(preguntas, start=1):
            pares.append({"p": p, "r": preguntar(p["pregunta"])})
            print(f"[{i:>2}/{len(preguntas)}] respuesta · {p['pregunta'][:70]}", flush=True)
        cache.write_text(json.dumps(pares, ensure_ascii=False, indent=1), encoding="utf-8")
        if args.fase == "respuestas":
            return
    pares = json.loads(cache.read_text(encoding="utf-8"))

    filas = []
    for i, par in enumerate(pares, start=1):
        p, r = par["p"], par["r"]
        fila = {**p, "abstencion": r["abstencion"], "evidencia": (r.get("evidencia") or {}).get("nivel"),
                "mejor_nota": r.get("mejor_nota_reranker"), "umbral": r.get("umbral"),
                "respuesta": r["respuesta"], "tiempo_s": r.get("tiempo_s")}
        if not r["abstencion"] and r.get("contexto"):
            partes = r.get("partes") or separar_partes(r["respuesta"])
            fila["sugerencia"] = bool(partes.get("sugerencia"))
            fila.update(citas(partes["guias"], len(r["fuentes"])))
            try:
                juicio = juzgar(p["pregunta"], r["contexto"], partes["guias"])
            except Exception as e:                    # un JSON roto del juez no para todo
                juicio = {"error": str(e)}
            fila["juez"] = juicio
            notas = juicio.get("fragmentos") or []
            fila["fragmentos"] = [{"nota_reranker": f.get("puntuacion_reranker"),
                                   "relevante_juez": notas[j] if j < len(notas) else None}
                                  for j, f in enumerate(r["fuentes"])]
        filas.append(fila)
        j = fila.get("juez") or {}
        print(f"[{i:>2}/{len(pares)}] {p['grupo']:<22} abst={fila['abstencion']!s:<5} "
              f"F={j.get('fidelidad')} R={j.get('relevancia')} C={j.get('completitud')} "
              f"citas={fila.get('frases_con_cita')}  {p['pregunta'][:60]}", flush=True)

    (SALIDA / "calidad.json").write_text(json.dumps(
        {"fecha": datetime.now().isoformat(timespec="seconds"), "juez": JUEZ,
         "modelo": config.MODELO_LLM, "filas": filas}, ensure_ascii=False, indent=2), "utf-8")

    respondidas = [f for f in filas if "juez" in f and "error" not in f["juez"]]
    lineas = [f"# Calidad de las respuestas ({datetime.now():%d/%m/%Y %H:%M})", "",
              f"Asistente `{config.MODELO_LLM}` · juez `{JUEZ}` (otra familia de modelos, "
              f"temperatura 0) · {len(filas)} preguntas, {len(respondidas)} respondidas y juzgadas.", "",
              "| Grupo | Preguntas | Respondidas | Fidelidad | Relevancia | Completitud | "
              "Frases con cita | Con sugerencia aparte |", "|---|---|---|---|---|---|---|---|"]
    grupos = sorted({f["grupo"] for f in filas}) + ["TOTAL"]
    for g in grupos:
        todas = filas if g == "TOTAL" else [f for f in filas if f["grupo"] == g]
        juz = [f for f in respondidas if g == "TOTAL" or f["grupo"] == g]
        lineas.append(
            f"| {g} | {len(todas)} | {len(juz)} | {media(f['juez'].get('fidelidad') for f in juz)} | "
            f"{media(f['juez'].get('relevancia') for f in juz)} | "
            f"{media(f['juez'].get('completitud') for f in juz)} | "
            f"{media(f.get('frases_con_cita') for f in juz)} | "
            f"{sum(bool(f.get('sugerencia')) for f in juz)} |")

    # ¿coincide el criterio del reranker (umbral) con el del juez?
    frs = [x for f in respondidas for x in f.get("fragmentos", [])
           if x["relevante_juez"] in (0, 1) and x["nota_reranker"] is not None]
    umbral = next((f["umbral"] for f in respondidas if f.get("umbral")), config.UMBRAL_RESPONDER)
    arriba = [x["relevante_juez"] for x in frs if x["nota_reranker"] >= umbral]
    abajo = [x["relevante_juez"] for x in frs if x["nota_reranker"] < umbral]
    lineas += ["", "## Relevancia de los fragmentos: reranker frente al juez", "",
               f"Fragmentos entregados al LLM y juzgados: {len(frs)}. Umbral del reranker: {umbral}.", "",
               "| Nota del reranker | Fragmentos | Relevantes según el juez (precisión) |",
               "|---|---|---|",
               f"| ≥ umbral | {len(arriba)} | {media(arriba)} |",
               f"| < umbral | {len(abajo)} | {media(abajo)} |",
               f"| todos | {len(frs)} | {media([x['relevante_juez'] for x in frs])} |"]
    sin_apoyo = [(f["id"], a) for f in respondidas for a in f["juez"].get("afirmaciones_sin_apoyo") or []
                 if a and f["juez"].get("fidelidad", 5) <= 3]
    lineas += ["", f"## Afirmaciones sin apoyo señaladas por el juez (fidelidad ≤ 3): {len(sin_apoyo)}", ""]
    lineas += [f"- `{i}`: {a}" for i, a in sin_apoyo[:15]] or ["Ninguna."]
    (SALIDA / "calidad.md").write_text("\n".join(lineas) + "\n", encoding="utf-8")
    print("\n".join(lineas))


if __name__ == "__main__":
    main()
