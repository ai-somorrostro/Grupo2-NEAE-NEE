"""
test_kafka_postgres.py · El consumidor de Kafka no pierde eventos ni se bloquea
===============================================================================
Kafka es falso (una lista de mensajes) y PostgreSQL es de verdad: las pruebas que escriben
necesitan PRUEBAS_POSTGRES y crean su propio esquema, que se borra al terminar. No tocan las
tablas reales. Sin esa variable, esas pruebas se saltan.

  python -m pytest pruebas/test_kafka_postgres.py -v
  PRUEBAS_POSTGRES="postgresql://neae:clave@localhost:5432/neae" python -m pytest ...
"""
import importlib.util
import json
import os
import sys
import uuid
from pathlib import Path

import psycopg
import pytest

RAIZ = Path(__file__).resolve().parent.parent
URI = os.environ.get("PRUEBAS_POSTGRES")
con_postgres = pytest.mark.skipif(not URI, reason="falta PRUEBAS_POSTGRES")


def cargar(nombre):
    """kafka/ no es un paquete: se carga cada programa por su ruta."""
    spec = importlib.util.spec_from_file_location(f"prueba_{nombre}", RAIZ / "kafka" / f"{nombre}.py")
    modulo = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = modulo
    spec.loader.exec_module(modulo)
    return modulo


consumo, produccion = cargar("consumidor_postgres"), cargar("productor_eventos")


# =================================================================== dobles de Kafka
class Mensaje:
    def __init__(self, valor, n=0):
        self._valor, self._n = valor, n

    def value(self): return self._valor
    def key(self): return b"clave"
    def error(self): return None
    def topic(self): return "neae.eventos"
    def partition(self): return 0
    def offset(self): return self._n


class Consumidor:
    def __init__(self, *valores):
        self.cola = [Mensaje(v if isinstance(v, bytes) else json.dumps(v).encode(), n)
                     for n, v in enumerate(valores)]
        self.confirmados = []

    def poll(self, _): return self.cola.pop(0) if self.cola else None
    def commit(self, message, asynchronous): self.confirmados.append(message.offset())


class Productor:
    """Con entrega=False se comporta como un Kafka que no confirma los mensajes."""
    def __init__(self, entrega=True):
        self.entrega, self.enviados = entrega, []

    def produce(self, topic, key=None, value=None, callback=None):
        if self.entrega:
            self.enviados.append((topic, key, json.loads(value)))
            if callback:
                callback(None, Mensaje(value))

    def poll(self, _): return 0
    def flush(self, _): return 0 if self.entrega else 1


# =================================================================== datos de prueba
def chunk(doc_id, texto, n=1, **extra):
    return {"chunk_id": f"{doc_id}_{n:04d}", "doc_id": doc_id, "documento": f"{doc_id}.pdf",
            "titulo_documento": f"Guía {doc_id}", "url": None, "tipo_necesidad": "tdah",
            "nombre_necesidad": "TDAH", "tipo_documento": "guia", "organismo": "gobierno_vasco",
            "publico": "docentes", "sensible": False, "paginas": [1], "texto": texto} | extra


A, B = "a" * 12, "b" * 12


@pytest.fixture
def entorno(tmp_path, monkeypatch):
    """Dataset en un archivo temporal, compartido por el productor y el consumidor."""
    ruta = tmp_path / "chunks_limpios.json"
    monkeypatch.setattr(produccion, "LIMPIOS", ruta)
    monkeypatch.setattr(produccion.checksums_dataset, "__defaults__", (ruta,))
    monkeypatch.setattr(produccion, "ESTADO_KAFKA", tmp_path / "estado_kafka.json")
    monkeypatch.setattr(consumo.Dataset.__init__, "__defaults__", (ruta,))

    def escribir(*chunks):
        ruta.write_text(json.dumps(chunks, ensure_ascii=False), encoding="utf-8")
        return produccion.checksums_dataset(ruta)
    return escribir


@pytest.fixture
def bd(monkeypatch):
    esquema = "prueba_" + uuid.uuid4().hex[:8]
    with psycopg.connect(URI, autocommit=True) as admin:
        admin.execute(f"CREATE SCHEMA {esquema}")
        conn = psycopg.connect(URI, autocommit=True, options=f"-c search_path={esquema}")
        for sql in sorted((RAIZ / "postgres" / "init").glob("*.sql")):
            conn.execute(sql.read_text(encoding="utf-8"))
        monkeypatch.setattr(consumo, "conectar_postgres", lambda *_: psycopg.connect(
            URI, autocommit=True, options=f"-c search_path={esquema}"))
        yield conn
        conn.close()
        admin.execute(f"DROP SCHEMA {esquema} CASCADE")


