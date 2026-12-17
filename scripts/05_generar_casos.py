"""
05_generar_casos.py · Casos de uso simulados NEAE
------------------------------------------------
Genera casos de uso de aula simulados (problema -> solución -> resultado) para cada
necesidad, usando como base chunks reales de data/clean/chunks_limpios.json.

  1. Por cada necesidad elige al azar unos chunks reales (la "base" del caso).
  2. Pide al modelo un caso realista en un JSON fijo (función generar()).
  3. Valida: campos completos, castellano y que no repita un caso ya guardado.
  4. Añade los válidos a data/casos/casos_simulados.json (no borra los anteriores).

Las necesidades con poca información reciben más casos (ver casos_objetivo()).
El modelo está aislado en generar(): para usar otro (p. ej. la API de Claude) solo hay
que añadir otro backend ahí. Los casos reales que añadan los docentes usarán el mismo
formato con origen "caso_real" y simulado false.

Este script funciona solo (escribe directamente en el JSON), pero en el flujo normal lo
usan kafka/productor_casos.py (generar_caso) y kafka/consumidor_casos.py (guardar_caso).

Uso:  python scripts/05_generar_casos.py                        (todas las necesidades)
      python scripts/05_generar_casos.py --necesidades tdah tea --n 2
      python scripts/05_generar_casos.py --listar                (solo muestra el plan)
"""
from pathlib import Path
import argparse
import csv
import datetime
import json
import os
import random
import re
import sys

RAIZ = Path(__file__).resolve().parents[1]
CHUNKS = RAIZ / "data" / "clean" / "chunks_limpios.json"
DICCIONARIO = RAIZ / "config" / "diccionario_necesidades.csv"
SALIDA = RAIZ / "data" / "casos" / "casos_simulados.json"

BACKEND = "ollama"
MODELO = "qwen3.5:9b"
# Ollama del servidor GPU, a través del túnel SSH (ver casos_uso/README.md).
# En Docker, dentro del servidor, se cambia con OLLAMA_CASOS (Ollama en el puerto 11434)
OLLAMA = os.getenv("OLLAMA_CASOS", "http://127.0.0.1:11435")
ETAPAS = {
    "infantil": "Educación Infantil (2º ciclo, 3 a 6 años)",
    "primaria": "Educación Primaria",
    "eso": "Educación Secundaria Obligatoria (ESO)",
    "bachillerato": "Bachillerato",
    "fp": "Formación Profesional",
}
CHUNKS_BASE = 4               # chunks reales que se dan al modelo como base
MAX_CARACTERES_CHUNK = 1500
UMBRAL_DUPLICADO = 0.5        # parecido (Jaccard de palabras) a partir del cual se descarta
CAMPOS = ["chunk_id", "doc_id", "origen", "simulado", "tipo_documento", "tipo_necesidad",
          "nombre_necesidad", "subtipo", "publico", "sensible", "etapa", "curso", "titulo",
          "problema", "solucion", "resultado", "fuentes", "texto", "modelo", "fecha", "fecha_hora"]
OPCIONALES = ["chunk_id", "fecha_hora"]   # los pone guardar_caso() si no vienen
EXTRAS = ["caso_id", "destino"]           # solo los traen los casos del agente: se guardan si vienen

