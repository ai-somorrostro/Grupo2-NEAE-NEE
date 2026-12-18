"""
fuentes.py · Fecha y tipo de cada guía citada (explicabilidad)
==============================================================
Lee config/fechas_documentos.csv (lo genera scripts/07_fechas_documentos.py) y añade a cada
fragmento la fecha de su documento, en texto para el docente:

    «2013 · creación del PDF» y aviso de que puede estar desactualizada si tiene más de
    AÑOS_AVISO años (la normativa educativa cambia: decreto de inclusión de 2023, etc.).

Así el docente ve de cuándo es la pauta y el LLM también la recibe en el contexto
(chatbot/contexto.py), para que pueda advertirlo.
"""
import csv
from datetime import date
from functools import lru_cache
from pathlib import Path

RUTA = Path(__file__).resolve().parent.parent / "config" / "fechas_documentos.csv"
AÑOS_AVISO = 6
MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
         "septiembre", "octubre", "noviembre", "diciembre")


@lru_cache(maxsize=1)
def _tabla():
    try:
        with open(RUTA, encoding="utf-8") as f:
            return {fila["doc_id"]: fila for fila in csv.DictReader(f)}
    except OSError:
        return {}


def _bonita(fecha):
    """'2019-04' -> 'abril de 2019'; '2026-12-02' -> '2 de diciembre de 2026'."""
    partes = fecha.split("-")
    if len(partes) == 3:
        return f"{int(partes[2])} de {MESES[int(partes[1]) - 1]} de {partes[0]}"
    if len(partes) == 2:
        return f"{MESES[int(partes[1]) - 1]} de {partes[0]}"
    return partes[0]


def fecha_documento(doc_id, hoy=None):
    """{'fecha', 'texto', 'tipo', 'antigua'} del documento, o None si no hay fecha."""
    fila = _tabla().get(doc_id or "")
    if not fila or not fila.get("fecha"):
        return None
    hoy = hoy or date.today()
    año = int(fila["fecha"][:4])
    web = fila["tipo_fecha"].startswith("consulta")
    texto = (f"consultada el {_bonita(fila['fecha'])}" if web
             else f"{_bonita(fila['fecha'])}")
    if fila.get("fecha_modificacion"):
        texto += f" (modificado en {_bonita(fila['fecha_modificacion'])})"
    reciente = fila.get("fecha_modificacion") or fila["fecha"]
    return {"fecha": fila["fecha"], "texto": texto, "tipo": fila["tipo_fecha"],
            "antigua": not web and hoy.year - int(reciente[:4]) > AÑOS_AVISO,
            "año": año}


def con_fechas(fragmentos):
    """Añade la clave 'fecha' a cada fragmento (sin tocar los demás campos)."""
    for f in fragmentos or []:
        doc_id = f.get("doc_id") or (f.get("chunk_id") or "").split("-")[0]
        f["fecha"] = fecha_documento(doc_id)
    return fragmentos
