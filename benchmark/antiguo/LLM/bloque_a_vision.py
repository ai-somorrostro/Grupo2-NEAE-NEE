"""
bloque_a_vision.py · Benchmark LLM/VLM Bloque A: Vision y OCR (DataMind / NEAE-NEE)
-----------------------------------------------------------------------------------
Evalua los candidatos multimodales propuestos en la Seccion 9.1 y 10 del documento v11
sobre las pruebas visuales reales del pipeline:
  - 5 infografias clave (data/interim/imagenes_pdf/):
      Gagne, Tannenbaum, Monks, Organigrama del Plan y Autismo en Mujeres.
  - 3 PDFs forzados a VLM por imagen (data/interim/imagenes/):
      PAS (2 pags.), CIL (4 pags.) y Altas Capacidades con Doble Excepcionalidad (1 pag.).

Motores soportados (configurable por `--backend`):
  - `ollama` (por defecto): usa el cliente oficial de Ollama (`ollama.Client`) y
    desactiva el razonamiento oculto (`think=False`) igual que `02_convertir.py`.
  - `openai` (vLLM o API `/v1` de Ollama): envia las imagenes en Base64 a
    `/v1/chat/completions` (`image_url`), ideal para servir modelos en vLLM.

Modo acumulativo ( pensado para 48 GiB de VRAM en `g2-gpu` ):
  Puedes evaluar los 5 candidatos en una sola ejecucion (`--modelos ...`) o ir
  levantando un modelo cada vez en vLLM/Ollama y ejecutando el script por modelo:
  cada ejecucion guarda `resultados/bloque_a/modelos/<modelo>.json` y reconstruye
  la tabla comparativa (`resumen_por_modelo.csv`, `resumen_casos.csv`) y el
  informe visual lado a lado (`comparacion_bloque_a.html`) incluyendo la linea
  base previa `qwen3.5:9b` leida directamente de `data/interim/`.

Uso:
  # 1. Con Ollama (un modelo o varios si caben / Ollama los descarga y rota)
  python benchmark/LLM/bloque_a_vision.py --modelos qwen3.6-27b --tag hf.co/unsloth/Qwen3.6-27B-GGUF:UD-Q4_K_XL
  python benchmark/LLM/bloque_a_vision.py --modelos gemma4-31b --tag gemma4:31b

  # 2. Con vLLM (servidor OpenAI-compatible en puerto 8000)
  python benchmark/LLM/bloque_a_vision.py --backend openai --url http://localhost:8000/v1 --modelos qwen3.6-27b --tag Qwen/Qwen3.6-27B-FP8

  # 3. Activar LLM Juez (familia distinta al evaluado, ej. Gemma 4 juzgando a Qwen)
  python benchmark/LLM/bloque_a_vision.py --modelos qwen3.6-27b --tag ... --juez-modelo gemma4:31b --juez-backend ollama

  # 4. Regenerar solo el HTML y los CSV a partir de los modelos ya evaluados
  python benchmark/LLM/bloque_a_vision.py --solo-reporte
"""

from __future__ import annotations

import argparse
import base64
import html
import importlib.util
import json
import os
import re
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import polars as pl

# ==============================================================================
# 1. RUTAS E IMPORTACION DE PROMPTS Y UTILIDADES DEL PIPELINE EXISTENTE
# ==============================================================================
DIR_LLM = Path(__file__).resolve().parent
RAIZ = DIR_LLM.parent.parent
RUTA_CASOS = DIR_LLM / "casos_bloque_a.json"
DIR_RESULTADOS = DIR_LLM / "resultados" / "bloque_a"
DIR_MODELOS_JSON = DIR_RESULTADOS / "modelos"


