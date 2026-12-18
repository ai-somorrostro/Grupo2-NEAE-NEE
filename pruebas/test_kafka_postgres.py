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
    ruta, catalogo = tmp_path / "chunks_limpios.json", tmp_path / "catalogo.csv"
    monkeypatch.setattr(produccion, "LIMPIOS", ruta)
    monkeypatch.setattr(produccion.checksums_dataset, "__defaults__", (ruta, catalogo))
    monkeypatch.setattr(produccion, "ESTADO_KAFKA", tmp_path / "estado_kafka.json")
    monkeypatch.setattr(consumo.Dataset.__init__, "__defaults__", (ruta, catalogo))

    def escribir(*chunks, revisado=()):
        ruta.write_text(json.dumps(chunks, ensure_ascii=False), encoding="utf-8")
        catalogo.write_text("\n".join(["documento,etapas,licencia,licencia_url,revisado_por", *revisado]),
                            encoding="utf-8")
        return produccion.checksums_dataset()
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
    """Con el dataset y el catálogo reales. Si no coincidieran, se rechazarían todos los eventos."""
    sumas = produccion.checksums_dataset()
    assert len(sumas) > 100
    assert sumas == {d: v["checksum"] for d, v in consumo.Dataset()._cargar().items()}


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


reproceso, verificacion = cargar("reprocesar_errores"), cargar("verificar_postgres")


def fallo(original, motivo="motivo"):
    return {"motivo": motivo, "mensaje_original": original if isinstance(original, str)
            else json.dumps(original)}


@pytest.fixture
def mismo_dataset(entorno, monkeypatch):
    """reprocesar_errores importa su propia copia del productor: que lea el dataset de prueba."""
    for modulo in (reproceso.produccion, verificacion.produccion):
        monkeypatch.setattr(modulo, "LIMPIOS", produccion.LIMPIOS)
        monkeypatch.setattr(modulo.checksums_dataset, "__defaults__",
                            produccion.checksums_dataset.__defaults__)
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


# =================================================================== versiones
GUIA = "guias/tdah.pdf"


def versiones(bd):
    return bd.execute("SELECT version, texto, vigente_hasta IS NULL FROM documento_version "
                      "WHERE ruta_origen = %s ORDER BY version", (GUIA,)).fetchall()


@con_postgres
@pytest.mark.parametrize("orden", [(0, 1), (1, 0)])
def test_si_cambia_el_archivo_hay_una_sola_version_vigente(entorno, bd, orden):
    """Archivo sustituido: borrado del doc_id antiguo y nuevo del actual, en cualquier orden."""
    sumas = entorno(chunk(A, "texto de 2024", documento=GUIA))
    consumir(evento(A, sumas[A]))
    sumas = entorno(chunk(B, "texto de 2026", documento=GUIA))
    eventos = [evento(A, tipo="borrado"), evento(B, sumas[B])]
    consumir(*[eventos[i] for i in orden])
    assert versiones(bd) == [(1, "texto de 2024", False), (2, "texto de 2026", True)]
    assert bd.execute("SELECT doc_id, estado FROM documento ORDER BY doc_id").fetchall() == [
        (A, "borrado"), (B, "procesado")]


@con_postgres
def test_si_solo_cambia_el_texto_limpio_se_conserva_el_anterior(entorno, bd):
    for texto in ("primera limpieza", "segunda limpieza"):
        consumir(evento(A, entorno(chunk(A, texto, documento=GUIA))[A], "modificado"))
    assert versiones(bd) == [(1, "primera limpieza", False), (2, "segunda limpieza", True)]


@con_postgres
def test_un_documento_borrado_no_tiene_version_vigente_y_puede_volver(entorno, bd):
    sumas = entorno(chunk(A, "texto", documento=GUIA))
    consumir(evento(A, sumas[A]), evento(A, tipo="borrado"))
    assert versiones(bd) == [(1, "texto", False)]
    consumir(evento(A, sumas[A]))
    assert versiones(bd) == [(1, "texto", False), (2, "texto", True)]


