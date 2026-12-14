"""
3_vision.py · ¿Qué modelo de visión describe mejor las infografías y páginas escaneadas?
=======================================================================================

En el pipeline (scripts 02 y 02c), un modelo de visión convierte en texto las
imágenes de los PDFs: infografías, esquemas y páginas que el OCR no lee bien.
Este script compara varios modelos haciendo EXACTAMENTE lo mismo que el pipeline
(mismos prompts) sobre 8 casos difíciles (datos/casos_vision.json).

La pregunta que responde no es solo "¿cuál es el mejor?", sino "¿cuál da más
calidad por lo que cuesta?". Por eso compara dos grupos (modelos.json):
  pequeños  (4-12B)  rivales directos del modelo del pipeline (qwen3.5:9b)
  grandes   (27-31B) techo de calidad: cuánto se pierde por usar uno pequeño

Qué hace:
  1. Para cada modelo de visión activo (en Ollama):
       a) si no está descargado lo descarga (y si el tag no existe, prueba su
          "alternativa_tag" de Hugging Face),
       b) lo "calienta" con una llamada que no cuenta (cargar el modelo en la GPU
          tarda; si no, los primeros casos dan timeout),
       c) pasa cada imagen con el prompt del pipeline; si falla, lo reintenta,
       d) guarda lo que escribe en resultados/3_vision/<modelo>/<caso>.md,
       e) mide la VRAM que ocupa (ollama ps) y los segundos por imagen.
  2. Mide de forma automática la cobertura: % de términos clave del caso que
     aparecen en el texto (sobre los casos que terminaron bien). Los casos que
     fallan incluso tras reintentar se cuentan aparte, no como un 0 %.
  3. DOS jueces de familias distintas (jueces_vision en modelos.json) VEN LA
     IMAGEN, leen la salida y ponen nota de 1 a 5 a: fidelidad (no inventa),
     completitud (no se deja nada), relaciones (flechas/orden) y español.
     Cada juez puede ser "blando" con su propia familia; como los dos puntúan
     todo, la media de los dos compensa ese sesgo. La tabla enseña también la
     nota de cada juez por separado, para ver si están de acuerdo.
  4. Aplica la regla de decisión fijada ANTES de ejecutar (modelos.json):
     se mantiene el modelo actual del pipeline (qwen3.5-9b) salvo que otro sea
     CLARAMENTE mejor (IC95 sin solaparse y
     al menos margen_decision puntos más de nota), porque cambiar obliga a reprocesar
     todo el corpus. Si alguno lo es, se elige el que menos VRAM usa de entre
     los que quedan a <= margen_decision de la mejor nota.

Salidas:
  resultados/3_vision.csv           una fila por modelo (la tabla principal)
  resultados/3_vision_por_caso.csv  nota y cobertura de cada modelo en cada caso
  resultados/3_vision/<modelo>/     lo que escribió cada modelo, para leerlo
  (gráfico: python benchmark/3_vision_grafico.py)

Uso (en el servidor, con Ollama encendido):
  python benchmark/3_vision.py                    # todos los modelos activos + jueces
  python benchmark/3_vision.py --sin-juez         # solo las salidas y la cobertura
  python benchmark/3_vision.py --solo-juez        # vuelve a juzgar salidas ya guardadas
  python benchmark/3_vision.py --solo-resumen     # rehace la tabla sin llamar a Ollama
  python benchmark/3_vision.py --solo qwen3.5-9b gemma4-12b
  python benchmark/3_vision.py --revision-ciega   # exporta salidas sin nombre de modelo
"""
import argparse
import csv
import importlib.util
import random
import time

import comun

