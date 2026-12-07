"""
3_vision.py · ¿Qué modelo de visión describe mejor las infografías y páginas escaneadas?
=======================================================================================

En el pipeline (scripts 02 y 02c), un modelo de visión convierte en texto las
imágenes de los PDFs: infografías, esquemas y páginas que el OCR no lee bien.
Este script compara varios modelos haciendo EXACTAMENTE lo mismo que el pipeline
(mismos prompts) sobre 8 casos difíciles (datos/casos_vision.json).

Qué hace:
  1. Para cada modelo de visión de modelos.json (en Ollama):
       a) lo "calienta" con una llamada que no cuenta (cargar el modelo en la GPU
          tarda; si no, los primeros casos dan timeout y el modelo sale castigado
          injustamente, como pasó en el benchmark anterior),
       b) pasa cada imagen con el prompt del pipeline; si falla, lo reintenta,
       c) guarda lo que escribe en resultados/3_vision/<modelo>/<caso>.md
          para poder leerlo y compararlo a mano.
  2. Mide de forma automática:
       cobertura   % de términos clave del caso que aparecen en el texto
                   (sobre los casos que terminaron bien)
       errores     casos que fallaron incluso tras reintentar (se cuentan aparte,
                   no como un 0 %)
       segundos    tiempo medio por caso
  3. Un modelo "juez" (otro LLM con visión) VE LA IMAGEN y lee la salida, y pone
     nota de 1 a 5 a: fidelidad (no inventa), completitud (no se deja nada),
     relaciones (explica flechas/orden) y español. Si el juez es de la misma
     familia que el modelo evaluado, se marca, porque puede ser "blando" con él.

Uso (en el servidor, con Ollama encendido):
  python benchmark/3_vision.py               # todos los modelos activos + juez
  python benchmark/3_vision.py --sin-juez    # solo las salidas y la cobertura
  python benchmark/3_vision.py --solo-juez   # vuelve a juzgar salidas ya guardadas
"""
import argparse
import importlib.util
import time

import comun

DIR_SALIDAS = comun.DIR_RESULTADOS / "3_vision"


# ---------------------------------------------------------------------------
# Los prompts se cogen del propio pipeline, para probar lo mismo que se usa.
# (Los scripts empiezan por número y no se pueden importar con `import`.)
# ---------------------------------------------------------------------------
def importar_script(ruta):
    spec = importlib.util.spec_from_file_location(ruta.stem.replace("_", ""), ruta)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def prompt_del_caso(caso):
    """El mismo prompt que usa el pipeline según el tipo de imagen."""
    scripts = comun.RAIZ / "scripts"
    if caso["modo_prompt"] == "transcripcion_pagina":            # página entera escaneada
        return importar_script(scripts / "02_convertir.py").PROMPT_VLM
    pipeline_imagenes = importar_script(scripts / "02c_extraer_imagenes.py")
    plantilla = {"descripcion": pipeline_imagenes.PROMPT_DESCRIBIR,       # esquemas y diagramas
                 "transcripcion": pipeline_imagenes.PROMPT_TRANSCRIBIR}[caso["modo_prompt"]]
    return plantilla.format(documento=caso["documento"], pagina=caso["pagina"])


def cobertura(texto, terminos):
    """% de términos clave que aparecen en el texto (sin mirar tildes ni mayúsculas)."""
    texto = comun.normalizar(texto)
    return comun.media(comun.normalizar(t) in texto for t in terminos)


# ---------------------------------------------------------------------------
# 1) Generar las salidas de cada modelo
# ---------------------------------------------------------------------------
def ejecutar_modelo(cfg, casos):
    carpeta = DIR_SALIDAS / comun.nombre_fichero(cfg["nombre"])
    carpeta.mkdir(parents=True, exist_ok=True)
    print(f"\n=== {cfg['nombre']}  ({cfg['tag']})")
    comun.calentar_ollama(cfg["tag"])

    registros = []
    for caso in casos:
        inicio = time.perf_counter()
        try:
            # Los casos de varias páginas se pasan página a página, como en el pipeline
            partes = [comun.llamar_ollama(cfg["tag"], prompt_del_caso(caso), [img]) for img in caso["imagenes"]]
            texto, error = "\n\n".join(partes), None
        except Exception as e:
            texto, error = "", str(e)[:200]
        segundos = round(time.perf_counter() - inicio, 1)
        (carpeta / f"{caso['id']}.md").write_text(texto or f"ERROR: {error}", encoding="utf-8")
        registros.append({"caso": caso["id"], "texto": texto, "error": error, "segundos": segundos,
                          "cobertura": None if error else round(cobertura(texto, caso["terminos_clave"]), 3)})
        print(f"  {caso['id']:<28} {'ERROR' if error else 'ok'}  {segundos:>6.1f} s  "
              f"cobertura={registros[-1]['cobertura']}")
    comun.descargar_ollama(cfg["tag"])
    comun.guardar_json(registros, carpeta / "salidas.json")