# =================================================================== etapas, licencias y etiquetas
@con_postgres
def test_las_etiquetas_llegan_a_postgres_sin_crear_version(entorno, bd):
    antes = entorno(chunk(A, "texto", documento=GUIA))
    consumir(evento(A, antes[A]))
    assert bd.execute("SELECT l.nombre FROM documento d JOIN licencia l ON l.id = d.licencia_id"
                      ).fetchall() == [("Sin determinar",)]
    despues = entorno(chunk(A, "texto", documento=GUIA, sensible=True, tipo_necesidad="tea"),
                      revisado=[f"{GUIA},Secundaria; Primaria,CC BY 4.0,https://cc.org,Ana"])
    assert antes != despues
    assert consumir(evento(A, despues[A], "modificado"))[0] == {"actualizado": 1}
    assert bd.execute("SELECT d.sensible, l.nombre, l.url FROM documento d "
                      "JOIN licencia l ON l.id = d.licencia_id").fetchone() == (True, "CC BY 4.0", "https://cc.org")
    assert bd.execute("SELECT e.nombre FROM documento_etapa JOIN etapa_educativa e ON e.id = etapa_id "
                      "ORDER BY 1").fetchall() == [("Primaria",), ("Secundaria",)]
    assert bd.execute("SELECT codigo FROM documento_dificultad JOIN dificultad ON id = dificultad_id"
                      ).fetchall() == [("tea",)]
    assert len(versiones(bd)) == 1


@pytest.mark.parametrize("fila, aviso", [
    ("x.pdf,Universidad,,,Ana", "desconocidas"), ("x.pdf,Primaria,,,", "revisado_por"),
    ("x.pdf,,CC BY,,", "revisado_por")])
def test_un_catalogo_mal_rellenado_se_rechaza(entorno, fila, aviso):
    with pytest.raises(ValueError, match=aviso):
        entorno(chunk(A, "texto"), revisado=[fila])


def test_las_etapas_de_la_base_son_las_del_catalogo():
    sql = (RAIZ / "postgres" / "init" / "01_esquema.sql").read_text(encoding="utf-8")
    assert all(f"('{e}')" in sql for e in sys.modules["documentos"].ETAPAS)


def test_preparar_el_catalogo_no_pisa_lo_revisado():
    spec = importlib.util.spec_from_file_location("preparar", RAIZ / "scripts" / "preparar_catalogo.py")
    preparar = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(preparar)
    chunks = [chunk(A, "Para Primaria y la ESO. © 2024 UNICEF", documento=GUIA)]
    nuevas = preparar.preparar(chunks, chunks, {})
    assert nuevas[0]["etapas"] == "" and nuevas[0]["etapas_mencionadas"] == "Primaria; Secundaria"
    assert "UNICEF" in nuevas[0]["licencia_mencionada"]
    revisada = nuevas[0] | {"etapas": "Infantil", "revisado_por": "Ana"}
    assert preparar.preparar(chunks, chunks, {GUIA: revisada}) == [revisada]


# =================================================================== migración y verificación
@con_postgres
def test_la_migracion_conserva_los_datos_y_se_puede_repetir(monkeypatch):
    """Parte del esquema que hay en el servidor, con documentos dentro."""
    esquema, init = "prueba_" + uuid.uuid4().hex[:8], RAIZ / "postgres" / "init"
    with psycopg.connect(URI, autocommit=True) as admin:
        admin.execute(f"CREATE SCHEMA {esquema}")
        try:
            with psycopg.connect(URI, autocommit=True, options=f"-c search_path={esquema}") as conn:
                conn.execute((init / "01_esquema.sql").read_text(encoding="utf-8"))
                conn.execute("INSERT INTO fuente (nombre) VALUES ('gobierno_vasco')")
                for doc_id, ruta, estado in ((A, GUIA, "borrado"), (B, GUIA, "procesado"),
                                             ("c" * 12, "otra.pdf", "procesado")):
                    conn.execute("INSERT INTO documento (doc_id, fuente_id, ruta_origen, titulo, texto, n_chunks,"
                                 " n_palabras, checksum, estado) VALUES (%s, 1, %s, 't', %s, 1, 1, %s, %s)",
                                 (doc_id, ruta, f"texto {doc_id[0]}", "0" * 64, estado))
                migracion = (init / "02_versiones_y_catalogos.sql").read_text(encoding="utf-8")
                for _ in range(2):
                    conn.execute(migracion)
                    assert versiones(conn) == [(1, "texto a", False), (2, "texto b", True)]
                    assert conn.execute("SELECT count(*) FROM documento_version").fetchone() == (3,)
                    assert conn.execute("SELECT count(*) FROM documento d JOIN licencia l ON l.id = licencia_id "
                                        "WHERE l.nombre = 'Sin determinar'").fetchone() == (3,)
        finally:
            admin.execute(f"DROP SCHEMA {esquema} CASCADE")


