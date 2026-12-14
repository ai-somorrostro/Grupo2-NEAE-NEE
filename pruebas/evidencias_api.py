"""
evidencias_api.py · Evidencias de consultas al asistente a través de la API (entregable PIA)
==========================================================================================
Lanza contra la API en marcha un conjunto de preguntas elegidas para que el agente use cada
una de sus herramientas (búsqueda semántica, por palabras clave, filtros por fuente y fecha,
conteos y comparativa entre periodos) y una que no está en el corpus (debe abstenerse).
Además comprueba la validación de la API (sin clave -> 401, datos malos -> 422).

Guarda, para cada consulta, la petición (sin la clave), el código HTTP, la respuesta completa
con la TRAZA del agente (herramientas, argumentos, resultado y milisegundos) y lo que tardó.

Uso (en el clúster, desde la raíz del repo, con la API en marcha y el .env con API_URL y
API_CLAVE):
    python -m pruebas.evidencias_api
    python -m pruebas.evidencias_api --logs neae-api      # guarda también los logs del contenedor

Deja en pruebas/resultados/evidencias_api/:
    NN_<nombre>.json   una por consulta (petición, respuesta y traza)
    resumen.md         tabla con las herramientas usadas en cada consulta y la traza detallada
    api.log            (con --logs) lo que escribió la API mientras se lanzaban las consultas
"""
import argparse
import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from chatbot import config

SALIDA = Path("pruebas/resultados/evidencias_api")

BUSQUEDAS = ("buscar_semantica", "buscar_palabras_clave")

# nombre, pregunta, lo que esperamos del agente: (herramientas válidas, argumento que debe usar)
# None = debe abstenerse. "inicial" = basta con la búsqueda inicial (pregunta tal cual).
# Si las herramientas válidas incluyen "inicial", también vale parar si la inicial ya es fiable
# (el agente está instruido para no gastar pasos cuando la pregunta tal cual ya responde).
PREGUNTAS = [
    ("semantica", "Tengo un alumno que no para quieto en clase y se distrae con todo, "
                  "¿qué puedo hacer en el aula?", ("inicial", None)),
    ("palabras_clave", "¿Qué es un SAAC y cuándo se usa?",
     (("inicial", "buscar_palabras_clave"), None)),
    ("filtro_fuente", "Según los documentos del Gobierno Vasco, ¿qué es el PTI?",
     (BUSQUEDAS, "organismo")),
    ("conteo", "¿Cuántas guías hay sobre TDAH en el corpus?", (("contar_documentos",), None)),
    ("conteo_temas", "¿Qué necesidades tienen más documentos?", (("contar_documentos",), None)),
    ("periodos", "¿Cuántos documentos se han incorporado al corpus cada mes, por necesidad?",
     (("comparar_periodos",), None)),
    ("filtro_fecha", "¿Qué pautas sobre TEA se han incorporado al corpus desde el 1 de "
                     "diciembre de 2026?", (BUSQUEDAS + ("contar_documentos",), "desde")),
    ("varias_partes", "¿Cuántas guías hay sobre dislexia y qué adaptaciones proponen para "
                      "los exámenes?", (("contar_documentos",), None)),
    ("fuera_del_corpus", "¿Cuál es la receta tradicional de la paella valenciana?", None),
]

# Peticiones que la API debe rechazar (robustez y validación de datos)
RECHAZOS = [
    ("sin_clave", "POST", "/preguntar", {"json": {"pregunta": "¿Qué es la dislexia?"}}, False, 401),
    ("pregunta_corta", "POST", "/preguntar", {"json": {"pregunta": "ab"}}, True, 422),
    ("filtro_inyectado", "POST", "/buscar",
     {"json": {"pregunta": "pautas TDAH", "tipo_necesidad": "x' OR 1=1"}}, True, 422),
    ("fechas_al_reves", "GET", "/evolucion",
     {"params": {"desde": "2026-12-31", "hasta": "2026-12-01"}}, True, 422),
]


def llamar(metodo, ruta, con_clave=True, timeout=300, **kwargs):
    """Hace la petición y devuelve (código, cuerpo, segundos). Nunca guarda la clave."""
    cabeceras = {"X-API-Key": config.API_CLAVE} if con_clave else {}
    inicio = time.time()
    r = requests.request(metodo, f"{config.API_URL}{ruta}", headers=cabeceras,
                         timeout=timeout, **kwargs)
    try:
        cuerpo = r.json()
    except ValueError:
        cuerpo = r.text[:2000]
    return r.status_code, cuerpo, round(time.time() - inicio, 2)


def guardar(numero, nombre, datos):
    ruta = SALIDA / f"{numero:02d}_{nombre}.json"
    ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    return ruta.name


def herramientas(respuesta):
    return [t.get("herramienta") for t in respuesta.get("traza") or []]


def cumple(respuesta, esperado):
    """¿El agente ha hecho lo que esperábamos? (ver PREGUNTAS)"""
    if esperado is None:
        return bool(respuesta.get("abstencion"))
    validas, argumento = esperado
    traza = respuesta.get("traza") or []
    if validas == "inicial":
        return bool(traza) and not respuesta.get("abstencion")
    if "inicial" in validas and traza and "hay respuesta fiable" in (traza[0].get("resumen") or "") \
            and not respuesta.get("abstencion"):
        return True
    return any(t.get("herramienta") in validas and "error" not in t
               and (argumento is None or (t.get("argumentos") or {}).get(argumento))
               for t in traza if not t.get("inicial"))


def describir(esperado):
    if esperado is None:
        return "abstenerse"
    validas, argumento = esperado
    if validas == "inicial":
        return "búsqueda inicial"
    return " o ".join("búsqueda inicial fiable" if v == "inicial" else v for v in validas) + (f" con `{argumento}`" if argumento else "")