DIR_SALIDAS = comun.DIR_RESULTADOS / "3_vision"
ASPECTOS = ["fidelidad", "completitud", "relaciones", "espanol"]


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
# Ayudas de Ollama propias de este benchmark
# ---------------------------------------------------------------------------
def resolver_tag(cfg):
    """
    Devuelve un tag que Ollama puede usar. Si no está descargado, lo descarga;
    si ese tag no existe, prueba con "alternativa_tag" (GGUF de Hugging Face).
    """
    import ollama
    cliente = ollama.Client()
    for tag in [cfg["tag"], cfg.get("alternativa_tag")]:
        if not tag:
            continue
        try:
            cliente.show(tag)
            return tag
        except Exception:
            pass
        try:
            print(f"  descargando {tag} (puede tardar)...")
            cliente.pull(tag)
            return tag
        except Exception as error:
            print(f"  no se pudo descargar {tag}: {str(error)[:120]}")
    raise RuntimeError(f"ningún tag disponible para {cfg['nombre']}")


def vram_ollama_gb(tag):
    """VRAM que ocupa el modelo cargado ahora mismo (lo que enseña `ollama ps`)."""
    import ollama
    try:
        cargados = ollama.Client().ps()["models"]
    except Exception:
        return None
    for m in cargados:
        if m["model"] == tag or m["model"].startswith(tag) or tag.startswith(m["model"]):
            return round(m["size_vram"] / 1024**3, 1)
    return round(cargados[0]["size_vram"] / 1024**3, 1) if len(cargados) == 1 else None


# ---------------------------------------------------------------------------
# 1) Generar las salidas de cada modelo
# ---------------------------------------------------------------------------
def ejecutar_modelo(cfg, casos):
    carpeta = DIR_SALIDAS / comun.nombre_fichero(cfg["nombre"])
    carpeta.mkdir(parents=True, exist_ok=True)
    print(f"\n=== {cfg['nombre']}  ({cfg['tag']})")
    tag = resolver_tag(cfg)
    comun.calentar_ollama(tag)

    registros, vram = [], []
    for caso in casos:
        inicio = time.perf_counter()
        try:
            # Los casos de varias páginas se pasan página a página, como en el pipeline
            partes = [comun.llamar_ollama(tag, prompt_del_caso(caso), [img]) for img in caso["imagenes"]]
            texto, error = "\n\n".join(partes), None
        except Exception as e:
            texto, error = "", str(e)[:200]
        segundos = round(time.perf_counter() - inicio, 1)
        vram.append(vram_ollama_gb(tag))
        (carpeta / f"{caso['id']}.md").write_text(texto or f"ERROR: {error}", encoding="utf-8")
        registros.append({"caso": caso["id"], "texto": texto, "error": error, "segundos": segundos,
                          "imagenes": len(caso["imagenes"]),
                          "cobertura": None if error else round(cobertura(texto, caso["terminos_clave"]), 3)})
        print(f"  {caso['id']:<28} {'ERROR' if error else 'ok'}  {segundos:>6.1f} s  "
              f"cobertura={registros[-1]['cobertura']}")
    comun.descargar_ollama(tag)
    comun.guardar_json(registros, carpeta / "salidas.json")
    vram = [v for v in vram if v is not None]
    comun.guardar_json({"tag_usado": tag, "vram_gb": max(vram) if vram else None},
                       carpeta / "meta.json")


# ---------------------------------------------------------------------------
# 2) Los jueces ponen nota viendo la imagen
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


def config_de_tag(tag, todos_vision):
    """El juez puede ser también un modelo de la lista: así se aprovecha su alternativa_tag."""
    return next((m for m in todos_vision if m["tag"] == tag), {"nombre": tag, "tag": tag})


