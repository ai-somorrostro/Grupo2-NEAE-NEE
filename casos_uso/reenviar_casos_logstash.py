"""
REENVIAR: manda los casos ya guardados en data/casos/casos_simulados.json a Logstash
para que aparezcan en Elasticsearch (neae-casos-g2) y en el dashboard.

Es un paso manual, solo hace falta la primera vez o si se recrea el índice.

Uso:
    python casos_uso/reenviar_casos_logstash.py
    python casos_uso/reenviar_casos_logstash.py --traspasos   # los traspasos del agente de casos
"""
import json
import os
import sys
from pathlib import Path

import requests

RAIZ = Path(__file__).resolve().parents[1]
CASOS = RAIZ / "data" / "casos" / "casos_simulados.json"
TRASPASOS = RAIZ / "data" / "casos" / "traspasos.jsonl"      # una línea por intento de envío
LOGSTASH_URL = os.getenv("LOGSTASH_CASOS_URL", "http://192.168.136.213:8080")


def main():
    ruta = TRASPASOS if "--traspasos" in sys.argv[1:] else CASOS
    if not ruta.exists():
        raise SystemExit(f"No existe {ruta}")

    texto = ruta.read_text(encoding="utf-8")
    if ruta == TRASPASOS:
        casos = [json.loads(linea) for linea in texto.splitlines() if linea.strip()]
    else:
        casos = json.loads(texto)
    print(f"Casos a enviar: {len(casos)}")
    print(f"Logstash: {LOGSTASH_URL}")

    enviados = 0
    errores = 0
    for caso in casos:
        try:
            respuesta = requests.post(LOGSTASH_URL, json=caso, timeout=5)
            respuesta.raise_for_status()
            enviados += 1
            print(f"  ok  {caso.get('chunk_id')}  {caso.get('titulo', '')[:70]}")
        except requests.RequestException as error:
            errores += 1
            print(f"  error  {caso.get('chunk_id')}: {error}")

    print(f"\nEnviados: {enviados}  ·  Errores: {errores}")
    if errores:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