def celda(texto):
    return str(texto).replace("|", "\\|").replace("\n", " ")


def traza_md(respuesta):
    lineas = []
    for t in respuesta.get("traza") or []:
        args = ", ".join(f"{k}={v}" for k, v in (t.get("argumentos") or {}).items() if v)
        inicial = " (inicial)" if t.get("inicial") else ""
        resultado = t.get("error") or t.get("resumen") or ""
        lineas.append(f"- Paso {t.get('paso')}: `{t.get('herramienta')}`{inicial} {args} → "
                      f"{celda(resultado)} · {t.get('ms', '?')} ms")
    return "\n".join(lineas)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("--logs", metavar="CONTENEDOR",
                        help="guarda los logs de este contenedor Docker (p. ej. neae-api)")
    args = parser.parse_args()

    if not config.API_CLAVE:
        raise SystemExit("Falta API_CLAVE en el .env")
    SALIDA.mkdir(parents=True, exist_ok=True)
    comienzo = datetime.now(timezone.utc)

    codigo, salud, _ = llamar("GET", "/salud", con_clave=False, timeout=10)
    if codigo != 200:
        raise SystemExit(f"La API no responde en {config.API_URL} (/salud -> {codigo})")
    print(f"API OK · {salud}")

    filas, detalle, numero, aciertos = [], [], 0, 0
    for nombre, pregunta, esperada in PREGUNTAS:
        numero += 1
        print(f"[{numero}] {pregunta}")
        cuerpo = {"pregunta": pregunta}
        codigo, r, segundos = llamar("POST", "/preguntar", json=cuerpo)
        fichero = guardar(numero, nombre, {
            "peticion": {"metodo": "POST", "ruta": "/preguntar", "cuerpo": cuerpo},
            "codigo_http": codigo, "segundos": segundos, "esperado": describir(esperada),
            "respuesta": r})
        if codigo != 200 or not isinstance(r, dict):
            filas.append(f"| {numero} | {celda(pregunta)} | error HTTP {codigo} | - | - | - | "
                         f"{segundos} s |")
            continue
        usadas = herramientas(r)
        acierto = "sí" if cumple(r, esperada) else "no"
        aciertos += acierto == "sí"
        fuentes = len(r.get("fuentes") or [])
        filas.append(f"| {numero} | {celda(pregunta)} | {' → '.join(usadas)} | "
                     f"{describir(esperada)} | {acierto} | "
                     f"{'sí' if r.get('abstencion') else 'no'} · {fuentes} | "
                     f"{segundos} s |")
        detalle.append(f"### {numero}. {pregunta}\n\n"
                       f"Fichero: [`{fichero}`]({fichero}) · nota del reranker "
                       f"{r.get('mejor_nota_reranker')} (umbral {r.get('umbral')})\n\n"
                       f"Traza del agente:\n\n{traza_md(r)}\n\n"
                       f"Respuesta:\n\n> {celda(r.get('respuesta', ''))[:800]}\n")

    rechazos = []
    for nombre, metodo, ruta, kwargs, con_clave, esperado in RECHAZOS:
        numero += 1
        codigo, r, _ = llamar(metodo, ruta, con_clave=con_clave, timeout=30, **kwargs)
        guardar(numero, nombre, {"peticion": {"metodo": metodo, "ruta": ruta,
                                              "con_clave": con_clave, **kwargs},
                                 "codigo_http": codigo, "esperado": esperado, "respuesta": r})
        rechazos.append(f"| {nombre} | `{metodo} {ruta}` | {esperado} | {codigo} | "
                        f"{'sí' if codigo == esperado else 'no'} |")
        print(f"[{numero}] {nombre}: {codigo} (esperado {esperado})")

    log = ""
    if args.logs:
        try:
            salida = subprocess.run(["docker", "logs", "--since", comienzo.isoformat(), args.logs],
                                    capture_output=True, text=True, timeout=60)
            (SALIDA / "api.log").write_text(salida.stdout + salida.stderr, encoding="utf-8")
            log = "\nLogs de la API durante la ejecución: [`api.log`](api.log)\n"
        except (OSError, subprocess.SubprocessError) as e:
            print(f"AVISO: no se pudieron guardar los logs de {args.logs}: {e}")

    md = (f"# Evidencias de consultas al asistente por la API\n\n"
          f"Generado con `python -m pruebas.evidencias_api` el "
          f"{datetime.now():%d/%m/%Y %H:%M} contra `{config.API_URL}` "
          f"(índice `{salud.get('indice')}`, {salud.get('chunks')} chunks).\n{log}\n"
          f"## Consultas a `POST /preguntar`\n\n"
          f"La primera herramienta de cada traza es siempre la búsqueda inicial con la pregunta "
          f"tal cual; las siguientes son las que ha elegido el agente.\n\n"
          f"| # | Pregunta | Herramientas usadas | Esperada | ¿Lo hace? | Abstención · fuentes | "
          f"Tiempo |\n|---|---|---|---|---|---|---|\n" + "\n".join(filas) +
          f"\n\nEl agente hace lo esperado en {aciertos} de {len(PREGUNTAS)} consultas.\n"
          f"\n## Validación de la API\n\n"
          f"| Caso | Petición | Esperado | Obtenido | ¿Correcto? |\n|---|---|---|---|---|\n"
          + "\n".join(rechazos) + "\n\n## Traza detallada\n\n" + "\n".join(detalle))
    (SALIDA / "resumen.md").write_text(md, encoding="utf-8")
    print(f"\nHecho: {SALIDA / 'resumen.md'} · lo esperado en {aciertos}/{len(PREGUNTAS)}")


if __name__ == "__main__":
    main()