def evento(doc_id, suma=None, tipo="nuevo", **extra):
    return {"version": 1, "evento": tipo, "doc_id": doc_id, "checksum": suma,
            "ejecucion": "prueba", "fecha": "2026-12-17T10:00:00+01:00"} | extra


def consumir(*valores, productor=None):
    consumidor, productor = Consumidor(*valores), productor or Productor()
    cuenta = consumo.ejecutar(consumidor, productor, hasta_vaciar=True, espera_vacio=-1)
    return cuenta, consumidor, productor


# =================================================================== un mensaje malo no bloquea
@con_postgres
def test_un_dato_que_postgres_rechaza_va_a_errores_y_se_sigue(entorno, bd):
    sumas = entorno(chunk(A, "texto con un nulo \x00 dentro"), chunk(B, "texto normal"))
    cuenta, consumidor, productor = consumir(evento(A, sumas[A]), evento(B, sumas[B]))
    assert cuenta == {"error": 1, "insertado": 1}
    assert consumidor.confirmados == [0, 1]
    assert [t for t, _, _ in productor.enviados] == ["neae.errores"]
    assert bd.execute("SELECT doc_id FROM documento").fetchall() == [(B,)]
    assert bd.execute("SELECT estado, errores, docs_nuevos FROM ejecucion").fetchone() == ("parcial", 1, 1)


@con_postgres
def test_si_faltan_las_tablas_se_para_sin_confirmar(entorno, bd):
    """Un esquema sin migrar no es culpa del mensaje: no se pueden mandar todos a errores."""
    sumas = entorno(chunk(A, "texto"))
    bd.execute("DROP TABLE documento CASCADE")
    consumidor, productor = Consumidor(evento(A, sumas[A])), Productor()
    with pytest.raises(psycopg.ProgrammingError):
        consumo.ejecutar(consumidor, productor, hasta_vaciar=True, espera_vacio=-1)
    assert consumidor.confirmados == [] and productor.enviados == []


@con_postgres
def test_sin_el_dataset_se_para_sin_confirmar(entorno, bd):
    """Si data/clean no está montado, tampoco es culpa del mensaje."""
    consumidor, productor = Consumidor(evento(A)), Productor()
    with pytest.raises(FileNotFoundError):
        consumo.ejecutar(consumidor, productor, hasta_vaciar=True, espera_vacio=-1)
    assert consumidor.confirmados == [] and productor.enviados == []


@con_postgres
def test_si_no_se_puede_guardar_el_error_no_se_confirma(entorno, bd):
    entorno(chunk(A, "texto"))
    consumidor = Consumidor(b"esto no es json")
    with pytest.raises(RuntimeError):
        consumo.ejecutar(consumidor, Productor(entrega=False), hasta_vaciar=True, espera_vacio=-1)
    assert consumidor.confirmados == []


# =================================================================== versión del evento
@con_postgres
def test_no_se_guarda_una_version_distinta_de_la_anunciada(entorno, bd):
    anunciada = entorno(chunk(A, "primera versión"))[A]
    actual = entorno(chunk(A, "segunda versión"))[A]
    cuenta, _, productor = consumir(evento(A, anunciada))
    assert cuenta == {"error": 1}
    assert "otra versión" in productor.enviados[0][2]["motivo"]
    assert bd.execute("SELECT count(*) FROM documento").fetchone() == (0,)
    assert consumir(evento(A, actual, "modificado"))[0] == {"insertado": 1}


@con_postgres
def test_un_evento_sin_checksum_se_acepta(entorno, bd):
    entorno(chunk(A, "texto"))
    assert consumir(evento(A))[0] == {"insertado": 1}


def test_productor_y_consumidor_calculan_el_mismo_checksum():
    """Con el dataset real. Si dejaran de coincidir, se rechazarían todos los eventos."""
    sumas = produccion.checksums_dataset(RAIZ / "data" / "clean" / "chunks_limpios.json")
    docs = consumo.Dataset(RAIZ / "data" / "clean" / "chunks_limpios.json")._cargar()
    assert sumas == {d: v["checksum"] for d, v in docs.items()}


# =================================================================== lo que ya funcionaba
@con_postgres
def test_el_mismo_evento_dos_veces_no_duplica(entorno, bd):
    sumas = entorno(chunk(A, "texto"))
    assert consumir(evento(A, sumas[A]), evento(A, sumas[A]))[0] == {"insertado": 1, "sin_cambios": 1}
    assert consumir(evento(A, tipo="borrado"))[0] == {"borrado": 1}
    assert bd.execute("SELECT estado FROM documento").fetchall() == [("borrado",)]


