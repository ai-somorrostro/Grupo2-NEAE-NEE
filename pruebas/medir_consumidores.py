"""
medir_consumidores.py · ¿Va más rápido PostgreSQL con varios consumidores a la vez?
===================================================================================
Cada hilo hace de un consumidor de Kafka: tiene su propia conexión y guarda su parte de los
documentos reales, repartidos por doc_id como las particiones. Mide cuánto tarda en guardar el
dataset entero con 1, 2 y 3 consumidores (3 = particiones de neae.eventos) y escribe
pruebas/resultados/consumidores_paralelo.md.

Usa un esquema propio, que borra al terminar: no toca las tablas reales.

  PRUEBAS_POSTGRES="postgresql://usuario:clave@localhost:5432/neae" python pruebas/medir_consumidores.py
"""
from datetime import datetime
from pathlib import Path
import importlib.util
import os
import platform
import statistics
import sys
import threading
import time
import uuid
import zlib

import psycopg

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "kafka"))
SALIDA = RAIZ / "pruebas" / "resultados" / "consumidores_paralelo.md"
REPETICIONES = 5

spec = importlib.util.spec_from_file_location("consumidor", RAIZ / "kafka" / "consumidor_postgres.py")
consumo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(consumo)


class Dataset:
    def __init__(self, docs):
        self.docs = docs

    def documento(self, doc_id):
        return self.docs[doc_id]


def guardar_en_paralelo(uri, docs, n):
    """Segundos que tardan n consumidores en guardar todos los documentos en una base vacía."""
    esquema = "medida_" + uuid.uuid4().hex[:8]
    with psycopg.connect(uri, autocommit=True) as admin:
        admin.execute(f"CREATE SCHEMA {esquema}")
        try:
            def conectar():
                return psycopg.connect(uri, autocommit=True, options=f"-c search_path={esquema}")
            with conectar() as conn:
                for sql in sorted((RAIZ / "postgres" / "init").glob("*.sql")):
                    conn.execute(sql.read_text(encoding="utf-8"))
            partes = [[] for _ in range(n)]
            for doc_id, doc in docs.items():          # como Kafka: la misma clave, la misma partición
                partes[zlib.crc32(doc_id.encode()) % n].append({
                    "evento": "nuevo", "doc_id": doc_id, "checksum": doc["checksum"],
                    "ejecucion": "medida", "fecha": datetime.now().astimezone().isoformat()})
            conexiones = [conectar() for _ in range(n)]
            salida, fallos = threading.Barrier(n + 1), []

            def consumidor(i):
                salida.wait()
                try:
                    for evento in partes[i]:
                        consumo.guardar(conexiones[i], Dataset(docs), evento)
                except Exception as e:                # noqa: BLE001  se informa abajo
                    fallos.append(e)

            hilos = [threading.Thread(target=consumidor, args=(i,)) for i in range(n)]
            for h in hilos:
                h.start()
            salida.wait()
            inicio = time.perf_counter()
            for h in hilos:
                h.join()
            segundos = time.perf_counter() - inicio
            for c in conexiones:
                c.close()
            if fallos:
                raise fallos[0]
            with conectar() as conn:
                guardados = conn.execute("SELECT docs_nuevos FROM ejecucion").fetchone()[0]
            if guardados != len(docs):
                raise AssertionError(f"se esperaban {len(docs)} documentos y hay {guardados}")
            return segundos
        finally:
            admin.execute(f"DROP SCHEMA {esquema} CASCADE")


def main():
    uri = os.environ.get("PRUEBAS_POSTGRES")
    if not uri:
        raise SystemExit("Falta PRUEBAS_POSTGRES (ver el comentario del principio)")
    docs = consumo.Dataset()._cargar()
    guardar_en_paralelo(uri, docs, 1)                 # calentar: la primera vez siempre es más lenta
    filas = []
    for n in (1, 2, 3):
        tiempos = [guardar_en_paralelo(uri, docs, n) for _ in range(REPETICIONES)]
        filas.append((n, statistics.median(tiempos), tiempos))
        print(f"{n} consumidores: {filas[-1][1]:.2f} s")
    with psycopg.connect(uri) as conn:
        version = conn.execute("SHOW server_version").fetchone()[0]
    base = filas[0][1]
    tabla = "\n".join(f"| {n} | {t:.2f} s | {base / t:.1f}× | {', '.join(f'{x:.2f}' for x in ts)} |"
                      for n, t, ts in filas)
    SALIDA.parent.mkdir(parents=True, exist_ok=True)
    SALIDA.write_text(f"""# Varios consumidores a la vez ({datetime.now():%d/%m/%Y %H:%M})

Tiempo en guardar los {len(docs)} documentos del dataset en una base vacía, repartidos por
`doc_id` entre los consumidores. Mediana de {REPETICIONES} repeticiones.
PostgreSQL {version} · {platform.system()} · {os.cpu_count()} núcleos.

| Consumidores | Tiempo | Más rápido que uno | Repeticiones |
|---|---|---|---|
{tabla}

Generado con `pruebas/medir_consumidores.py`.
""", encoding="utf-8")
    print(f"Guardado en {SALIDA.relative_to(RAIZ)}")


if __name__ == "__main__":
    main()