def juzgar(casos, modelos, jueces, todos_vision):
    por_id = {c["id"]: c for c in casos}
    for juez in jueces:
        print(f"\n=== Juez: {juez}")
        tag = resolver_tag(config_de_tag(juez, todos_vision))
        comun.calentar_ollama(tag)
        for cfg in modelos:
            ruta = DIR_SALIDAS / comun.nombre_fichero(cfg["nombre"]) / "salidas.json"
            if not ruta.exists():
                continue
            registros = comun.leer_json(ruta)
            for reg in registros:
                if reg["error"]:
                    continue
                caso = por_id[reg["caso"]]
                prompt = PROMPT_JUEZ.format(tarea=prompt_del_caso(caso),
                                            aspectos=caso.get("aspectos_a_vigilar", "-"),
                                            salida=reg["texto"][:12000])
                try:
                    respuesta = comun.llamar_ollama(tag, prompt, caso["imagenes"], max_tokens=400)
                    nota = comun.leer_json_de_respuesta(respuesta)
                    resultado = {a: int(nota[a]) for a in ASPECTOS} | {"fallos": nota.get("fallos", "")}
                except Exception as e:
                    resultado = {"error": str(e)[:150]}
                reg.setdefault("jueces", {})[juez] = resultado
            comun.guardar_json(registros, ruta)
            print(f"  juzgado: {cfg['nombre']}")
        comun.descargar_ollama(tag)


# ---------------------------------------------------------------------------
# 3) Tablas resumen y regla de decisión
# ---------------------------------------------------------------------------
def notas_validas(reg):
    """Notas de los jueces que respondieron bien a este caso: {juez: {aspecto: n}}."""
    return {j: n for j, n in reg.get("jueces", {}).items() if "error" not in n}


def nota_caso(notas):
    """Nota de un caso = media de los 4 aspectos, y luego media entre jueces."""
    return comun.media(comun.media(n[a] for a in ASPECTOS) for n in notas.values()) if notas else None


def col_juez(juez):
    return "nota_" + comun.nombre_fichero(juez).replace(".", "")


def resumir(modelos, jueces, margen, actual):
    filas, por_caso = [], []
    for cfg in modelos:
        carpeta = DIR_SALIDAS / comun.nombre_fichero(cfg["nombre"])
        if not (carpeta / "salidas.json").exists():
            continue
        regs = comun.leer_json(carpeta / "salidas.json")
        meta = comun.leer_json(carpeta / "meta.json") if (carpeta / "meta.json").exists() else {}
        ok = [r for r in regs if not r["error"]]
        imagenes = sum(r.get("imagenes", 1) for r in ok)

        notas_por_caso = []
        for r in regs:
            n = nota_caso(notas_validas(r)) if not r["error"] else None
            notas_por_caso.append(n)
            por_caso.append({"modelo": cfg["nombre"], "caso": r["caso"], "error": r["error"] or "",
                             "cobertura": r["cobertura"], "segundos": r["segundos"],
                             "nota_juez": round(n, 2) if n is not None else None}
                            | {col_juez(j): round(comun.media(r.get("jueces", {}).get(j, {}).get(a, 0)
                                                              for a in ASPECTOS), 2)
                               if j in notas_validas(r) else None for j in jueces})
        con_nota = [n for n in notas_por_caso if n is not None]

        fila = {"modelo": cfg["nombre"], "grupo": cfg.get("grupo", ""),
                "parametros_b": cfg.get("parametros_b"),
                "casos_ok": f"{len(ok)}/{len(regs)}",
                "nota_juez": round(comun.media(con_nota), 2) if con_nota else None}
        ic = comun.intervalo_95(con_nota) if con_nota else (None, None)
        fila["ic95_nota"] = f"{ic[0]:.2f}-{ic[1]:.2f}" if con_nota else ""
        # Nota de cada juez por separado (para ver si están de acuerdo)
        for j in jueces:
            notas_j = [comun.media(r["jueces"][j][a] for a in ASPECTOS)
                       for r in ok if j in notas_validas(r)]
            fila[col_juez(j)] = round(comun.media(notas_j), 2) if notas_j else None
        # Cada aspecto, con la media de los dos jueces
        for a in ASPECTOS:
            valores = [n[a] for r in ok for n in notas_validas(r).values()]
            fila[a] = round(comun.media(valores), 2) if valores else None
        fila["cobertura"] = round(comun.media(r["cobertura"] for r in ok), 3)
        fila["seg_por_imagen"] = round(sum(r["segundos"] for r in ok) / imagenes, 1) if imagenes else None
        fila["vram_gb"] = meta.get("vram_gb")
        fila["tag_usado"] = meta.get("tag_usado", cfg["tag"])
        fila["_ic"] = ic
        fila["_sin_fallos"] = len(ok) == len(regs)
        filas.append(fila)

    motivo = aplicar_regla(filas, margen, actual)
    filas.sort(key=lambda f: (f["nota_juez"] or 0, f["cobertura"]), reverse=True)

    columnas = ["modelo", "grupo", "casos_ok", "nota_juez", "ic95_nota"] + [col_juez(j) for j in jueces] \
        + ASPECTOS + ["cobertura", "seg_por_imagen", "vram_gb", "decision"]
    comun.imprimir_tabla(filas, columnas)
    for f in filas:
        f.pop("_ic"), f.pop("_sin_fallos")
    comun.guardar_csv(filas, comun.DIR_RESULTADOS / "3_vision.csv")
    comun.guardar_csv(por_caso, comun.DIR_RESULTADOS / "3_vision_por_caso.csv")
    explicar_decision(filas, jueces, motivo)


