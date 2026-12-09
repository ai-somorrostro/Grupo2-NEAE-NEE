# Bloque A (Visión y OCR): guía de ejecución con Ollama

Script: `benchmark/LLM/bloque_a_vision.py`
Casos: `benchmark/LLM/casos_bloque_a.json`
Ayudante: `benchmark/LLM/bench_ollama.sh` (carga el modelo y lanza el script)

## 1. Qué hace y qué NO hace el script

`bloque_a_vision.py` es solo un **cliente**: envía imágenes a un servidor que ya está en marcha (Ollama por defecto, o un servidor compatible con OpenAI como vLLM/llama-server con `--backend openai`).

- **No descarga modelos.** Hay que hacer `ollama pull` antes.
- **No arranca el servidor ni carga el modelo en GPU.** Eso lo hace Ollama en la primera petición, y si tarda más que su límite, la petición falla.
- Guarda **un JSON por modelo**, con el nombre de la clave que pasas en `--modelos`.

## 2. Configuración de Ollama (una sola vez)

Por defecto Ollama espera 5 minutos a que un modelo cargue (`OLLAMA_LOAD_TIMEOUT`) y lo descarga 5 minutos después de la última petición (`OLLAMA_KEEP_ALIVE`). Con modelos de ~20 GB y un disco lento, la primera carga puede pasar de 5 minutos y da este error:

```
Error: 500 Internal Server Error: timed out waiting for llama-server to start
```

Ampliar ambos tiempos (Ollama corre como servicio, así que va en systemd):

```bash
sudo mkdir -p /etc/systemd/system/ollama.service.d
sudo tee /etc/systemd/system/ollama.service.d/override.conf <<'EOF'
[Service]
Environment="OLLAMA_LOAD_TIMEOUT=30m"
Environment="OLLAMA_KEEP_ALIVE=30m"
EOF
sudo systemctl daemon-reload
sudo systemctl restart ollama

# comprobar
systemctl show ollama | grep -E "LOAD_TIMEOUT|KEEP_ALIVE"
```

El `restart` descarga de memoria cualquier modelo cargado, así que hazlo antes de empezar.

## 3. Modelos y tags

Para que la comparación sea justa, todos usan la misma familia de cuantización (`UD-Q4_K_XL` de Unsloth).

| Clave (`--modelos`) | Tag de Ollama (`--tag`) |
|---|---|
| `qwen3.6-27b` | `hf.co/unsloth/Qwen3.6-27B-GGUF:UD-Q4_K_XL` |
| `qwen3.6-35b-a3b` | `hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:UD-Q4_K_XL` |
| `gemma4-31b` | `gemma4:31b` (oficial, **Q4_K_M**) o `hf.co/unsloth/gemma-4-31B-it-GGUF:UD-Q4_K_XL` |
| `gemma4-26b-a4b` | `hf.co/unsloth/gemma-4-26B-A4B-it-GGUF:UD-Q4_K_XL` |
| `mistral-small-3.2` | `hf.co/unsloth/Mistral-Small-3.2-24B-Instruct-2506-GGUF:UD-Q4_K_XL` |

Comprobar la cuantización de un modelo: `ollama show <tag>` (línea `quantization`).

Descargar todos antes de empezar (es red, no GPU, y se puede hacer mientras haces otra cosa):

```bash
ollama pull hf.co/unsloth/Qwen3.6-27B-GGUF:UD-Q4_K_XL
ollama pull hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:UD-Q4_K_XL
ollama pull gemma4:31b
ollama pull hf.co/unsloth/gemma-4-26B-A4B-it-GGUF:UD-Q4_K_XL
ollama pull hf.co/unsloth/Mistral-Small-3.2-24B-Instruct-2506-GGUF:UD-Q4_K_XL
ollama list    # confirmar que aparecen todos
```

## 4. Ejecutar un modelo: `bench_ollama.sh`

```bash
chmod +x benchmark/LLM/bench_ollama.sh      # solo la primera vez

benchmark/LLM/bench_ollama.sh qwen3.6-35b-a3b hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:UD-Q4_K_XL
```

El ayudante hace, en este orden:

1. Si el modelo **ya está cargado y caliente**, lo reutiliza (no lo descarga de GPU).
2. Si no: descarga de memoria los demás modelos, hace `ollama pull`, y lo carga y calienta con `ollama run ... --keepalive 30m "hola"`.
3. Muestra `ollama ps` y avisa si no está al `100% GPU`.
4. Lanza `bloque_a_vision.py` con `--timeout 900`.

Cualquier opción extra se pasa tal cual al script de Python:

```bash
benchmark/LLM/bench_ollama.sh gemma4-31b gemma4:31b --casos infografia_gagne
```

**Por qué calentar antes:** la primera petición a un modelo frío incluye cargar ~20 GB en GPU. Sin calentar, los primeros casos pueden dar timeout o salir a 1-2 tok/s, y el benchmark mediría la carga en lugar del modelo.

### Orden recomendado

Ejecutar **de uno en uno** y mirar la consola:

```bash
B=benchmark/LLM/bench_ollama.sh
$B qwen3.6-27b      hf.co/unsloth/Qwen3.6-27B-GGUF:UD-Q4_K_XL
$B qwen3.6-35b-a3b  hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:UD-Q4_K_XL
$B gemma4-31b       gemma4:31b
$B gemma4-26b-a4b   hf.co/unsloth/gemma-4-26B-A4B-it-GGUF:UD-Q4_K_XL
$B mistral-small-3.2 hf.co/unsloth/Mistral-Small-3.2-24B-Instruct-2506-GGUF:UD-Q4_K_XL
```

## 5. Reglas para no estropear los resultados

- **Un JSON por clave de modelo.** Repetir `--modelos X` **sobrescribe** `X.json`. Si la nueva ejecución falla (timeouts), pierdes el JSON bueno. Haz copia antes:
  ```bash
  cd benchmark/LLM/resultados/bloque_a/modelos
  cp gemma4-31b.json gemma4-31b.antes.json.bak
  ```
  La extensión `.bak` evita que entre en el informe (solo se leen los `*.json`).
- **No uses `--casos` para "arreglar" casos sueltos**: guarda un JSON con solo esos casos y pierdes el resto. Repite siempre los 8 casos.
- **Mismos parámetros para todos** (`--timeout`, `--max-tokens`) para que la comparación sea justa.
- **No lances dos benchmarks a la vez**: se pelean por la GPU y los tiempos dejan de ser comparables.
- **Si cambias `casos_bloque_a.json`** (términos clave), todos los modelos deben evaluarse con la misma versión del fichero.
- Mira la consola: un caso con `estado=error` no detiene el resto, pero cuenta como 0 % de cobertura.

## 6. Informe

Cada ejecución regenera los CSV y el HTML al terminar. Para regenerarlos sin llamar a ningún modelo:

```bash
python benchmark/LLM/bloque_a_vision.py --solo-reporte
```

Salidas en `benchmark/LLM/resultados/bloque_a/`: `resumen_bloque_a.csv`, `resumen_casos.csv`, `comparacion_bloque_a.html`. Abre el HTML desde su ubicación dentro del repo para que carguen las imágenes.

La cobertura de términos clave **no mide fidelidad ni relaciones entre elementos** (varios modelos sacan 100 % en las infografías). Revisa a mano el HTML contra las imágenes originales, buscando texto inventado (por ejemplo `Fuente: @...`), omisión de bloques y errores en sigla o escala.

## 7. Problemas frecuentes

| Síntoma | Causa probable | Qué hacer |
|---|---|---|
| `error | 0.0s` con `timed out` en los primeros casos | Modelo frío, cargándose | Calentar antes (usa `bench_ollama.sh`) y subir `OLLAMA_LOAD_TIMEOUT` |
| `500 ... timed out waiting for llama-server to start` | La carga supera `OLLAMA_LOAD_TIMEOUT` (disco lento) | Sección 2. Opcional: leer el fichero una vez para dejarlo en caché del sistema |
| Primeros casos a 1-2 tok/s y luego 30+ | Carga en frío o reparto CPU/GPU | `ollama ps` debe poner `100% GPU` |
| Todos los casos fallan al instante | Modelo no descargado o tag mal escrito | `ollama list`, revisar el tag |
| El log no se ve (`journalctl` vacío) | Falta de permisos | `sudo journalctl -u ollama -n 200 --no-pager` |
| Error sobre "thinking" en todos los casos (modelos sin razonamiento, como Mistral) | El script envía `think=False` siempre | Anota el mensaje exacto y adapta el script |
| `0.0s` en un caso con error | El tiempo no se suma si hay excepción | Es solo cosmético; el tiempo real es el del `--timeout` |

## 8. Límites de este servidor (medidos en g2-gpu, 4-dic-2026)

Valores medidos; revísalos si cambia el equipo.

- **GPU:** NVIDIA A800 de 40 GB (unos 39 GiB libres para Ollama), no 48 GB. Dos modelos de ~20 GB no caben a la vez.
- **RAM:** 32 GiB, de los que ~29 son caché de ficheros. No hay swap.
- **Disco:** lectura directa de unos 79 MB/s. Un modelo de ~22 GB tarda unos 5 minutos en cargar la primera vez, y vuelve a pasarlo cada vez que cambias de modelo (la caché no los guarda todos).
- Por eso **el juez dentro de la evaluación (`--juez-modelo`) no es práctico en Ollama aquí**: alternar el modelo evaluado y el juez fuerza recargas de ~5 minutos por cambio, y además vuelve a ejecutar el modelo evaluado y sobrescribe su JSON.

## 9. Otros backends

Con `llama-server` o vLLM (API compatible con OpenAI):

```bash
python benchmark/LLM/bloque_a_vision.py --backend openai --url http://localhost:8080/v1 \
  --modelos qwen3.6-27b --tag <nombre-del-modelo-servido>
```

En este backend el script **no desactiva el razonamiento**: hay que hacerlo en el servidor. No descarga ni arranca nada: el servidor debe estar levantado antes.