# ---------------------------------------------------------------------------
# 2) El juez pone nota viendo la imagen
# ---------------------------------------------------------------------------
PROMPT_JUEZ = """Eres un evaluador exigente. Te paso una o varias imágenes de un documento educativo
y el texto que ha escrito un modelo para que una persona que no ve la imagen entienda su contenido.

Lo que había que hacer:
{tarea}

Fíjate especialmente en: {aspectos}

Texto escrito por el modelo:
---
{salida}
---

Compara el texto con la imagen y puntúa de 1 (muy mal) a 5 (perfecto):
- fidelidad: todo lo que dice está en la imagen; no inventa ni cambia palabras o números.
- completitud: recoge todos los textos y elementos importantes de la imagen.
- relaciones: explica bien cómo se relacionan los elementos (flechas, orden, jerarquía).
- espanol: está en un español correcto y claro.

Responde SOLO con un JSON así:
{{"fidelidad": 0, "completitud": 0, "relaciones": 0, "espanol": 0, "fallos": "lista corta de errores o 'ninguno'"}}"""

ASPECTOS = ["fidelidad", "completitud", "relaciones", "espanol"]


def juzgar(casos, juez_tag):
    print(f"\n=== Juez: {juez_tag}")
    comun.calentar_ollama(juez_tag)
    for carpeta in sorted(p for p in DIR_SALIDAS.iterdir() if (p / "salidas.json").exists()):
        registros = comun.leer_json(carpeta / "salidas.json")
        for reg, caso in zip(registros, casos):
            if reg["error"]:
                continue
            prompt = PROMPT_JUEZ.format(tarea=prompt_del_caso(caso),
                                        aspectos=caso.get("aspectos_a_vigilar", "-"),
                                        salida=reg["texto"][:12000])
            try:
                respuesta = comun.llamar_ollama(juez_tag, prompt, caso["imagenes"], max_tokens=400)
                nota = comun.leer_json_de_respuesta(respuesta)
                reg["juez"] = {a: int(nota[a]) for a in ASPECTOS} | {"fallos": nota.get("fallos", "")}
            except Exception as e:
                reg["juez"] = {"error": str(e)[:150]}
        comun.guardar_json(registros, carpeta / "salidas.json")
        print(f"  juzgado: {carpeta.name}")
    comun.descargar_ollama(juez_tag)


# ---------------------------------------------------------------------------
# 3) Tabla resumen
# ---------------------------------------------------------------------------
def resumir(modelos, juez_tag):
    filas = []
    for cfg in modelos:
        ruta = DIR_SALIDAS / comun.nombre_fichero(cfg["nombre"]) / "salidas.json"
        if not ruta.exists():
            continue
        regs = comun.leer_json(ruta)
        ok = [r for r in regs if not r["error"]]
        fila = {"modelo": cfg["nombre"], "casos_ok": f"{len(ok)}/{len(regs)}",
                "cobertura": round(comun.media(r["cobertura"] for r in ok), 3),
                "segundos": round(comun.media(r["segundos"] for r in ok), 1)}
        notas = [r["juez"] for r in ok if "juez" in r and "error" not in r["juez"]]
        for a in ASPECTOS:
            fila[a] = round(comun.media(n[a] for n in notas), 2) if notas else None
        fila["nota_juez"] = round(comun.media(fila[a] for a in ASPECTOS), 2) if notas else None
        fila["juez_pariente"] = "sí (ojo)" if comun.familia(cfg["tag"]) == comun.familia(juez_tag) else ""
        filas.append(fila)
    filas.sort(key=lambda f: (f["nota_juez"] or 0, f["cobertura"]), reverse=True)
    comun.imprimir_tabla(filas, ["modelo", "casos_ok", "nota_juez", "fidelidad", "completitud",
                                 "relaciones", "espanol", "cobertura", "segundos", "juez_pariente"])
    comun.guardar_csv(filas, comun.DIR_RESULTADOS / "3_vision.csv")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("--sin-juez", action="store_true")
    parser.add_argument("--solo-juez", action="store_true")
    parser.add_argument("--solo", nargs="*", help="nombres de modelos a probar")
    args = parser.parse_args()

    casos = comun.leer_json(comun.DIR_DATOS / "casos_vision.json")["casos"]
    modelos = comun.cargar_modelos("vision")
    if args.solo:
        modelos = [m for m in modelos if m["nombre"] in args.solo]
    juez_tag = comun.leer_json(comun.RUTA_MODELOS)["juez"]["tag"]

    if not args.solo_juez:
        for cfg in modelos:
            try:
                ejecutar_modelo(cfg, casos)
            except Exception as error:
                print(f"  ERROR con {cfg['nombre']}: {error}")
    if not args.sin_juez:
        juzgar(casos, juez_tag)
    print()
    resumir(modelos, juez_tag)


if __name__ == "__main__":
    main()
