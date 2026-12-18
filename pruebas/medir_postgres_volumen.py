"""
medir_postgres_volumen.py · ¿Sirven los índices de PostgreSQL cuando hay muchos documentos?
===========================================================================================
Con 128 documentos PostgreSQL lee las tablas enteras: es más rápido que usar un índice y no se
puede demostrar nada. Aquí se crean 1.000, 10.000 y 100.000 documentos sintéticos y se mide:

  - las consultas de postgres/consultas.sql y las búsquedas que hace el consumidor en cada evento,
    con todos los índices y sin los índices secundarios (EXPLAIN ANALYZE, mediana de REPETICIONES);
  - qué índice usa cada consulta (del plan) y cuáles no usa ninguna;
  - cuánto tarda en guardar un documento nuevo, fila a fila como el consumidor, con y sin índices.

Datos sintéticos: cada documento copia los atributos de uno de los 128 reales (fuente, necesidad,
tipo, público, sensible, nº de chunks y palabras), así que la distribución es la del corpus. El
texto es el del documento real recortado a MAX_CARACTERES para no llenar el disco: la búsqueda de
texto completo trabaja con textos más cortos que los reales. Un 5 % está borrado, un 10 % tiene
dos versiones, y cada documento tiene 1 o 2 etapas al azar (el catálogo real aún no está revisado).

Usa un esquema propio por volumen y los borra al terminar: no toca las tablas reales.

  PRUEBAS_POSTGRES="postgresql://usuario:clave@localhost:5432/neae" python pruebas/medir_postgres_volumen.py
  ... python pruebas/medir_postgres_volumen.py 1000 10000          (solo esos volúmenes)
"""
from datetime import datetime
from pathlib import Path
import json
import os
import platform
import re
import statistics
import sys
import time

import psycopg

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "kafka"))
SALIDA = RAIZ / "pruebas" / "resultados" / "postgres_volumen"
VOLUMENES = [1_000, 10_000, 100_000]
REPETICIONES = 5
MAX_CARACTERES = 1_500
INSERCIONES = 500          # documentos guardados uno a uno para medir el coste de los índices

# Búsquedas que hace el consumidor por cada evento (kafka/consumidor_postgres.py)
CONSUMIDOR = {
    "C1. Versión vigente de un documento (cada evento)":
        "SELECT documento_id, titulo FROM documento_version "
        "WHERE vigente_hasta IS NULL AND (ruta_origen = 'bench/{mitad}.pdf' OR documento_id = {mitad})",
    "C2. Documento con un checksum (¿ya está?)":
        "SELECT doc_id FROM documento WHERE checksum = (SELECT checksum FROM documento WHERE id = {mitad})",
    "C3. Documentos que tocó una ejecución":
        "SELECT count(*) FROM documento WHERE ejecucion_id = 3",
    "C4. Documentos de una dificultad":
        "SELECT count(*) FROM documento_dificultad WHERE dificultad_id = 2",
}


def consultas_sql():
    """{'1. Cuánto material...': 'SELECT ...'} de postgres/consultas.sql."""
    texto = (RAIZ / "postgres" / "consultas.sql").read_text(encoding="utf-8")
    partes = re.split(r"^-- (\d+\. .+)$", texto, flags=re.M)[1:]
    return {titulo.strip(): sql.strip().rstrip(";") for titulo, sql in zip(partes[::2], partes[1::2])}


def plantillas():
    """Los 128 documentos reales: atributos y texto recortado."""
    from documentos import cargar_documentos
    filas = []
    for doc in cargar_documentos().values():
        filas.append((doc.get("organismo") or "sin_determinar", doc.get("tipo_necesidad") or "general",
                      doc.get("nombre_necesidad") or doc.get("tipo_necesidad") or "general",
                      doc.get("tipo_documento"), doc.get("publico"),
                      str(doc.get("sensible")).lower() == "true", doc["texto"][:MAX_CARACTERES],
                      doc["n_chunks"], doc["n_palabras"], doc["pagina_max"]))
    return filas


INDICES = None   # {nombre: CREATE INDEX ...}, los secundarios del esquema (se leen al crearlo)


