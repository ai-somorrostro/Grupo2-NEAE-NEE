"""
calibrar_umbral.py · Elige el umbral del reranker con preguntas reales
======================================================================
Pasa por el MISMO camino que el chatbot (búsqueda híbrida + reranker) dos grupos de preguntas:
  - CON respuesta:  benchmark/datos/preguntas_recuperacion.json
  - SIN respuesta:  benchmark/datos/preguntas_abstencion.json
y mira la nota del MEJOR fragmento de cada una.
 
Un buen umbral deja las "con respuesta" por encima y las "sin respuesta" por debajo.
Imprime cuánto acierta cada umbral y recomienda el mejor (acierto equilibrado:
la media de "% de con-respuesta que responde" y "% de sin-respuesta que se calla").
 
Uso (desde la raíz del repo, en el clúster):
    python -m pruebas.calibrar_umbral
Tarda 1-3 minutos. Luego copia el umbral recomendado en chatbot/config.py (UMBRAL_RESPONDER).
"""
import json
 
from chatbot import buscador, config, reranker
 
 
def leer(ruta):
    with open(ruta, encoding="utf-8") as f:
        datos = json.load(f)
    return datos["preguntas"] if isinstance(datos, dict) else datos
 
 
def mejor_nota(pregunta):
    candidatos = buscador.buscar_hibrida(pregunta, k=config.CANDIDATOS)
    return reranker.reordenar(pregunta, candidatos)[0]["puntuacion_reranker"]
 
 
def main():
    con = [p["consulta"] for p in leer("benchmark/datos/preguntas_recuperacion.json")]
    sin = [p["consulta"] for p in leer("benchmark/datos/preguntas_abstencion.json")]
    print(f"{len(con)} preguntas con respuesta y {len(sin)} sin respuesta. Calculando...")
 
    notas_con = [mejor_nota(p) for p in con]
    notas_sin = [mejor_nota(p) for p in sin]
 
    def acierto(umbral):
        responde = sum(n >= umbral for n in notas_con) / len(notas_con)
        se_calla = sum(n < umbral for n in notas_sin) / len(notas_sin)
        return responde, se_calla, (responde + se_calla) / 2
 
    print("\numbral   responde (con)   se calla (sin)   equilibrado")
    for u in [0.5, 0.8, 0.9, 0.93, 0.95, 0.97, 0.98, 0.988]:
        r, c, e = acierto(u)
        print(f"{u:<8} {r:>10.0%} {c:>16.0%} {e:>13.0%}")
 
    candidatos = sorted(set(notas_con + notas_sin))
    mejor = max(candidatos, key=lambda u: acierto(u)[2])
    r, c, e = acierto(mejor)
    print(f"\nUmbral recomendado: {mejor:.3f}  (responde {r:.0%}, se calla {c:.0%}, equilibrado {e:.0%})")
 
    print("\nPreguntas SIN respuesta con nota más alta (las más peligrosas):")
    for n, p in sorted(zip(notas_sin, sin), reverse=True)[:5]:
        print(f"  {n:.3f}  {p}")
    print("\nPreguntas CON respuesta con nota más baja (las que se perderían):")
    for n, p in sorted(zip(notas_con, con))[:5]:
        print(f"  {n:.3f}  {p}")
 
 
if __name__ == "__main__":
    main()
 