def _cargar_modulo_script(nombre: str, ruta: Path) -> Any:
    """Importa scripts que empiezan por numero (`02_convertir.py`, `02c_...`) sin renombrarlos."""
    spec = importlib.util.spec_from_file_location(nombre, ruta)
    if spec is None or spec.loader is None:
        raise ImportError(f"No se pudo cargar {ruta}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_mod_conv = _cargar_modulo_script("conv02", RAIZ / "scripts" / "02_convertir.py")
_mod_ext = _cargar_modulo_script("ext02c", RAIZ / "scripts" / "02c_extraer_imagenes.py")

PROMPT_VLM_PAGINA: str = _mod_conv.PROMPT_VLM
PROMPT_TRANSCRIBIR: str = _mod_ext.PROMPT_TRANSCRIBIR
PROMPT_DESCRIBIR: str = _mod_ext.PROMPT_DESCRIBIR
pct_caracteres_raros = _mod_conv.pct_caracteres_raros


# ==============================================================================
# 2. CATALOGO DE CANDIDATOS DEL DOC v11 (TEXTO + VISION)
# ==============================================================================
@dataclass(frozen=True)
class CandidatoLLM:
    """Metadatos de cada familia/modelo candidato del Bloque A."""

    clave: str
    familia: str
    nombre_visible: str
    tag_ollama_sugerido: str
    repo_gguf_unsloth: str
    mmproj_obligatorio: str


CATALOGO_CANDIDATOS: dict[str, CandidatoLLM] = {
    "qwen3.6-27b": CandidatoLLM(
        clave="qwen3.6-27b",
        familia="qwen",
        nombre_visible="Qwen3.6-27B (Denso)",
        tag_ollama_sugerido="hf.co/unsloth/Qwen3.6-27B-GGUF:UD-Q4_K_XL",
        repo_gguf_unsloth="unsloth/Qwen3.6-27B-GGUF (UD-Q4_K_XL)",
        mmproj_obligatorio="mmproj-BF16.gguf / mmproj-F16.gguf",
    ),
    "qwen3.6-35b-a3b": CandidatoLLM(
        clave="qwen3.6-35b-a3b",
        familia="qwen",
        nombre_visible="Qwen3.6-35B-A3B (MoE 3B activos)",
        tag_ollama_sugerido="hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:UD-Q4_K_XL",
        repo_gguf_unsloth="unsloth/Qwen3.6-35B-A3B-GGUF (UD-Q4_K_XL)",
        mmproj_obligatorio="mmproj-BF16.gguf",
    ),
    "gemma4-31b": CandidatoLLM(
        clave="gemma4-31b",
        familia="gemma",
        nombre_visible="Gemma 4 31B (Denso)",
        tag_ollama_sugerido="gemma4:31b",
        repo_gguf_unsloth="unsloth/gemma-4-31B-it-GGUF (UD-Q4_K_XL / Q4_K_M)",
        mmproj_obligatorio="mmproj-F16.gguf",
    ),
    "gemma4-26b-a4b": CandidatoLLM(
        clave="gemma4-26b-a4b",
        familia="gemma",
        nombre_visible="Gemma 4 26B-A4B (MoE 3.8B activos)",
        tag_ollama_sugerido="gemma4:26b",
        repo_gguf_unsloth="unsloth/gemma-4-26B-A4B-it-GGUF (UD-Q4_K_XL)",
        mmproj_obligatorio="mmproj-F16.gguf",
    ),
    "mistral-small-3.2": CandidatoLLM(
        clave="mistral-small-3.2",
        familia="mistral",
        nombre_visible="Mistral Small 3.2 24B (Denso)",
        tag_ollama_sugerido="mistral-small3.2:24b",
        repo_gguf_unsloth="unsloth/Mistral-Small-3.2-24B-Instruct-2506-GGUF (UD-Q4_K_XL / Q5_K_M)",
        mmproj_obligatorio="mmproj-BF16.gguf",
    ),
}


# ==============================================================================
# 3. LIMPIEZA DE SALIDAS Y METRICAS AUTOMATICAS
# ==============================================================================
def limpiar_respuesta_markdown(texto: str) -> str:
    """
    Elimina bloques de razonamiento `<think>...</think>` y cercas ```markdown ... ```
    para medir unicamente el Markdown final devuelto por el VLM.
    """
    sin_think = re.sub(r"<think>.*?</think>", "", texto or "", flags=re.DOTALL).strip()
    return re.sub(r"^```(?:markdown)?\s*|\s*```$", "", sin_think).strip()


def normalizar_sin_tildes(texto: str) -> str:
    """Normaliza a minusculas sin tildes para buscar terminos clave y palabras."""
    sin_tildes = "".join(
        c for c in unicodedata.normalize("NFKD", texto.lower()) if not unicodedata.combining(c)
    )
    return re.sub(r"\s+", " ", sin_tildes).strip()


def conjunto_palabras(texto: str) -> set[str]:
    """Conjunto de palabras alfanumericas normalizadas para comparar cobertura vs 9B."""
    return set(re.findall(r"[a-z0-9ñ]+", normalizar_sin_tildes(texto)))


def medir_salida_vlm(
    texto: str,
    terminos_clave: list[str],
    baseline_texto: str | None = None,
) -> dict[str, Any]:
    """
    Calcula metricas objetivas de fidelidad estructural y cobertura lexica:
      - `palabras`, `titulos_md`, `items_lista`, `pct_raros` (calidad OCR/Markdown).
      - `cobertura_clave`: fraccion de `terminos_clave` esperados presentes en la salida.
      - `terminos_faltantes`: lista exacta de terminos esperados que no aparecieron.
      - `jaccard_vs_9b`: similitud lexica respecto al baseline previo `qwen3.5:9b`.
    """
    lineas = texto.splitlines()
    titulos_md = sum(1 for ln in lineas if re.match(r"^\s*#{1,4}\s+\S", ln))
    items_lista = sum(1 for ln in lineas if re.match(r"^\s*[-*]\s+\S", ln))
    raros = float(pct_caracteres_raros(texto))

    texto_norm = normalizar_sin_tildes(texto)
    faltantes = [t for t in terminos_clave if normalizar_sin_tildes(t) not in texto_norm]
    cobertura = (
        round((len(terminos_clave) - len(faltantes)) / len(terminos_clave), 4)
        if terminos_clave
        else 1.0
    )

    jaccard_9b: float | None = None
    if baseline_texto:
        p_out = conjunto_palabras(texto)
        p_base = conjunto_palabras(baseline_texto)
        union = p_out | p_base
        jaccard_9b = round(len(p_out & p_base) / len(union), 4) if union else 1.0

    return {
        "palabras": len(texto.split()),
        "titulos_md": titulos_md,
        "items_lista": items_lista,
        "pct_raros": raros,
        "cobertura_clave": cobertura,
        "terminos_faltantes": faltantes,
        "jaccard_vs_9b": jaccard_9b,
    }


def construir_prompt_caso(caso: dict[str, Any]) -> str:
    """
    Selecciona exactamente el mismo prompt del pipeline de preparacion de datos:
      - `descripcion`        -> PROMPT_DESCRIBIR (esquemas, diagramas, organigramas)
      - `transcripcion`      -> PROMPT_TRANSCRIBIR (infografia con texto extraido)
      - `transcripcion_pagina` -> PROMPT_VLM_PAGINA (pagina completa de PDF forzado a VLM)
    """
    modo = caso["modo_prompt"]
    if modo == "descripcion":
        return PROMPT_DESCRIBIR.format(documento=caso["documento"], pagina=caso["pagina"])
    if modo == "transcripcion":
        return PROMPT_TRANSCRIBIR.format(documento=caso["documento"], pagina=caso["pagina"])
    if modo == "transcripcion_pagina":
        return PROMPT_VLM_PAGINA
    raise ValueError(f"modo_prompt desconocido: {modo}")


# ==============================================================================
# 4. CLIENTES DE INFERENCIA VISION (OLLAMA NATIVO vs OPENAI/vLLM)
# ==============================================================================
def imagen_a_data_url(ruta_imagen: Path) -> str:
    """Codifica una imagen PNG/JPG en Base64 para APIs OpenAI-compatible (vLLM / Ollama /v1)."""
    ext = ruta_imagen.suffix.lstrip(".").lower() or "png"
    b64 = base64.b64encode(ruta_imagen.read_bytes()).decode("ascii")
    return f"data:image/{ext};base64,{b64}"


def llamar_vlm_ollama(
    host_url: str,
    modelo_tag: str,
    ruta_imagen: Path,
    prompt: str,
    max_tokens: int,
    timeout_s: float,
) -> tuple[str, float, int | None]:
    """
    Invoca Ollama via cliente oficial (`ollama.Client`) con `temperature=0` y
    `think=False`. Devuelve `(texto_limpio, segundos, tokens_salida)`.
    """
    import ollama

    cliente = ollama.Client(host=host_url, timeout=timeout_s)
    argumentos: dict[str, Any] = {
        "model": modelo_tag,
        "messages": [{"role": "user", "content": prompt, "images": [str(ruta_imagen)]}],
        "options": {"temperature": 0, "num_predict": max_tokens},
    }
    t0 = time.perf_counter()
    try:
        resp = cliente.chat(**argumentos, think=False)
    except TypeError:
        # Clientes antiguos de ollama-python no aceptan el kwarg `think`
        resp = cliente.chat(**argumentos)
    seg = time.perf_counter() - t0

    contenido = resp["message"]["content"]
    tokens_salida = resp.get("eval_count")
    return limpiar_respuesta_markdown(contenido), seg, int(tokens_salida) if tokens_salida else None


def llamar_vlm_openai(
    url_base: str,
    api_key: str,
    modelo_tag: str,
    ruta_imagen: Path | None,
    prompt: str,
    max_tokens: int,
    timeout_s: float,
) -> tuple[str, float, int | None]:
    """
    Invoca un endpoint OpenAI-compatible (`/v1/chat/completions`), valido tanto para
    **vLLM** como para **Ollama `/v1`**. Si `ruta_imagen` es None, envia solo texto
    (util para el LLM Juez cuando opera en modo solo texto).
    """
    endpoint = url_base.rstrip("/") + "/chat/completions"
    if ruta_imagen is not None:
        contenido_usuario: Any = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": imagen_a_data_url(ruta_imagen)}},
        ]
    else:
        contenido_usuario = prompt

    payload = {
        "model": modelo_tag,
        "messages": [{"role": "user", "content": contenido_usuario}],
        "temperature": 0.0,
        "max_tokens": max_tokens,
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    t0 = time.perf_counter()
    with httpx.Client(timeout=timeout_s) as client:
        r = client.post(endpoint, json=payload, headers=headers)
        r.raise_for_status()
        data = r.json()
    seg = time.perf_counter() - t0

    contenido = data["choices"][0]["message"]["content"]
    usage = data.get("usage") or {}
    tokens_salida = usage.get("completion_tokens")
    return limpiar_respuesta_markdown(contenido), seg, int(tokens_salida) if tokens_salida else None


def ejecutar_vlm_sobre_imagen(
    backend: str,
    url_base: str,
    api_key: str,
    modelo_tag: str,
    ruta_imagen: Path | None,
    prompt: str,
    max_tokens: int,
    timeout_s: float,
) -> tuple[str, float, int | None]:
    """Despacha la peticion al backend elegido (`ollama` u `openai`)."""
    if backend == "ollama":
        if ruta_imagen is not None:
            return llamar_vlm_ollama(url_base, modelo_tag, ruta_imagen, prompt, max_tokens, timeout_s)
        # Llamada solo texto en Ollama (para LLM Juez sin imagen)
        import ollama

        cliente = ollama.Client(host=url_base, timeout=timeout_s)
        t0 = time.perf_counter()
        try:
            resp = cliente.chat(
                model=modelo_tag,
                messages=[{"role": "user", "content": prompt}],
                options={"temperature": 0, "num_predict": max_tokens},
                think=False,
            )
        except TypeError:
            resp = cliente.chat(
                model=modelo_tag,
                messages=[{"role": "user", "content": prompt}],
                options={"temperature": 0, "num_predict": max_tokens},
            )
        seg = time.perf_counter() - t0
        tok = resp.get("eval_count")
        return limpiar_respuesta_markdown(resp["message"]["content"]), seg, int(tok) if tok else None

    if backend == "openai":
        return llamar_vlm_openai(
            url_base, api_key, modelo_tag, ruta_imagen, prompt, max_tokens, timeout_s
        )
    raise ValueError(f"Backend no soportado: {backend}")


# ==============================================================================
# 5. LLM JUEZ OPCIONAL (EVALUACION DE CALIDAD MULTIMODAL / ESTRUCTURAL)
# ==============================================================================
PROMPT_JUEZ = """Eres un evaluador tecnico riguroso de sistemas OCR y comprension visual de diagramas educativos (NEAE/NEE).
Evalua la salida generada por un modelo candidato para el caso: "{titulo}" ({documento}, pag. {pagina}).

Aspectos criticos a vigilar en este caso:
{aspectos_a_vigilar}

Terminos clave esperados: {terminos_clave}

Salida de referencia previa (qwen3.5:9b, puede contener algun fallo menor):
---
{baseline}
---

Salida del modelo candidato a evaluar:
---
{salida_candidato}
---

Responde UNICAMENTE con un objeto JSON valido con estas claves exactas:
{{
  "fidelidad_literal": <entero 1 a 5>,
  "estructura_relaciones": <entero 1 a 5>,
  "calidad_espanol": <entero 1 a 5>,
  "errores_detectados": "<resumen breve de omisiones, erratas o alucinaciones; o 'ninguno'>",
  "veredicto": "<apto | mejorable | deficiente>"
}}"""


def juzgar_caso(
    caso: dict[str, Any],
    salida_candidato: str,
    baseline_texto: str,
    juez_backend: str,
    juez_url: str,
    juez_api_key: str,
    juez_modelo: str,
    juez_con_imagen: bool,
    timeout_s: float,
) -> dict[str, Any]:
    """
    Pide a un LLM juez (idealmente de una familia distinta al evaluado) una puntuacion
    en formato JSON sobre fidelidad literal, estructura/flechas y calidad en español.
    """
    prompt = PROMPT_JUEZ.format(
        titulo=caso["titulo"],
        documento=caso["documento"],
        pagina=caso["pagina"],
        aspectos_a_vigilar=caso["aspectos_a_vigilar"],
        terminos_clave=", ".join(caso["terminos_clave"]),
        baseline=baseline_texto or "(sin baseline)",
        salida_candidato=salida_candidato,
    )
    ruta_img = (RAIZ / caso["imagenes"][0]) if (juez_con_imagen and len(caso["imagenes"]) == 1) else None
    texto_resp, _, _ = ejecutar_vlm_sobre_imagen(
        backend=juez_backend,
        url_base=juez_url,
        api_key=juez_api_key,
        modelo_tag=juez_modelo,
        ruta_imagen=ruta_img,
        prompt=prompt,
        max_tokens=512,
        timeout_s=timeout_s,
    )
    # Extraer el primer bloque JSON valido de la respuesta
    m = re.search(r"\{.*\}", texto_resp, flags=re.DOTALL)
    if not m:
        return {"error_juez": f"Respuesta no JSON: {texto_resp[:160]}"}
    try:
        datos = json.loads(m.group(0))
        f1 = float(datos.get("fidelidad_literal", 0))
        f2 = float(datos.get("estructura_relaciones", 0))
        f3 = float(datos.get("calidad_espanol", 0))
        datos["media_juez"] = round((f1 + f2 + f3) / 3.0, 2)
        return datos
    except Exception as exc:
        return {"error_juez": f"JSON invalido ({exc}): {texto_resp[:160]}"}


# ==============================================================================
# 6. CARGA DEL BASELINE (qwen3.5:9b) Y EVALUACION POR MODELO
# ==============================================================================
def cargar_baselines(casos: list[dict[str, Any]]) -> dict[str, str]:
    """Lee de `data/interim/` los `.md` ya generados por `qwen3.5:9b`."""
    baselines: dict[str, str] = {}
    for caso in casos:
        ruta_md = RAIZ / caso["baseline_md"]
        baselines[caso["id"]] = ruta_md.read_text(encoding="utf-8") if ruta_md.exists() else ""
    return baselines


def construir_registro_baseline_9b(
    casos: list[dict[str, Any]], baselines: dict[str, str]
) -> dict[str, Any]:
    """Construye una entrada comparable para `qwen3.5:9b` usando sus ficheros ya existentes."""
    resultados_casos: list[dict[str, Any]] = []
    for caso in casos:
        texto = baselines[caso["id"]]
        metricas = medir_salida_vlm(texto, caso["terminos_clave"], baseline_texto=texto)
        resultados_casos.append(
            {
                "caso_id": caso["id"],
                "bloque": caso["bloque"],
                "titulo": caso["titulo"],
                "n_imagenes": len(caso["imagenes"]),
                "segundos_total": None,
                "tokens_salida": None,
                "tokens_por_s": None,
                "estado": "ok" if texto else "sin_baseline",
                "error": None,
                "texto": texto,
                "juez": None,
                **metricas,
            }
        )
    return {
        "modelo_clave": "qwen3.5-9b-baseline",
        "modelo_nombre": "Qwen3.5:9b (Baseline 02/02c)",
        "familia": "qwen",
        "backend": "baseline_archivo",
        "tag_usado": "qwen3.5:9b",
        "casos": resultados_casos,
    }


def evaluar_modelo(
    clave_modelo: str,
    tag_modelo: str,
    backend: str,
    url_base: str,
    api_key: str,
    casos: list[dict[str, Any]],
    baselines: dict[str, str],
    max_tokens: int,
    timeout_s: float,
    args_juez: argparse.Namespace,
) -> dict[str, Any]:
    """
    Ejecuta un candidato del Bloque A sobre las 12 imagenes (8 casos) y mide
    latencia, tokens/s, cobertura de terminos clave, % caracteres raros y juez opcional.
    """
    info_cat = CATALOGO_CANDIDATOS.get(clave_modelo)
    nombre_visible = info_cat.nombre_visible if info_cat else clave_modelo
    familia = info_cat.familia if info_cat else "desconocida"

    print(f"\n=== Evaluando {nombre_visible} [{backend} -> {tag_modelo}] ===")
    resultados_casos: list[dict[str, Any]] = []

    for idx, caso in enumerate(casos, start=1):
        prompt = construir_prompt_caso(caso)
        partes_texto: list[str] = []
        seg_total = 0.0
        tok_total = 0
        tiene_tokens = False
        error_caso: str | None = None

        print(f"  [{idx}/{len(casos)}] {caso['id']} ({len(caso['imagenes'])} img)...", end=" ", flush=True)
        for rel_img in caso["imagenes"]:
            ruta_img = RAIZ / rel_img
            if not ruta_img.exists():
                error_caso = f"Falta imagen: {ruta_img}"
                break
            try:
                txt, seg, n_tok = ejecutar_vlm_sobre_imagen(
                    backend=backend,
                    url_base=url_base,
                    api_key=api_key,
                    modelo_tag=tag_modelo,
                    ruta_imagen=ruta_img,
                    prompt=prompt,
                    max_tokens=max_tokens,
                    timeout_s=timeout_s,
                )
                partes_texto.append(txt)
                seg_total += seg
                if n_tok is not None:
                    tok_total += n_tok
                    tiene_tokens = True
            except Exception as exc:
                error_caso = str(exc)[:300]
                break

        texto_final = "\n\n".join(partes_texto)
        tok_s = round(tok_total / seg_total, 2) if (tiene_tokens and seg_total > 0) else None
        metricas = medir_salida_vlm(
            texto_final, caso["terminos_clave"], baseline_texto=baselines.get(caso["id"])
        )

        res_juez: dict[str, Any] | None = None
        if args_juez.juez_modelo and not error_caso and texto_final:
            res_juez = juzgar_caso(
                caso=caso,
                salida_candidato=texto_final,
                baseline_texto=baselines.get(caso["id"], ""),
                juez_backend=args_juez.juez_backend,
                juez_url=args_juez.juez_url,
                juez_api_key=args_juez.juez_api_key,
                juez_modelo=args_juez.juez_modelo,
                juez_con_imagen=args_juez.juez_con_imagen,
                timeout_s=timeout_s,
            )

        estado = "error" if error_caso else "ok"
        print(
            f"{estado} | {seg_total:.1f}s | {metricas['palabras']} pal | "
            f"cob={metricas['cobertura_clave']:.0%}"
            + (f" | {tok_s} tok/s" if tok_s else "")
        )
        if error_caso:
            print(f"       ERROR: {error_caso}")

        resultados_casos.append(
            {
                "caso_id": caso["id"],
                "bloque": caso["bloque"],
                "titulo": caso["titulo"],
                "n_imagenes": len(caso["imagenes"]),
                "segundos_total": round(seg_total, 2),
                "tokens_salida": tok_total if tiene_tokens else None,
                "tokens_por_s": tok_s,
                "estado": estado,
                "error": error_caso,
                "texto": texto_final,
                "juez": res_juez,
                **metricas,
            }
        )

    return {
        "modelo_clave": clave_modelo,
        "modelo_nombre": nombre_visible,
        "familia": familia,
        "backend": backend,
        "tag_usado": tag_modelo,
        "casos": resultados_casos,
    }


# ==============================================================================
# 7. CONSOLIDACION CSV Y GENERACION DEL INFORME HTML LADO A LADO
# ==============================================================================
def ruta_relativa_desde_html(ruta_desde_raiz: str) -> str:
    """Convierte una ruta del repo (`data/interim/...`) en relativa al HTML para que cargue en navegador."""
    abs_img = (RAIZ / ruta_desde_raiz).resolve()
    return os.path.relpath(abs_img, start=DIR_RESULTADOS.resolve()).replace("\\", "/")


def generar_reportes(casos: list[dict[str, Any]], incluir_baseline_9b: bool) -> None:
    """
    Lee todos los JSON guardados en `resultados/bloque_a/modelos/`, genera las
    tablas CSV comparativas y construye `comparacion_bloque_a.html`.
    """
    DIR_RESULTADOS.mkdir(parents=True, exist_ok=True)
    DIR_MODELOS_JSON.mkdir(parents=True, exist_ok=True)

    registros_modelos: list[dict[str, Any]] = []
    if incluir_baseline_9b:
        baselines = cargar_baselines(casos)
        registros_modelos.append(construir_registro_baseline_9b(casos, baselines))

    for ruta_json in sorted(DIR_MODELOS_JSON.glob("*.json")):
        with open(ruta_json, encoding="utf-8") as f:
            registros_modelos.append(json.load(f))

    if not registros_modelos:
        print("[Aviso] No hay resultados de modelos todavia para generar reportes.")
        return

    # 1) Tabla detallada caso x modelo
    filas_casos: list[dict[str, Any]] = []
    for reg in registros_modelos:
        for c in reg["casos"]:
            juez = c.get("juez") or {}
            filas_casos.append(
                {
                    "modelo": reg["modelo_clave"],
                    "tag": reg["tag_usado"],
                    "backend": reg["backend"],
                    "caso_id": c["caso_id"],
                    "bloque": c["bloque"],
                    "n_imagenes": c["n_imagenes"],
                    "estado": c["estado"],
                    "palabras": c["palabras"],
                    "titulos_md": c["titulos_md"],
                    "items_lista": c["items_lista"],
                    "pct_raros": c["pct_raros"],
                    "cobertura_clave": c["cobertura_clave"],
                    "terminos_faltantes": "; ".join(c["terminos_faltantes"]),
                    "jaccard_vs_9b": c["jaccard_vs_9b"],
                    "segundos_total": c["segundos_total"],
                    "tokens_por_s": c["tokens_por_s"],
                    "juez_media": juez.get("media_juez"),
                    "juez_veredicto": juez.get("veredicto"),
                    "error": c["error"],
                }
            )

    df_casos = pl.DataFrame(filas_casos, infer_schema_length=None)
    ruta_casos_csv = DIR_RESULTADOS / "resumen_casos.csv"
    df_casos.write_csv(ruta_casos_csv)

    # 2) Tabla agregada por modelo (separando cobertura en infografias vs OCR forzado)
    df_resumen = (
        df_casos.group_by(["modelo", "tag", "backend"], maintain_order=True)
        .agg(
            pl.len().alias("casos"),
            (pl.col("estado") == "error").sum().alias("errores"),
            pl.col("cobertura_clave").cast(pl.Float64).mean().round(4).alias("cobertura_global"),
            pl.col("cobertura_clave")
            .filter(pl.col("bloque") == "infografias_clave")
            .cast(pl.Float64)
            .mean()
            .round(4)
            .alias("cob_infografias"),
            pl.col("cobertura_clave")
            .filter(pl.col("bloque") == "ocr_forzado_vlm")
            .cast(pl.Float64)
            .mean()
            .round(4)
            .alias("cob_ocr_forzado"),
            pl.col("pct_raros").cast(pl.Float64).mean().round(2).alias("pct_raros_medio"),
            pl.col("palabras").cast(pl.Float64).mean().round(1).alias("palabras_medias"),
            pl.col("segundos_total").cast(pl.Float64).drop_nulls().sum().round(1).alias("tiempo_total_s"),
            pl.col("tokens_por_s").cast(pl.Float64).drop_nulls().mean().round(2).alias("tok_s_medio"),
            pl.col("juez_media").cast(pl.Float64).drop_nulls().mean().round(2).alias("juez_media"),
        )
        .sort("cobertura_global", descending=True)
    )
    ruta_resumen_csv = DIR_RESULTADOS / "resumen_bloque_a.csv"
    df_resumen.write_csv(ruta_resumen_csv)

    # 3) Informe HTML lado a lado: Imagen | Baseline 9B | Candidatos evaluados
    mapa_por_modelo = {
        reg["modelo_clave"]: {c["caso_id"]: c for c in reg["casos"]} for reg in registros_modelos
    }
    claves_ordenadas = [reg["modelo_clave"] for reg in registros_modelos]

    bloques_html: list[str] = []
    for caso in casos:
        imgs_html = "".join(
            f'<div class="img-box"><div class="img-cap">{html.escape(Path(p).name)}</div>'
            f'<img src="{html.escape(ruta_relativa_desde_html(p))}" loading="lazy"></div>'
            for p in caso["imagenes"]
        )
        cols_modelos: list[str] = []
        for clave in claves_ordenadas:
            c = mapa_por_modelo.get(clave, {}).get(caso["id"])
            if not c:
                cols_modelos.append(f'<div class="col"><h3>{html.escape(clave)}</h3><p>Sin datos</p></div>')
                continue
            falt = ", ".join(c["terminos_faltantes"]) if c["terminos_faltantes"] else "ninguno"
            vel = f" · {c['segundos_total']}s" if c["segundos_total"] is not None else ""
            toks = f" · {c['tokens_por_s']} tok/s" if c["tokens_por_s"] is not None else ""
            juez = c.get("juez") or {}
            juez_html = (
                f"<div class='meta'><b>Juez:</b> {juez.get('media_juez')}/5 "
                f"({html.escape(str(juez.get('veredicto', '')))}) — "
                f"{html.escape(str(juez.get('errores_detectados', '')))}</div>"
                if juez.get("media_juez") is not None
                else ""
            )
            cols_modelos.append(
                f"""<div class="col">
                  <h3>{html.escape(clave)}</h3>
                  <div class="meta">Cob: <b>{c['cobertura_clave']:.0%}</b> · Pal: {c['palabras']} · Tit: {c['titulos_md']} · Raros: {c['pct_raros']}%{vel}{toks}</div>
                  <div class="meta">Faltantes: <i>{html.escape(falt)}</i></div>
                  {juez_html}
                  <pre>{html.escape(c['texto'] or c.get('error') or '')}</pre>
                </div>"""
            )

        bloques_html.append(
            f"""<section class="caso">
              <h2>{html.escape(caso['titulo'])} <span class="badge">{html.escape(caso['bloque'])}</span></h2>
              <p class="doc">{html.escape(caso['documento'])} (pag. {html.escape(str(caso['pagina']))}) · Vigilar: {html.escape(caso['aspectos_a_vigilar'])}</p>
              <div class="grid" style="grid-template-columns: 360px repeat({len(claves_ordenadas)}, minmax(300px, 1fr));">
                <div class="col imgs">{imgs_html}</div>
                {''.join(cols_modelos)}
              </div>
            </section>"""
        )

    ruta_html = DIR_RESULTADOS / "comparacion_bloque_a.html"
    ruta_html.write_text(
        f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <title>Bloque A · Benchmark Vision y OCR (DataMind)</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; margin: 24px; color: #1f2328; background: #fafafa; }}
    h1 {{ margin-bottom: 6px; }}
    .caso {{ background: #fff; border: 1px solid #e1e4e8; border-radius: 8px; padding: 16px; margin-bottom: 28px; }}
    .badge {{ font-size: 12px; background: #ddf4ff; color: #0969da; padding: 2px 8px; border-radius: 12px; vertical-align: middle; }}
    .doc {{ font-size: 13px; color: #57606a; margin-top: 4px; }}
    .grid {{ display: grid; gap: 14px; overflow-x: auto; align-items: start; }}
    .col {{ border: 1px solid #eaeef2; border-radius: 6px; padding: 10px; background: #fcfcfd; }}
    .col h3 {{ margin: 0 0 6px 0; font-size: 14px; }}
    .meta {{ font-size: 12px; color: #57606a; margin-bottom: 6px; }}
    .img-box {{ margin-bottom: 10px; }}
    .img-cap {{ font-size: 11px; color: #57606a; margin-bottom: 4px; }}
    .imgs img {{ width: 100%; border: 1px solid #d0d7de; border-radius: 4px; }}
    pre {{ white-space: pre-wrap; font-size: 12px; line-height: 1.45; background: #f6f8fa; padding: 10px; border-radius: 4px; max-height: 540px; overflow: auto; margin: 6px 0 0 0; }}
  </style>
</head>
<body>
  <h1>Benchmark LLM/VLM · Bloque A (Visión y OCR)</h1>
  <p>8 casos (12 imágenes): 5 infografías clave + 3 PDFs forzados a VLM. Comparativa lado a lado frente a <code>qwen3.5:9b</code>.</p>
  {''.join(bloques_html)}
</body>
</html>""",
        encoding="utf-8",
    )

    print("\n================ RESUMEN BLOQUE A (VISION Y OCR) ================")
    print(df_resumen)
    print(
        f"\nArchivos guardados:\n  - {ruta_resumen_csv}\n  - {ruta_casos_csv}\n  - {ruta_html}"
    )


# ==============================================================================
# 8. CLI Y ORQUESTACION PRINCIPAL
# ==============================================================================
def resolver_mapa_tags(args: argparse.Namespace) -> dict[str, str]:
    """Combina tags por defecto, fichero `--mapa-modelos` y flags `--tag` / `--tags`."""
    mapa = {k: v.tag_ollama_sugerido for k, v in CATALOGO_CANDIDATOS.items()}
    if args.mapa_modelos:
        with open(args.mapa_modelos, encoding="utf-8") as f:
            mapa.update(json.load(f))
    for item in args.tags:
        if "=" not in item:
            raise ValueError(f"Formato invalido en --tags '{item}', usa clave=nombre_modelo")
        k, v = item.split("=", 1)
        mapa[k.strip()] = v.strip()
    if args.tag and len(args.modelos) == 1:
        mapa[args.modelos[0]] = args.tag
    elif args.tag and len(args.modelos) > 1:
        raise ValueError("Usa `--tag` solo con un unico modelo; para varios usa `--tags clave=tag`.")
    return mapa


def parsear_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Bloque A del benchmark de LLM/VLM: Vision y OCR en Ollama o vLLM."
    )
    parser.add_argument(
        "--modelos",
        nargs="+",
        default=[],
        help=(
            "Claves del catalogo a evaluar (qwen3.6-27b, qwen3.6-35b-a3b, gemma4-31b, "
            "gemma4-26b-a4b, mistral-small-3.2, o 'todos') o un nombre libre."
        ),
    )
    parser.add_argument(
        "--backend",
        default="ollama",
        choices=["ollama", "openai"],
        help="Motor de inferencia: 'ollama' (cliente nativo) u 'openai' (vLLM / API v1).",
    )
    parser.add_argument(
        "--url",
        default="",
        help="URL del servidor (def: http://localhost:11434 para ollama, http://localhost:8000/v1 para openai).",
    )
    parser.add_argument("--api-key", default="EMPTY", help="API key para endpoints OpenAI/vLLM.")
    parser.add_argument(
        "--tag",
        default="",
        help="Nombre/etiqueta exacta del modelo en Ollama o vLLM cuando evaluas un solo modelo.",
    )
    parser.add_argument(
        "--tags",
        nargs="+",
        default=[],
        help="Pares clave=tag_servidor para mapear varios modelos en una sola llamada.",
    )
    parser.add_argument(
        "--mapa-modelos",
        type=Path,
        default=None,
        help="JSON opcional {clave_catalogo: tag_servidor}.",
    )
    parser.add_argument("--casos", nargs="+", default=[], help="Filtrar solo ciertos caso_id.")
    parser.add_argument("--max-tokens", type=int, default=2048, help="Max tokens de salida (def: 2048).")
    parser.add_argument("--timeout", type=float, default=240.0, help="Timeout por peticion en s (def: 240).")
    parser.add_argument(
        "--sin-baseline-9b",
        action="store_true",
        help="No incluir la columna de referencia qwen3.5:9b en los reportes.",
    )
    parser.add_argument(
        "--solo-reporte",
        action="store_true",
        help="Regenera resumen_bloque_a.csv y comparacion_bloque_a.html sin llamar a ningun modelo.",
    )
    # Opciones del LLM Juez
    parser.add_argument("--juez-modelo", default="", help="Tag del LLM juez (vacio = desactivado).")
    parser.add_argument("--juez-backend", default="ollama", choices=["ollama", "openai"])
    parser.add_argument("--juez-url", default="http://localhost:11434")
    parser.add_argument("--juez-api-key", default="EMPTY")
    parser.add_argument(
        "--juez-con-imagen",
        action="store_true",
        help="Si el juez es multimodal, le envia tambien la imagen en casos de 1 pagina.",
    )
    return parser.parse_args()


def main() -> None:
    args = parsear_args()
    with open(RUTA_CASOS, encoding="utf-8") as f:
        casos = json.load(f)["casos"]
    if args.casos:
        casos = [c for c in casos if c["id"] in set(args.casos)]
        if not casos:
            raise ValueError("Ningun caso coincide con `--casos`.")

    baselines = cargar_baselines(casos)

    if args.solo_reporte:
        generar_reportes(casos, incluir_baseline_9b=not args.sin_baseline_9b)
        return

    if not args.modelos:
        raise ValueError(
            "Indica al menos un modelo con `--modelos` (ej. `--modelos qwen3.6-27b` o `--modelos todos`) "
            "o usa `--solo-reporte`."
        )

    modelos_elegidos = (
        list(CATALOGO_CANDIDATOS.keys())
        if "todos" in args.modelos
        else list(dict.fromkeys(args.modelos))
    )
    url_base = args.url or (
        "http://localhost:11434" if args.backend == "ollama" else "http://localhost:8000/v1"
    )
    mapa_tags = resolver_mapa_tags(args)

    DIR_MODELOS_JSON.mkdir(parents=True, exist_ok=True)
    for clave in modelos_elegidos:
        tag_modelo = mapa_tags.get(clave, clave)
        if args.juez_modelo:
            fam_cand = CATALOGO_CANDIDATOS[clave].familia if clave in CATALOGO_CANDIDATOS else ""
            if fam_cand and fam_cand in args.juez_modelo.lower():
                print(
                    f"[Aviso doc v11] El juez '{args.juez_modelo}' parece de la misma familia "
                    f"({fam_cand}) que '{clave}'. Se recomienda usar otra familia distinta."
                )

        resultado = evaluar_modelo(
            clave_modelo=clave,
            tag_modelo=tag_modelo,
            backend=args.backend,
            url_base=url_base,
            api_key=args.api_key,
            casos=casos,
            baselines=baselines,
            max_tokens=args.max_tokens,
            timeout_s=args.timeout,
            args_juez=args,
        )
        nombre_archivo = re.sub(r"[^A-Za-z0-9._-]+", "_", clave) + ".json"
        ruta_modelo = DIR_MODELOS_JSON / nombre_archivo
        with open(ruta_modelo, "w", encoding="utf-8") as f:
            json.dump(resultado, f, ensure_ascii=False, indent=2)
        print(f"[Guardado] {ruta_modelo}")

    generar_reportes(casos, incluir_baseline_9b=not args.sin_baseline_9b)


if __name__ == "__main__":
    main()
