"""
evaluar_chatbot.py · Batería de pruebas del chatbot (de principio a fin)
========================================================================
Pasa por responder() (lo mismo que usa el frontend) tres grupos de preguntas:
 
  A. benchmark/datos/casos_respuestas.json  (40 casos ya verificados contra el corpus)
       - tool_y_citas (10) y temas_sensibles (5): TIENE que responder
       - abstencion (25): temas que NO están en las guías -> TIENE que decir "no encuentro"
  B. PREGUNTAS_PROFESOR (abajo): dudas escritas como las escribiría un profesor,
     ambiguas o coloquiales. TIENE que responder.
 
Para cada pregunta mide:
  - acierta_decision: responde cuando debe y se calla cuando debe
  - hechos:           % de "hechos clave" del caso que aparecen en la respuesta
  - doc_correcto:     alguno de los documentos correctos está entre las fuentes
  - cita:             la respuesta cita al menos un fragmento [n]
  - tiempo_s
 
Uso (en el clúster, desde la raíz del repo):
    python -m pruebas.evaluar_chatbot
    python -m pruebas.evaluar_chatbot agente     (guarda evaluacion_agente.csv / .md)
Tarda unos minutos. Deja el detalle en pruebas/resultados/evaluacion.csv
y un resumen en pruebas/resultados/evaluacion.md (para la memoria del reto).
Con AGENTE=0 en el entorno se evalúa la búsqueda fija (sin agente), para comparar.
"""
import csv
import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path
 
from chatbot.asistente import NO_ENCONTRADO, precargar, responder
 
CASOS = Path("benchmark/datos/casos_respuestas.json")
SALIDA = Path("pruebas/resultados")
 
PREGUNTAS_PROFESOR = [
    "Tengo un chaval que no para quieto en clase y no deja dar la clase, ¿qué hago?",
    "¿Cómo puedo adaptar un examen a un alumno con discapacidad intelectual?",
    "Una alumna no habla nada en clase y se pone muy nerviosa si le pregunto, ¿cómo la ayudo?",
    "Tengo un alumno autista que se bloquea cuando cambiamos de actividad",
    "¿Qué hago con un alumno que lee muy mal y se salta letras?",
    "Me han dicho que un alumno es superdotado pero suspende, ¿es normal?",
    "Un alumno sordo se incorpora a mi clase la semana que viene, ¿qué tengo que preparar?",
    "Creo que una alumna no come en el recreo y está adelgazando mucho",
]
 
 
def normalizar(texto):
    texto = unicodedata.normalize("NFD", (texto or "").lower())
    return "".join(c for c in texto if unicodedata.category(c) != "Mn")
 
 
def evaluar(caso, debe_responder):
    r = responder(caso["consulta"])
    respondio = not r["abstencion"] and not r["respuesta"].strip().startswith(NO_ENCONTRADO)
    docs_fuentes = {f.get("doc_id") or f["chunk_id"].split("-")[0] for f in r["fragmentos"]}
    hechos = caso.get("hechos_clave") or []
    texto = normalizar(r["respuesta"])
    return {
        "grupo": caso["grupo"],
        "pregunta": caso["consulta"],
        "debe_responder": debe_responder,
        "respondio": respondio,
        "acierta_decision": respondio == debe_responder,
        "hechos": round(sum(normalizar(h) in texto for h in hechos) / len(hechos), 2) if hechos and respondio else "",
        "doc_correcto": bool(set(caso.get("docs_relevantes") or []) & docs_fuentes) if caso.get("docs_relevantes") else "",
        "cita": bool(re.search(r"\[\d+\]", r["respuesta"])) if respondio else "",
        "nota_reranker": r["mejor_nota_reranker"],
        "tiempo_s": r["tiempo_s"],
        "busquedas": " | ".join(r.get("busquedas", [])),
        # herramientas que eligió el agente, en orden (vacío si se usa la búsqueda fija)
        "herramientas": " > ".join(p["herramienta"] for p in r.get("traza") or []),
        "respuesta": r["respuesta"].replace("\n", " ")[:500],
    }
 
 
def media(filas, campo):
    valores = [float(f[campo]) for f in filas if f[campo] != ""]
    return f"{sum(valores) / len(valores):.0%}" if valores else "-"
 
 
def main():
    import sys
    sufijo = f"_{sys.argv[1]}" if len(sys.argv) > 1 else ""
    with open(CASOS, encoding="utf-8") as f:
        casos = json.load(f)["casos"]
    preguntas = [dict(c, grupo=c["bloque"]) for c in casos]
    preguntas += [{"consulta": p, "grupo": "profesor_ambigua"} for p in PREGUNTAS_PROFESOR]
 
    print("Cargando modelos...")
    precargar()
    filas = []
    for i, caso in enumerate(preguntas, start=1):
        fila = evaluar(caso, debe_responder=caso["grupo"] != "abstencion")
        filas.append(fila)
        marca = "OK " if fila["acierta_decision"] else "MAL"
        print(f"[{i:>2}/{len(preguntas)}] {marca} {fila['grupo']:<16} {fila['tiempo_s']:>5}s  {caso['consulta'][:70]}")
 
    SALIDA.mkdir(parents=True, exist_ok=True)
    with open(SALIDA / f"evaluacion{sufijo}.csv", "w", newline="", encoding="utf-8") as f:
        escritor = csv.DictWriter(f, fieldnames=list(filas[0].keys()))
        escritor.writeheader()
        escritor.writerows(filas)
 
    lineas = [f"# Evaluación del chatbot ({datetime.now():%d/%m/%Y %H:%M})", "",
              "| Grupo | Preguntas | Decisión correcta | Hechos clave | Doc. correcto | Cita | Tiempo medio |",
              "|---|---|---|---|---|---|---|"]
    for grupo in ["tool_y_citas", "temas_sensibles", "abstencion", "profesor_ambigua", "TOTAL"]:
        g = filas if grupo == "TOTAL" else [f for f in filas if f["grupo"] == grupo]
        if not g:
            continue
        tiempo = sum(f["tiempo_s"] for f in g) / len(g)
        lineas.append(f"| {grupo} | {len(g)} | {media(g, 'acierta_decision')} | {media(g, 'hechos')} | "
                      f"{media(g, 'doc_correcto')} | {media(g, 'cita')} | {tiempo:.1f} s |")
    fallos = [f for f in filas if not f["acierta_decision"]]
    lineas += ["", f"## Fallos de decisión ({len(fallos)})", ""]
    lineas += [f"- **{f['grupo']}** (debía {'responder' if f['debe_responder'] else 'callarse'}, "
               f"nota {f['nota_reranker']}): {f['pregunta']}" for f in fallos] or ["Ninguno."]
    (SALIDA / f"evaluacion{sufijo}.md").write_text("\n".join(lineas) + "\n", encoding="utf-8")
    print("\n" + "\n".join(lineas))
 
 
if __name__ == "__main__":
    main()
 
