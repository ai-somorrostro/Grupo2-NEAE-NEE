"""
probar_agente_casos.py · Los 10 mensajes de ejemplo con el modelo de verdad (qwen3.5:9b)
========================================================================================
Pasa cada mensaje de pruebas/mensajes_casos.json por el agente y enseña qué ha extraído y qué
pregunta después. Comprueba la necesidad y la etapa, que no se pierda lo que el mensaje dice
(debe_tener) y que no se invente lo que no dice (no_debe_tener). No envía ni registra nada. Los mensajes son inventados y sin datos personales.

Uso (con Ollama en marcha, desde la raíz del repo):
    python -m pruebas.probar_agente_casos
Fuera del servidor, por el túnel SSH de casos_uso/README.md, antes hay que poner
OLLAMA_HOST=http://127.0.0.1:11435.
"""
import json
import time
from pathlib import Path

from chatbot import agente_casos as agente
from chatbot.caso import leer

MENSAJES = Path(__file__).with_name("mensajes_casos.json")


def main():
    aciertos = 0
    mensajes = json.loads(MENSAJES.read_text(encoding="utf-8"))
    for m in mensajes:
        conv = agente.Conversacion()
        inicio = time.time()
        agente.procesar_mensaje(conv, m["mensaje"])
        fallos = [f"{c} debería ser {v}" for c, v in m["esperado"].items() if conv.datos.get(c) != v]
        fallos += [f"se ha perdido {c}" for c in m["debe_tener"] if not leer(conv.datos, c)]
        fallos += [f"se ha inventado {c}" for c in m["no_debe_tener"] if leer(conv.datos, c)]
        fallos += ["el LLM ha fallado" for p in conv.traza if p["accion"] == "error del LLM"]
        bien = not fallos
        aciertos += bien
        print(f"\n=== {m['id']} · {'BIEN' if bien else 'MAL'} · {time.time() - inicio:.1f} s · {conv.fase}")
        print(f"Mensaje:  {m['mensaje']}")
        print(f"Extraído: {json.dumps(conv.datos, ensure_ascii=False, indent=2)}")
        if not bien:
            print(f"FALLOS:   {'; '.join(fallos)}")
        if conv.fase == "charla":
            print(f"Agente:   {conv.mensajes[-1][1]}")
        elif conv.aviso:
            print(f"Aviso:    {conv.aviso}")
    print(f"\nMensajes sin fallos: {aciertos}/{len(mensajes)}. "
          "Lee también lo extraído: un campo puede estar relleno y no ser fiel al mensaje.")


if __name__ == "__main__":
    main()