def aplicar_regla(filas, margen, actual):
    """
    Regla fijada ANTES de ejecutar (ver README):
      1. Solo cuentan los modelos que no fallan ningún caso y tienen nota.
      2. Se mantiene el modelo ACTUAL del pipeline salvo que otro sea CLARAMENTE
         mejor: que su IC95 quede entero por encima del IC95 del actual (no se
         solapan) Y que su nota supere a la del actual en al menos `margen`
         puntos (una mejora pequeña no compensa el cambio). Cambiar de modelo no sale gratis: hay que reprocesar todas las
         imágenes del corpus y volver a validar el pipeline.
      3. Si alguno sí es claramente mejor (o el actual falla casos), se aplica la
         regla de calidad-precio: entre los que quedan a <= margen de la mejor nota,
         gana el que menos VRAM usa (si empatan, el más rápido).
    Devuelve una frase que explica por qué se eligió.
    """
    validas = [f for f in filas if f["_sin_fallos"] and f["nota_juez"] is not None]
    for f in filas:
        f["decision"] = "" if f in validas else "descartado (falla casos)"
    if not validas:
        return None

    fila_actual = next((f for f in validas if f["modelo"] == actual), None)
    if fila_actual:
        lo_a, hi_a = fila_actual["_ic"]
        claramente_mejores = [f for f in validas if f is not fila_actual and f["_ic"][0] > hi_a
                              and f["nota_juez"] >= fila_actual["nota_juez"] + margen]
        for f in validas:
            if f is not fila_actual:
                f["decision"] = ("claramente mejor" if f in claramente_mejores
                                 else "claramente peor" if f["_ic"][1] < lo_a
                                 else "empata con el actual (IC95 se solapa)")
        if not claramente_mejores:
            fila_actual["decision"] = "ELEGIDO"
            return (f"ningún modelo supera a {actual} con el IC95 sin solaparse y por >= {margen} puntos, "
                    f"así que se mantiene el modelo actual del pipeline")

    mejor = max(f["nota_juez"] for f in validas)
    empatados = [f for f in validas if f["nota_juez"] >= mejor - margen]
    for f in empatados:
        f["decision"] = (f["decision"] + "; " if f["decision"] else "") + "a la altura del mejor"
    elegido = min(empatados, key=lambda f: (f["vram_gb"] or float("inf"), f["seg_por_imagen"] or float("inf")))
    elegido["decision"] = "ELEGIDO"
    motivo = "el modelo actual falla casos" if not fila_actual else "hay modelos claramente mejores que el actual"
    return (f"{motivo}; se elige el que menos VRAM usa entre los que quedan a <= {margen} "
            f"de la mejor nota ({mejor})")


