"""
probar_agente_casos.py · Los 10 mensajes de ejemplo con el modelo de verdad (qwen3.5:9b)
========================================================================================
Pasa cada mensaje de pruebas/mensajes_casos.json por el agente y enseña qué ha extraído y qué
pregunta después. No envía ni registra nada. Los mensajes son inventados y sin datos personales.

Uso (con Ollama en marcha, desde la raíz del repo):
    python -m pruebas.probar_agente_casos
Fuera del servidor, por el túnel SSH de casos_uso/README.md, antes hay que poner
OLLAMA_HOST=http://127.0.0.1:11435.
"""
import json
import time
from pathlib import Path

from chatbot import agente_casos as agente

MENSAJES = Path(__file__).with_name("mensajes_casos.json")


def main():
    aciertos = 0
    mensajes = json.loads(MENSAJES.read_text(encoding="utf-8"))
    for m in mensajes:
        conv = agente.Conversacion()
        inicio = time.time()
        agente.procesar_mensaje(conv, m["mensaje"])
        bien = all(conv.datos.get(c) == v for c, v in m["esperado"].items()) and \
            not any(p["accion"] == "error del LLM" for p in conv.traza)
        aciertos += bien
        print(f"\n=== {m['id']} · {'BIEN' if bien else 'MAL'} · {time.time() - inicio:.1f} s · {conv.fase}")
        print(f"Mensaje:  {m['mensaje']}")
        print(f"Extraído: {json.dumps(conv.datos, ensure_ascii=False, indent=2)}")
        if not bien:
            print(f"Esperado: {m['esperado']}")
        if conv.fase == "charla":
            print(f"Agente:   {conv.mensajes[-1][1]}")
        elif conv.aviso:
            print(f"Aviso:    {conv.aviso}")
    print(f"\nNecesidad y etapa correctas: {aciertos}/{len(mensajes)}. "
          "Revisa a mano que no haya inventado datos que el mensaje no dice.")


if __name__ == "__main__":
    main()
