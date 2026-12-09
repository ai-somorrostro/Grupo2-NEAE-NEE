#!/usr/bin/env bash
# bench_ollama.sh: prepara un modelo en Ollama y lanza el Bloque A (vision y OCR).
#
# Uso:
#   benchmark/LLM/bench_ollama.sh <clave_catalogo> <tag_ollama> [opciones extra de bloque_a_vision.py]
#
# Ejemplos:
#   benchmark/LLM/bench_ollama.sh qwen3.6-35b-a3b hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:UD-Q4_K_XL
#   benchmark/LLM/bench_ollama.sh gemma4-31b gemma4:31b --casos infografia_gagne
#
# Variables opcionales:
#   SCRIPT     ruta de bloque_a_vision.py   (por defecto benchmark/LLM/bloque_a_vision.py)
#   TIMEOUT    segundos por peticion         (por defecto 900)
#   KEEPALIVE  tiempo que el modelo sigue cargado tras calentarlo (por defecto 30m)
#
# Que hace:
#   1. Si el modelo ya esta cargado y caliente, lo reutiliza.
#   2. Si no: descarga de memoria los demas modelos, hace "ollama pull" y lo carga
#      con una peticion de calentamiento (la primera carga puede tardar varios minutos).
#   3. Muestra "ollama ps" y avisa si no esta al 100% en GPU.
#   4. Lanza bloque_a_vision.py con el mismo --timeout para todos los modelos.

set -uo pipefail

if [ $# -lt 2 ]; then
  echo "Uso: $0 <clave_catalogo> <tag_ollama> [opciones extra de bloque_a_vision.py]" >&2
  exit 1
fi

CLAVE="$1"
TAG="$2"
shift 2

SCRIPT="${SCRIPT:-benchmark/LLM/bloque_a_vision.py}"
TIMEOUT="${TIMEOUT:-900}"
KEEPALIVE="${KEEPALIVE:-30m}"

if [ ! -f "$SCRIPT" ]; then
  echo "[bench] ERROR: no encuentro $SCRIPT (ejecuta esto desde la raiz del repo o define SCRIPT=...)" >&2
  exit 1
fi

cargado() {
  ollama ps | awk 'NR>1{print $1}' | grep -Fxq "$1"
}

if cargado "$TAG"; then
  echo "[bench] $TAG ya esta cargado: se reutiliza."
else
  echo "[bench] Descargando de memoria otros modelos..."
  ollama ps | awk 'NR>1{print $1}' | xargs -r -n1 ollama stop

  echo "[bench] ollama pull $TAG"
  if ! ollama pull "$TAG"; then
    echo "[bench] ERROR: ollama pull fallo. Revisa el tag y la conexion." >&2
    exit 1
  fi

  echo "[bench] Cargando y calentando $TAG (puede tardar varios minutos la primera vez)..."
  if ! ollama run "$TAG" --keepalive "$KEEPALIVE" "hola" >/dev/null 2>&1; then
    echo "[bench] ERROR: el modelo no cargo. Mira el log con:" >&2
    echo "        sudo journalctl -u ollama -n 100 --no-pager" >&2
    echo "        y comprueba OLLAMA_LOAD_TIMEOUT (ver README_bloque_a.md, seccion 2)." >&2
    exit 1
  fi
fi

echo "[bench] Estado de Ollama:"
ollama ps
if ! ollama ps | grep -F "$TAG" | grep -q "100% GPU"; then
  echo "[bench] AVISO: $TAG no figura al 100% en GPU. Los tiempos no seran comparables." >&2
fi

echo "[bench] Lanzando el Bloque A para $CLAVE..."
python "$SCRIPT" --modelos "$CLAVE" --tag "$TAG" --timeout "$TIMEOUT" "$@"