def crear(uri, esquema, n, reales):
    """Esquema con n documentos sintéticos. Devuelve los segundos que tarda en llenarlo."""
    global INDICES
    with psycopg.connect(uri, autocommit=True) as admin:
        admin.execute(f"DROP SCHEMA IF EXISTS {esquema} CASCADE")
        admin.execute(f"CREATE SCHEMA {esquema}")
    conn = psycopg.connect(uri, autocommit=True, options=f"-c search_path={esquema}")
    for sql in sorted((RAIZ / "postgres" / "init").glob("*.sql")):
        conn.execute(sql.read_text(encoding="utf-8"))
    INDICES = INDICES or dict(conn.execute(
        "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = %s AND indexname LIKE 'idx%%'",
        (esquema,)).fetchall())
    inicio = time.perf_counter()
    conn.execute("CREATE TEMP TABLE plantilla (n int, fuente text, dificultad text, nombre_dif text, "
                 "tipo text, publico text, sensible bool, texto text, n_chunks int, n_palabras int, "
                 "pagina_max int)")
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO plantilla VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        [(i, *f) for i, f in enumerate(reales)])
    m = len(reales)
    conn.execute("SELECT setseed(0.42)")
    conn.execute("INSERT INTO fuente (nombre) SELECT DISTINCT fuente FROM plantilla")
    conn.execute("INSERT INTO dificultad (codigo, nombre) SELECT DISTINCT ON (dificultad) dificultad, nombre_dif "
                 "FROM plantilla")
    conn.execute(f"""INSERT INTO ejecucion (prefect_flow_run, inicio, fin, docs_nuevos)
        SELECT 'bench-' || g, now() - make_interval(days => g), now() - make_interval(days => g) + interval '5 min', 50
        FROM generate_series(1, greatest({n} / 50, 1)) g""")
    conn.execute(f"""INSERT INTO documento (doc_id, fuente_id, licencia_id, ejecucion_id, ruta_origen, titulo,
            tipo_documento, publico, sensible, texto, n_chunks, n_palabras, pagina_max, checksum, estado,
            procesado_en, creado_en)
        SELECT lpad(to_hex(g), 12, '0'), f.id, (SELECT id FROM licencia LIMIT 1),
               1 + g % greatest({n} / 50, 1), 'bench/' || g || '.pdf', 'Documento ' || g,
               p.tipo, p.publico, p.sensible, p.texto, p.n_chunks, p.n_palabras, p.pagina_max,
               md5(g::text) || md5((-g)::text), CASE WHEN g % 20 = 0 THEN 'borrado' ELSE 'procesado' END,
               now(), now() - make_interval(days => (random() * 730)::int)
        FROM generate_series(1, {n}) g
        JOIN plantilla p ON p.n = g % {m}
        JOIN fuente f ON f.nombre = p.fuente
        ORDER BY g""")
    conn.execute(f"""INSERT INTO documento_dificultad
        SELECT d.id, di.id FROM documento d JOIN plantilla p ON p.n = d.id % {m}
        JOIN dificultad di ON di.codigo = p.dificultad""")
    conn.execute("""INSERT INTO documento_etapa
        SELECT id, 1 + id % 5 FROM documento
        UNION SELECT id, 1 + (id + 2) % 5 FROM documento WHERE id % 3 = 0""")
    conn.execute("""INSERT INTO documento_version (ruta_origen, version, documento_id, ejecucion_id, titulo, texto,
            vigente_desde, vigente_hasta)
        SELECT ruta_origen, 1, id, ejecucion_id, titulo, texto, creado_en,
               CASE WHEN id % 10 = 0 OR estado = 'borrado' THEN creado_en + interval '30 days' END
        FROM documento""")
    conn.execute("""INSERT INTO documento_version (ruta_origen, version, documento_id, ejecucion_id, titulo, texto,
            vigente_desde)
        SELECT ruta_origen, 2, id, ejecucion_id, titulo, texto || ' (revisado)', creado_en + interval '30 days'
        FROM documento WHERE id % 10 = 0 AND estado = 'procesado'""")
    conn.execute("VACUUM ANALYZE")
    return conn, time.perf_counter() - inicio


def indices_del_plan(nodo):
    usados = {nodo["Index Name"]} if "Index Name" in nodo else set()
    for hijo in nodo.get("Plans", []):
        usados |= indices_del_plan(hijo)
    return usados


