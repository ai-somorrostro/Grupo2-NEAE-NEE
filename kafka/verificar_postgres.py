"""
verificar_postgres.py · ¿Tiene PostgreSQL lo mismo que el dataset?
------------------------------------------------------------------
El productor da un evento por publicado cuando Kafka lo confirma. Si Kafka pierde después sus
datos (por ejemplo, al borrar su volumen), el evento no llega a PostgreSQL y nadie lo vuelve a
enviar. Este programa compara los dos extremos, sin fiarse de lo que se publicó:

  falta       está en el dataset y no está activo en PostgreSQL
  anticuado   está en los dos, pero con otro checksum
  sobra       está activo en PostgreSQL y ya no está en el dataset

Uso (conviene esperar a que el consumidor no tenga nada pendiente):
  python kafka/verificar_postgres.py             solo compara; termina con 1 si no coinciden
  python kafka/verificar_postgres.py --reparar   publica los eventos que hacen falta
Configuración: archivo .env de la raíz del repo (ver .env.example).
"""
from datetime import datetime
from pathlib import Path
import argparse
import sys

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent))

from consumidor_postgres import conninfo  # noqa: E402  (antes que el productor: lee el .env)
import productor_eventos as produccion  # noqa: E402


def comparar(dataset, base):
    """
    dataset: {doc_id: checksum} · base: {doc_id: (checksum, estado)}
    Devuelve [(doc_id, evento, checksum, motivo)] con lo que hay que publicar para igualarlos.
    """
    if not dataset:
        raise ValueError("El dataset está vacío: no se compara, porque daría por borrado todo")
    diferencias = []
    for doc_id, suma in sorted(dataset.items()):
        guardado, estado = base.get(doc_id, (None, None))
        if estado != "procesado":
            diferencias.append((doc_id, "nuevo", suma, "falta"))
        elif guardado != suma:
            diferencias.append((doc_id, "modificado", suma, "anticuado"))
    diferencias += [(d, "borrado", None, "sobra") for d, (_, estado) in sorted(base.items())
                    if estado == "procesado" and d not in dataset]
    return diferencias


def verificar(conn, reparar=False, productor=None):
    base = {d: (suma, estado) for d, suma, estado in
            conn.execute("SELECT doc_id, checksum, estado FROM documento").fetchall()}
    dataset = produccion.checksums_dataset()
    diferencias = comparar(dataset, base)
    activos = sum(estado == "procesado" for _, estado in base.values())
    print(f"Dataset: {len(dataset)} documentos · PostgreSQL: {activos} activos · "
          f"diferencias: {len(diferencias)}")
    for doc_id, _, _, motivo in diferencias:
        print(f"  {doc_id}  {motivo}")
    if reparar and diferencias:
        ejecucion = f"reparacion-{datetime.now():%Y%m%d-%H%M%S}"
        produccion.enviar_eventos(productor or produccion.crear_productor(),
                                  [d[:3] for d in diferencias], ejecucion)
        print(f"Publicados en {produccion.TOPIC} con la ejecución {ejecucion}")
    return diferencias


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reparar", action="store_true", help="publicar los eventos que faltan")
    a = parser.parse_args()
    try:
        with psycopg.connect(conninfo(), autocommit=True) as conexion:
            distintos = verificar(conexion, a.reparar)
    except (psycopg.OperationalError, RuntimeError, OSError, ValueError) as e:
        print(f"ERROR: {e}")
        raise SystemExit(2)
    raise SystemExit(1 if distintos and not a.reparar else 0)
