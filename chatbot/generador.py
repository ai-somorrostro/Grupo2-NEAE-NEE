"""
generador.py · Pide la respuesta al LLM (qwen3.5:9b en Ollama)
==============================================================
Ollama es el programa del clúster que tiene los modelos cargados en la GPU.
Desde Python le hablamos con la librería `ollama`.
"""
import json
import re
 
import ollama
 
from chatbot import config
from chatbot.contexto import (CONTEXTUALIZAR, REFORMULAR, SISTEMA, construir_contexto,
                              construir_prompt)
 
 
_NO_ENCUENTRO = re.compile(r"^\s*No encuentro\b[^\n]*?[.:](\s+|$)", re.IGNORECASE)
_CITA = re.compile(r"\[(\d+|datos)\]")


def quitar_no_encuentro_inicial(texto):
    """
    El modelo a veces abre con "No encuentro esa información..." y después da pautas citadas,
    aunque el prompt se lo prohíbe: el docente lee "no hay nada" y deja de leer. Si detrás de
    esa primera frase hay citas [n] o [datos], la frase sobra y se quita. Si no hay citas
    (abstención de verdad), el texto se deja igual.
    """
    m = _NO_ENCUENTRO.match(texto)
    if not m:
        return texto
    resto = texto[m.end():].strip()
    return resto if _CITA.search(resto) else texto


def generar_respuesta(pregunta, fragmentos, datos=None, filtros=None):
    """Devuelve el texto de la respuesta escrita por el LLM a partir de los fragmentos
    (y de los conteos del índice y los filtros de la búsqueda, si el agente los ha usado)."""
    contexto = construir_contexto(fragmentos)
    mensajes = [
        {"role": "system", "content": SISTEMA},
        {"role": "user", "content": construir_prompt(pregunta, contexto, datos, filtros)},
    ]
    respuesta = ollama.chat(
        model=config.MODELO_LLM,
        messages=mensajes,
        think=False,                       # sin "pensar en voz alta": más rápido
        options={"temperature": config.TEMPERATURA, "num_ctx": config.VENTANA_LLM},
    )
    return quitar_no_encuentro_inicial(respuesta["message"]["content"].strip())
 
 
def reformular(pregunta):
    """
    Convierte la duda del profesor (a veces ambigua o con palabras coloquiales) en 3 búsquedas.
    Si el LLM falla o no devuelve un JSON válido, se busca solo con la pregunta original.
    """
    try:
        respuesta = ollama.chat(
            model=config.MODELO_LLM,
            messages=[{"role": "user", "content": REFORMULAR.format(pregunta=pregunta)}],
            think=False,
            options={"temperature": 0, "num_ctx": 2048},
        )
        texto = respuesta["message"]["content"]
        busquedas = json.loads(re.search(r"\{.*\}", texto, re.DOTALL).group(0))["busquedas"]
        return [pregunta] + [b for b in busquedas if isinstance(b, str) and b.strip()][:3]
    except Exception:
        return [pregunta]


def pregunta_completa(pregunta, historial):
    """
    Memoria de la conversación. historial = [(pregunta, respuesta), ...] de los turnos anteriores.
    Si la pregunta nueva es de seguimiento («¿y en secundaria?»), el LLM la reescribe para que
    se entienda sola; así la búsqueda sabe de qué se habla. Si falla, se usa la pregunta tal cual.
    """
    if not historial:
        return pregunta
    turnos = "\n\n".join(f"Profesor: {p}\nAsistente: {(r or '')[:600]}"
                         for p, r in historial[-3:])          # los 3 últimos turnos bastan
    try:
        respuesta = ollama.chat(
            model=config.MODELO_LLM,
            messages=[{"role": "user",
                       "content": CONTEXTUALIZAR.format(historial=turnos, pregunta=pregunta)}],
            think=False,
            options={"temperature": 0, "num_ctx": 4096},
        )
        nueva = respuesta["message"]["content"].strip().strip('"«»').strip()
        return nueva if 0 < len(nueva) <= 400 else pregunta
    except Exception:
        return pregunta


def calentar_llm():
    """Carga el modelo en Ollama para que la primera pregunta no pague el arranque."""
    ollama.chat(
        model=config.MODELO_LLM,
        messages=[{"role": "user", "content": "hola"}],
        think=False,
        options={"temperature": 0, "num_ctx": 512},
    )
 