def medir(conn, sql):
    """(mediana en ms, índices que usa)."""
    conn.execute(sql).fetchall()                      # calentar la caché
    tiempos, usados = [], set()
    for _ in range(REPETICIONES):
        plan = conn.execute(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {sql}").fetchone()[0][0]
        tiempos.append(plan["Execution Time"])
        usados |= indices_del_plan(plan["Plan"])
    return statistics.median(tiempos), sorted(usados)


def insertar_uno_a_uno(conn, n):
    """ms por documento guardado como lo hace el consumidor: documento, dificultad, etapa y versión."""
    inicio = time.perf_counter()
    for i in range(INSERCIONES):
        g = n + 1 + i
        with conn.transaction():
            doc = conn.execute("""INSERT INTO documento (doc_id, fuente_id, ruta_origen, titulo, texto, n_chunks,
                    n_palabras, checksum, estado)
                SELECT lpad(to_hex(%(g)s::int), 12, '0'), 1, 'nuevo/' || %(g)s::int, 'Nuevo', texto, 1, 1,
                       md5(%(g)s::int::text) || md5('x'), 'procesado' FROM documento WHERE id = 1
                RETURNING id""", {"g": g}).fetchone()[0]
            conn.execute("INSERT INTO documento_dificultad VALUES (%s, 1)", (doc,))
            conn.execute("INSERT INTO documento_etapa VALUES (%s, 1)", (doc,))
            conn.execute("""INSERT INTO documento_version (ruta_origen, version, documento_id, titulo, texto)
                SELECT ruta_origen, 1, id, titulo, texto FROM documento WHERE id = %s""", (doc,))
    segundos = time.perf_counter() - inicio
    conn.execute("DELETE FROM documento_version WHERE ruta_origen LIKE 'nuevo/%'")
    conn.execute("DELETE FROM documento WHERE ruta_origen LIKE 'nuevo/%'")
    return 1000 * segundos / INSERCIONES


def tamano(conn, esquema):
    return conn.execute("""SELECT pg_size_pretty(sum(pg_total_relation_size(c.oid)))
        FROM pg_class c JOIN pg_namespace s ON s.oid = c.relnamespace
        WHERE s.nspname = %s AND c.relkind = 'r'""", (esquema,)).fetchone()[0]


def medir_volumen(uri, n, reales):
    esquema = f"bench_{n}"
    conn, carga = crear(uri, esquema, n, reales)
    print(f"\n{n} documentos: creados en {carga:.1f} s ({tamano(conn, esquema)})")
    todas = consultas_sql() | {k: v.format(mitad=n // 2) for k, v in CONSUMIDOR.items()}
    resultado = {"documentos": n, "carga_s": round(carga, 1), "tamano": tamano(conn, esquema), "consultas": {}}
    for titulo, sql in todas.items():
        resultado["consultas"][titulo] = {"con": medir(conn, sql)}
    resultado["insercion_con_ms"] = insertar_uno_a_uno(conn, n)
    for nombre in INDICES:
        conn.execute(f"DROP INDEX {nombre}")
    conn.execute("ANALYZE")
    for titulo, sql in todas.items():
        resultado["consultas"][titulo]["sin"] = medir(conn, sql)
        con, sin = resultado["consultas"][titulo]["con"][0], resultado["consultas"][titulo]["sin"][0]
        print(f"   {titulo[:55]:<55} sin {sin:9.2f} ms · con {con:9.2f} ms")
    resultado["insercion_sin_ms"] = insertar_uno_a_uno(conn, n)
    print(f"   guardar un documento: con índices {resultado['insercion_con_ms']:.2f} ms · "
          f"sin índices {resultado['insercion_sin_ms']:.2f} ms")
    conn.close()
    with psycopg.connect(uri, autocommit=True) as admin:
        admin.execute(f"DROP SCHEMA {esquema} CASCADE")
    return resultado


def informe(resultados, version):
    usados = {i for r in resultados for c in r["consultas"].values() for i in c["con"][1]}
    lineas = [f"# PostgreSQL con volumen ({datetime.now():%d/%m/%Y %H:%M})", "",
              f"PostgreSQL {version} · {platform.system()} · {os.cpu_count()} núcleos. Mediana de "
              f"{REPETICIONES} ejecuciones de `EXPLAIN (ANALYZE, BUFFERS)`, en milisegundos. «Sin índices» "
              "quita los secundarios (`idx_*`); las claves primarias y únicas se quedan porque son "
              "restricciones. Datos sintéticos con la distribución de los 128 documentos reales y el "
              f"texto recortado a {MAX_CARACTERES} caracteres (ver `pruebas/medir_postgres_volumen.py`).", ""]
    lineas += ["## Guardar un documento (lo que hace el consumidor por cada evento)", "",
               "| Documentos | Con índices | Sin índices | Tamaño de las tablas |", "|---|---|---|---|"]
    lineas += [f"| {r['documentos']:,} | {r['insercion_con_ms']:.2f} ms | {r['insercion_sin_ms']:.2f} ms | "
               f"{r['tamano']} |".replace(",", ".") for r in resultados]
    for r in resultados:
        lineas += ["", f"## {r['documentos']:,} documentos".replace(",", "."), "",
                   "| Consulta | Sin índices | Con índices | Mejora | Índices que usa |", "|---|---|---|---|---|"]
        for titulo, c in r["consultas"].items():
            con, sin = c["con"][0], c["sin"][0]
            lineas.append(f"| {titulo} | {sin:.2f} | {con:.2f} | {sin / max(con, 0.001):.1f}× | "
                          f"{', '.join(f'`{i}`' for i in c['con'][1]) or '—'} |")
    lineas += ["", "## Índices que no usa ninguna consulta", ""]
    lineas += [f"- `{i}`" for i in sorted(set(INDICES) - usados)] or ["- Ninguno"]
    lineas += ["", "Generado con `pruebas/medir_postgres_volumen.py`."]
    return "\n".join(lineas) + "\n"


def main():
    uri = os.environ.get("PRUEBAS_POSTGRES")
    if not uri:
        raise SystemExit("Falta PRUEBAS_POSTGRES (ver el comentario del principio)")
    volumenes = [int(v) for v in sys.argv[1:]] or VOLUMENES
    reales = plantillas()
    resultados = [medir_volumen(uri, n, reales) for n in volumenes]
    with psycopg.connect(uri) as conn:
        version = conn.execute("SHOW server_version").fetchone()[0]
    SALIDA.parent.mkdir(parents=True, exist_ok=True)
    SALIDA.with_suffix(".json").write_text(json.dumps(resultados, ensure_ascii=False, indent=1), encoding="utf-8")
    SALIDA.with_suffix(".md").write_text(informe(resultados, version), encoding="utf-8")
    print(f"\nGuardado en {SALIDA.relative_to(RAIZ)}.md y .json")


if __name__ == "__main__":
    main()