# =================================================================== reprocesar los errores
class ConsumidorErrores:
    """Entrega los errores y después el aviso de final de partición."""
    def __init__(self, errores, fin=True):
        self.cola = [Mensaje(json.dumps(e).encode()) for e in errores] + ([self.Fin()] if fin else [])
        self.confirmado = False

    class Fin:
        def error(self): return self
        def code(self): return reproceso.KafkaError._PARTITION_EOF

    def poll(self, _): return self.cola.pop(0) if self.cola else None
    def commit(self, asynchronous): self.confirmado = True


reproceso = cargar("reprocesar_errores")


def fallo(original, motivo="motivo"):
    return {"motivo": motivo, "mensaje_original": original if isinstance(original, str)
            else json.dumps(original)}


@pytest.fixture
def mismo_dataset(entorno, monkeypatch):
    """reprocesar_errores importa su propia copia del productor: que lea el dataset de prueba."""
    monkeypatch.setattr(reproceso.produccion, "LIMPIOS", produccion.LIMPIOS)
    return entorno


def test_reprocesar_publica_una_vez_la_version_actual(mismo_dataset):
    sumas = mismo_dataset(chunk(A, "versión corregida"))
    consumidor, productor = ConsumidorErrores([
        fallo(evento(A, "suma antigua")), fallo(evento(A, "otra antigua", "modificado")),
        fallo(evento(B, "x")), fallo(evento("c" * 12, tipo="borrado")), fallo("no es json")]), Productor()
    reproceso.reprocesar(consumidor, productor)
    assert [(v["doc_id"], v["evento"], v["checksum"]) for _, _, v in productor.enviados] == [
        (A, "modificado", sumas[A]), ("c" * 12, "borrado", None)]
    assert all(v["ejecucion"].startswith("reproceso-") for _, _, v in productor.enviados)
    assert consumidor.confirmado


def test_ver_no_publica_ni_confirma(mismo_dataset):
    mismo_dataset(chunk(A, "texto"))
    consumidor, productor = ConsumidorErrores([fallo(evento(A))]), Productor()
    assert len(reproceso.reprocesar(consumidor, productor, ver=True)) == 1
    assert productor.enviados == [] and not consumidor.confirmado


def test_si_kafka_no_confirma_los_errores_siguen_pendientes(mismo_dataset):
    mismo_dataset(chunk(A, "texto"))
    consumidor = ConsumidorErrores([fallo(evento(A))])
    with pytest.raises(RuntimeError):
        reproceso.reprocesar(consumidor, Productor(entrega=False))
    assert not consumidor.confirmado


def test_si_no_se_lee_el_topic_entero_no_se_hace_nada(mismo_dataset):
    mismo_dataset(chunk(A, "texto"))
    consumidor, productor = ConsumidorErrores([fallo(evento(A))], fin=False), Productor()
    with pytest.raises(ConnectionError):
        reproceso.reprocesar(consumidor, productor, espera=0.05)
    assert productor.enviados == [] and not consumidor.confirmado


@con_postgres
def test_recuperacion_completa(mismo_dataset, bd):
    """Un documento falla, se corrige la causa, se reprocesa y acaba en PostgreSQL."""
    sumas = mismo_dataset(chunk(A, "texto con un nulo \x00 dentro"))
    _, _, errores = consumir(evento(A, sumas[A]))
    mismo_dataset(chunk(A, "texto corregido"))
    productor = Productor()
    reproceso.reprocesar(ConsumidorErrores([errores.enviados[0][2]]), productor)
    assert consumir(*[v for _, _, v in productor.enviados])[0] == {"insertado": 1}
    assert bd.execute("SELECT texto, estado FROM documento").fetchone() == ("texto corregido", "procesado")
    assert consumir(*[v for _, _, v in productor.enviados])[0] == {"sin_cambios": 1}


# =================================================================== productor
def test_publicar_solo_guarda_el_estado_si_kafka_confirma(entorno):
    entorno(chunk(A, "texto"))
    with pytest.raises(RuntimeError):
        produccion.publicar(ejecucion="p", productor=Productor(entrega=False))
    assert produccion.hay_pendiente()
    productor = Productor()
    assert produccion.publicar(ejecucion="p", productor=productor)["nuevo"] == 1
    assert len(productor.enviados) == 1 and not produccion.hay_pendiente()