# Formato que se le exige al modelo (Ollama lo fuerza con "format")
ESQUEMA_MODELO = {
    "type": "object",
    "properties": {
        "titulo": {"type": "string"},
        "curso": {"type": "string"},
        "problema": {
            "type": "object",
            "properties": {
                "descripcion": {"type": "string"},
                "sintomas": {"type": "array", "items": {"type": "string"}},
                "dificultades": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["descripcion", "sintomas", "dificultades"],
        },
        "solucion": {
            "type": "object",
            "properties": {
                "descripcion": {"type": "string"},
                "medidas": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["descripcion", "medidas"],
        },
        "resultado": {"type": "string"},
    },
    "required": ["titulo", "curso", "problema", "solucion", "resultado"],
}

PROMPT = """Eres orientador/a educativo/a en un centro del País Vasco. Escribe UN caso de uso \
realista y anónimo de un alumno o alumna con esta necesidad educativa:

Necesidad: {nombre} (también llamada: {sinonimos})
Etapa: {etapa}

El caso debe describir:
- el problema que observa el profesorado en el aula (síntomas concretos y dificultades),
- la solución que se aplicó (medidas y adaptaciones concretas, quién las hizo),
- el resultado después de unas semanas o meses (realista: no todo sale perfecto).

Básate en la información de estos documentos oficiales; no copies frases literales \
y no pongas nombres propios de alumnado, familias, centros ni pueblos: \
refiérete al alumno o alumna solo con las iniciales {iniciales}:

{base}

Responde SOLO con un JSON en castellano con estas claves: titulo (frase corta), \
curso (curso concreto dentro de la etapa), problema {{descripcion, sintomas[], dificultades[]}}, \
solucion {{descripcion, medidas[]}}, resultado."""


# ---------------------------------------------------------------- modelo

def generar(prompt):
    """Llama al modelo y devuelve el texto de su respuesta (un JSON)."""
    if BACKEND == "ollama":
        import ollama
        r = ollama.Client(host=OLLAMA).chat(model=MODELO, think=False, format=ESQUEMA_MODELO,
                        options={"temperature": 0.8, "num_ctx": 8192},
                        messages=[{"role": "user", "content": prompt}])
        return r["message"]["content"]
    raise ValueError(f"Backend desconocido: {BACKEND}")


# ---------------------------------------------------------------- datos

def cargar_datos():
    """Chunks limpios agrupados por necesidad y el diccionario de necesidades."""
    chunks = json.loads(CHUNKS.read_text(encoding="utf-8"))
    with open(DICCIONARIO, encoding="utf-8") as f:
        diccionario = {fila["tipo_necesidad"]: fila for fila in csv.DictReader(f)}
    por_necesidad = {}
    for c in chunks:
        por_necesidad.setdefault(c["tipo_necesidad"], []).append(c)
    return {"chunks": chunks, "diccionario": diccionario, "por_necesidad": por_necesidad}


def necesidades_a_generar(datos, elegidas=None):
    """Lista de necesidades (todas menos 'general' si no se eligen). Falla si alguna no existe."""
    necesidades = elegidas or [n for n in datos["diccionario"] if n != "general"]
    desconocidas = [n for n in necesidades if n not in datos["diccionario"]]
    if desconocidas:
        raise ValueError(f"Necesidades que no están en el diccionario: {desconocidas}")
    return necesidades


def casos_objetivo(n_chunks):
    """Más casos para las necesidades con menos información."""
    if n_chunks < 40:
        return 8
    if n_chunks < 100:
        return 5
    return 3


def elegir_base(chunks_necesidad, chunks_todos, sinonimos):
    """Chunks reales que sirven de base. Si la necesidad tiene muy pocos, se completa con
    chunks de otras necesidades que la mencionan por alguno de sus sinónimos."""
    utiles = [c for c in chunks_necesidad if len(c["texto"]) > 200] or chunks_necesidad
    base = random.sample(utiles, min(CHUNKS_BASE, len(utiles)))
    if len(base) < CHUNKS_BASE:
        patron = re.compile("|".join(re.escape(s) for s in sinonimos if len(s) > 3), re.I)
        extra = [c for c in chunks_todos if c not in base and patron.search(c["texto"])]
        base += random.sample(extra, min(CHUNKS_BASE - len(base), len(extra)))
    return base


# ---------------------------------------------------------------- validación

PALABRAS_ES = set("de la el que en y los las con por para una un se del su al es no lo más como".split())


def es_castellano(texto):
    palabras = re.findall(r"[a-záéíóúñü]+", texto.lower())
    return len(palabras) > 30 and sum(p in PALABRAS_ES for p in palabras) / len(palabras) > 0.15


def palabras(texto):
    return set(re.findall(r"[a-záéíóúñü]{4,}", texto.lower()))


def parecido(a, b):
    return len(a & b) / max(1, len(a | b))


def validar(caso):
    """Comprueba el contenido del caso. Devuelve el motivo por el que no vale, o None.
    A qwen se le piden al menos dos elementos por lista; al profesorado le basta con uno, y sus
    dificultades van junto a los síntomas (esa lista llega vacía)."""
    simulado = caso.get("simulado", True)
    try:
        p, s = caso["problema"], caso["solucion"]
        textos = [caso["titulo"], caso["curso"], caso["resultado"], p["descripcion"], s["descripcion"]]
        listas = [(p["sintomas"], 2 if simulado else 1), (s["medidas"], 2 if simulado else 1),
                  (p["dificultades"], 2 if simulado else 0)]
    except (KeyError, TypeError):
        return "faltan campos"
    if not all(isinstance(t, str) and t.strip() for t in textos):
        return "campos vacíos"
    if not all(isinstance(l, list) and len(l) >= minimo and
               all(isinstance(x, str) and x.strip() for x in l) for l, minimo in listas):
        return "listas con pocos elementos"
    return None


def lista(elementos):
    return "; ".join(e.strip().rstrip(".") for e in elementos) + "."


def a_texto(caso):
    """Texto plano del caso, para embeddings y para mostrarlo en el RAG."""
    p, s = caso["problema"], caso["solucion"]
    lineas = [
        f"Caso de uso: {caso['titulo']}",
        f"Necesidad: {caso['nombre_necesidad']}. Etapa: {ETAPAS[caso['etapa']]}. Curso: {caso['curso']}.",
        f"Problema en el aula: {p['descripcion']}",
        "Síntomas: " + lista(p["sintomas"]),
        *(["Dificultades: " + lista(p["dificultades"])] if p["dificultades"] else []),
        f"Solución aplicada: {s['descripcion']}",
        "Medidas: " + lista(s["medidas"]),
        f"Resultado: {caso['resultado']}",
    ]
    return "\n".join(lineas)


# ---------------------------------------------------------------- generar y guardar

def generar_caso(necesidad, etapa, datos):
    """Genera un caso completo (sin chunk_id). Devuelve (caso, None) o (None, motivo)."""
    fila = datos["diccionario"][necesidad]
    sinonimos = [s.strip() for s in fila["sinonimos"].split("|") if s.strip()]
    base = elegir_base(datos["por_necesidad"].get(necesidad, []), datos["chunks"],
                       sinonimos + [fila["nombre"]])
    texto_base = "\n\n".join(f"[{i + 1}] {c['texto'][:MAX_CARACTERES_CHUNK]}" for i, c in enumerate(base))
    iniciales = ".".join(random.sample("ABCDEGIJLMNOPRSTU", 2)) + "."   # si no, siempre pone «A.L.»
    prompt = PROMPT.format(nombre=fila["nombre"], sinonimos=", ".join(sinonimos),
                           etapa=ETAPAS[etapa], base=texto_base, iniciales=iniciales)
    try:
        respuesta = json.loads(generar(prompt))
    except json.JSONDecodeError as e:
        return None, f"el modelo no devolvió un JSON válido ({e})"
    motivo = validar(respuesta)
    if motivo:
        return None, motivo
    caso = {
        "chunk_id": None,                  # lo pone guardar_caso()
        "doc_id": "casos_uso",
        "origen": "caso_simulado",
        "simulado": True,
        "tipo_documento": "caso_uso",
        "tipo_necesidad": necesidad,
        "nombre_necesidad": fila["nombre"],
        "subtipo": None,   # el de los chunks base suele ser del documento (p. ej. FP), no del caso
        "publico": "docentes",
        "sensible": False,
        "etapa": etapa,
        "curso": respuesta["curso"].strip(),
        "titulo": respuesta["titulo"].strip(),
        "problema": respuesta["problema"],
        "solucion": respuesta["solucion"],
        "resultado": respuesta["resultado"].strip(),
        "fuentes": [c["chunk_id"] for c in base],
        "texto": None,
        "modelo": f"{BACKEND}:{MODELO}",
        "fecha": datetime.date.today().isoformat(),
    }
    caso["texto"] = a_texto(caso)
    if not es_castellano(caso["texto"]):
        return None, "no está en castellano"
    return caso, None


def leer_casos(ruta=SALIDA):
    return json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else []


def escribir_casos(casos, ruta=SALIDA):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(casos, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(ruta)                      # así nunca queda un JSON a medio escribir


def guardar_caso(caso, casos):
    """Comprueba el caso (venga de donde venga: modelo, web...) y lo añade a la lista `casos`
    con su chunk_id. Devuelve el motivo si no se añade, o None. No escribe el fichero."""
    faltan = [c for c in CAMPOS if c not in caso and c not in OPCIONALES]
    if faltan:
        return f"faltan campos: {faltan}"
    if caso.get("caso_id") and any(c.get("caso_id") == caso["caso_id"] for c in casos):
        return "ya se había recibido (mismo caso_id)"     # reintento del frontend
    if caso["etapa"] not in ETAPAS:
        return f"etapa desconocida: {caso['etapa']}"
    motivo = validar(caso)
    if motivo:
        return motivo
    if not es_castellano(caso["texto"]):
        return "no está en castellano"
    nuevo = palabras(caso["texto"])
    del_mismo_tipo = [c for c in casos if c["tipo_necesidad"] == caso["tipo_necesidad"]]
    if any(parecido(nuevo, palabras(c["texto"])) > UMBRAL_DUPLICADO for c in del_mismo_tipo):
        return "demasiado parecido a otro caso"
    prefijo = "caso" if caso["simulado"] else "caso-real"
    numeros = [int(c["chunk_id"].rsplit("-", 1)[1]) for c in del_mismo_tipo
               if c["chunk_id"].startswith(f"{prefijo}-{caso['tipo_necesidad']}-")]
    extras = {c: caso[c] for c in EXTRAS if caso.get(c)}
    caso = {c: caso.get(c) for c in CAMPOS} | extras   # mismo orden de campos siempre
    caso["chunk_id"] = f"{prefijo}-{caso['tipo_necesidad']}-{max(numeros, default=0) + 1:04d}"
    # Hora exacta en que se guarda: para ver en Kibana cada caso en su minuto (tiempo real)
    caso["fecha_hora"] = caso["fecha_hora"] or datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    casos.append(caso)
    return None


# ---------------------------------------------------------------- uso directo (sin Kafka)

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--necesidades", nargs="*", help="tipo_necesidad a generar (por defecto, todas)")
    ap.add_argument("--n", type=int, help="casos por necesidad (por defecto, según la cobertura)")
    ap.add_argument("--salida", type=Path, default=SALIDA)
    ap.add_argument("--semilla", type=int)
    ap.add_argument("--listar", action="store_true", help="solo muestra cuántos casos se harían")
    args = ap.parse_args()
    random.seed(args.semilla)

    datos = cargar_datos()
    try:
        necesidades = necesidades_a_generar(datos, args.necesidades)
    except ValueError as e:
        sys.exit(str(e))
    casos = leer_casos(args.salida)

    for necesidad in necesidades:
        n_chunks = len(datos["por_necesidad"].get(necesidad, []))
        objetivo = args.n or casos_objetivo(n_chunks)
        print(f"\n{necesidad}: {n_chunks} chunks -> {objetivo} casos")
        if args.listar:
            continue
        hechos, intentos = 0, 0
        while hechos < objetivo and intentos < objetivo * 3:
            intentos += 1
            ya = sum(c["tipo_necesidad"] == necesidad for c in casos)
            etapa = list(ETAPAS)[ya % len(ETAPAS)]          # se van alternando las etapas
            caso, motivo = generar_caso(necesidad, etapa, datos)
            if caso:
                motivo = guardar_caso(caso, casos)
            if motivo:
                print(f"  [{intentos}] descartado: {motivo}")
                continue
            hechos += 1
            escribir_casos(casos, args.salida)             # tras cada caso, por si se corta
            print(f"  [{intentos}] ok: {casos[-1]['chunk_id']} · {etapa} · {casos[-1]['titulo'][:70]}")
        if hechos < objetivo:
            print(f"  ¡ojo! solo {hechos} de {objetivo} casos tras {intentos} intentos")

    if not args.listar:
        print(f"\n{len(casos)} casos en {args.salida}")


if __name__ == "__main__":
    main()