@con_postgres
def test_verificar_recupera_lo_que_kafka_perdio(mismo_dataset, bd):
    """El productor lo dio todo por publicado, pero a PostgreSQL no llegó lo último."""
    viejo = mismo_dataset(chunk(A, "antiguo"), chunk("c" * 12, "se retirará"))
    consumir(evento(A, viejo[A]), evento("c" * 12, viejo["c" * 12]))
    mismo_dataset(chunk(A, "actual"), chunk(B, "nunca llegó"))
    productor = Productor()
    motivos = {d: m for d, _, _, m in verificacion.verificar(bd, reparar=True, productor=productor)}
    assert motivos == {A: "anticuado", B: "falta", "c" * 12: "sobra"}
    consumir(*[v for _, _, v in productor.enviados])
    assert verificacion.verificar(bd) == []


def test_verificar_no_borra_todo_si_el_dataset_esta_vacio():
    with pytest.raises(ValueError):
        verificacion.comparar({}, {A: ("x", "procesado")})


@con_postgres
def test_el_dataset_real_entero(bd, monkeypatch):
    """Los documentos de verdad entran todos, y al repetirlos no cambia nada."""
    sumas = produccion.checksums_dataset()
    eventos = [evento(d, s) for d, s in sumas.items()]
    assert consumir(*eventos)[0] == {"insertado": len(sumas)}
    assert consumir(*eventos)[0] == {"sin_cambios": len(sumas)}
    assert verificacion.verificar(bd) == []
    assert bd.execute("SELECT count(*) FROM documento_version WHERE vigente_hasta IS NULL"
                      ).fetchone() == (len(sumas),)


# =================================================================== varios consumidores a la vez
@con_postgres
def test_tres_consumidores_a_la_vez_guardan_todo_sin_duplicar(bd, monkeypatch):
    """Como con docker compose --scale: cada uno con su conexión y su parte de los documentos."""
    import threading
    docs = consumo.Dataset()._cargar()
    esquema = bd.execute("SELECT current_schema()").fetchone()[0]
    conexiones = [psycopg.connect(URI, autocommit=True, options=f"-c search_path={esquema}")
                  for _ in range(3)]
    partes = [list(docs)[i::3] for i in range(3)]
    fallos = []

    def consumidor(i):
        try:
            dataset = consumo.Dataset()                # cada consumidor carga el suyo
            for doc_id in partes[i]:
                consumo.guardar(conexiones[i], dataset, evento(doc_id, docs[doc_id]["checksum"]))
        except Exception as e:  # noqa: BLE001
            fallos.append(e)

    hilos = [threading.Thread(target=consumidor, args=(i,)) for i in range(3)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    for c in conexiones:
        c.close()
    assert fallos == []
    assert bd.execute("SELECT count(*), docs_nuevos FROM ejecucion GROUP BY docs_nuevos").fetchall() == [(1, len(docs))]
    assert bd.execute("SELECT count(*) FROM documento_version WHERE vigente_hasta IS NULL").fetchone() == (len(docs),)
    for tabla, clave in (("fuente", "nombre"), ("licencia", "nombre"), ("dificultad", "codigo")):
        assert bd.execute(f"SELECT count(*) = count(DISTINCT {clave}) FROM {tabla}").fetchone() == (True,)