def explicar_decision(filas, jueces, motivo):
    elegido = next((f for f in filas if f["decision"] == "ELEGIDO"), None)
    if not elegido:
        print("\nNo hay modelos con nota: ejecuta con jueces.")
        return
    print(f"\nELEGIDO: {elegido['modelo']}  nota {elegido['nota_juez']} (IC95 {elegido['ic95_nota']})  "
          f"VRAM {elegido['vram_gb']} GB  {elegido['seg_por_imagen']} s/imagen")
    print(f"  Por qué: {motivo}.")
    # ¿Están de acuerdo los jueces sobre quién es el mejor?
    ganadores = {j: max(filas, key=lambda f: f.get(col_juez(j)) or 0)["modelo"] for j in jueces}
    for j, g in ganadores.items():
        print(f"  mejor nota según {j}: {g}")
    if len(set(ganadores.values())) > 1:
        print("  OJO: los jueces no coinciden en el mejor; mirar el IC95 y la revisión a ciegas.")


# ---------------------------------------------------------------------------
# 4) Revisión humana a ciegas
# ---------------------------------------------------------------------------
def exportar_revision_ciega(modelos, casos, semilla=7):
    """
    Para cada caso, copia las salidas de todos los modelos con letras (A, B, C...)
    en orden aleatorio, sin decir qué modelo es cuál. Las ordenáis vosotros mirando
    la imagen, y después se compara con lo que dijeron los jueces (clave.json).
    """
    destino = DIR_SALIDAS / "revision_ciega"
    azar = random.Random(semilla)
    clave = {}
    plantilla = []
    for caso in casos:
        salidas = [(cfg["nombre"], DIR_SALIDAS / comun.nombre_fichero(cfg["nombre"]) / f"{caso['id']}.md")
                   for cfg in modelos]
        salidas = [(n, p) for n, p in salidas if p.exists()]
        azar.shuffle(salidas)
        carpeta = destino / caso["id"]
        carpeta.mkdir(parents=True, exist_ok=True)
        clave[caso["id"]] = {}
        for letra, (nombre, ruta) in zip("ABCDEFGHIJ", salidas):
            (carpeta / f"{letra}.md").write_text(ruta.read_text(encoding="utf-8"), encoding="utf-8")
            clave[caso["id"]][letra] = nombre
            plantilla.append({"caso": caso["id"], "imagenes": " ".join(caso["imagenes"]),
                              "salida": letra, "nota_humana_1a5": "", "comentario": ""})
    comun.guardar_json(clave, destino / "clave.json")
    with open(destino / "plantilla_notas.csv", "w", encoding="utf-8-sig", newline="") as f:
        escritor = csv.DictWriter(f, fieldnames=list(plantilla[0]))
        escritor.writeheader()
        escritor.writerows(plantilla)
    print(f"Revisión a ciegas en {destino.relative_to(comun.RAIZ)}  (no abráis clave.json hasta puntuar)")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("--sin-juez", action="store_true")
    parser.add_argument("--solo-juez", action="store_true")
    parser.add_argument("--solo-resumen", action="store_true")
    parser.add_argument("--revision-ciega", action="store_true")
    parser.add_argument("--solo", nargs="*", help="nombres de modelos a probar")
    args = parser.parse_args()

    casos = comun.leer_json(comun.DIR_DATOS / "casos_vision.json")["casos"]
    todos_vision = comun.leer_json(comun.RUTA_MODELOS)["vision"]
    modelos = comun.cargar_modelos("vision")
    if args.solo:
        modelos = [m for m in modelos if m["nombre"] in args.solo]
    config_jueces = comun.leer_json(comun.RUTA_MODELOS)["jueces_vision"]
    jueces, margen = config_jueces["tags"], config_jueces["margen_decision"]
    actual = config_jueces["modelo_actual"]

    if args.revision_ciega:
        exportar_revision_ciega(modelos, casos)
        return
    if not (args.solo_juez or args.solo_resumen):
        for cfg in modelos:
            try:
                ejecutar_modelo(cfg, casos)
            except Exception as error:
                print(f"  ERROR con {cfg['nombre']}: {error}")
    if not (args.sin_juez or args.solo_resumen):
        juzgar(casos, modelos, jueces, todos_vision)
    print()
    resumir(modelos, jueces, margen, actual)


if __name__ == "__main__":
    main()
