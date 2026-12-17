"""
test_api.py · Pruebas de la API sin GPU ni Elasticsearch (modelos y Elastic falsos).

  pip install pytest httpx
  pytest api/test_api.py -q
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest
from fastapi.testclient import TestClient

from buscador import Buscador
from config import Config
from main import crear_app

CLAVE = "clave-de-prueba"
CFG = Config(es_nodos=("http://falso:9200",), es_api_key="", es_ca_cert="", es_indice="neae-chunks",
             api_clave=CLAVE, api_origenes=(), reranker_modelo="falso", reranker_umbral=0.9,
             candidatos=3)


class ElasticFalso:
    def __init__(self):
        self.ultima = None

    def search(self, index, **cuerpo):
        self.ultima = cuerpo
        self.todas = getattr(self, "todas", []) + [cuerpo]
        if "aggs" in cuerpo and "periodos" in cuerpo["aggs"]:
            return {"hits": {"total": {"value": 120}},
                    "aggregations": {"documentos": {"value": 9}, "periodos": {"buckets": [
                        {"key": 1, "key_as_string": "2026-11", "doc_count": 40,
                         "documentos": {"value": 3},
                         "grupos": {"buckets": [{"key": "tea", "doc_count": 40,
                                                 "documentos": {"value": 3}}]}},
                        {"key": 2, "key_as_string": "2026-12", "doc_count": 80,
                         "documentos": {"value": 6},
                         "grupos": {"buckets": [{"key": "tdah", "doc_count": 80,
                                                 "documentos": {"value": 6}}]}}]}}}
        if "aggs" in cuerpo and "grupos" in cuerpo["aggs"]:
            return {"hits": {"total": {"value": 120}},
                    "aggregations": {"documentos": {"value": 9}, "grupos": {"buckets": [
                        {"key": "tdah", "doc_count": 80, "documentos": {"value": 6}},
                        {"key": "tea", "doc_count": 40, "documentos": {"value": 3}}]}}}
        if "aggs" in cuerpo:
            return {"aggregations": {"tipos": {"buckets": [
                {"key": "tdah", "doc_count": 37, "nombre": {"buckets": [{"key": "TDAH"}]}}]}}}
        hits = [{"_score": 0.8 - i / 10, "_source": {
            "chunk_id": f"doc-c000{i}", "doc_id": "doc", "titulo_documento": "Guía",
            "tipo_necesidad": "tdah", "paginas": [i + 1], "texto": f"texto {i}",
            "texto_contexto": f"contexto {i}"}} for i in range(3)]
        return {"hits": {"hits": hits}}

    def count(self, index):
        return {"count": 2863}


class RerankerFalso:
    def __init__(self, notas):
        self.notas = notas

    def puntuar(self, pregunta, textos):
        return self.notas[:len(textos)]


def cliente(notas=(0.2, 0.95, 0.5)):
    es = ElasticFalso()
    b = Buscador(CFG, es, lambda p: [0.0] * 1024, RerankerFalso(list(notas)))
    return TestClient(crear_app(buscador=b, cfg=CFG)), es


def test_salud_sin_clave():
    with cliente()[0] as c:
        r = c.get("/salud")
    assert r.status_code == 200 and r.json()["chunks"] == 2863


def test_buscar_exige_clave():
    with cliente()[0] as c:
        assert c.post("/buscar", json={"pregunta": "hola que tal"}).status_code == 401
        r = c.post("/buscar", json={"pregunta": "hola que tal"}, headers={"X-API-Key": "mala"})
        assert r.status_code == 401


def test_buscar_reordena_y_decide():
    c, es = cliente()
    with c:
        r = c.post("/buscar", json={"pregunta": "¿pautas TDAH?", "k": 2, "tipo_necesidad": "tdah"},
                   headers={"X-API-Key": CLAVE})
    d = r.json()
    assert r.status_code == 200
    assert [f["chunk_id"] for f in d["fragmentos"]] == ["doc-c0001", "doc-c0002"]   # orden del reranker
    assert d["hay_respuesta"] is True and d["puntuacion_max"] == 0.95
    assert es.ultima["knn"]["filter"] == [{"term": {"tipo_necesidad": "tdah"}}]
    assert "embedding" not in es.ultima["source"]


def test_sin_respuesta_por_debajo_del_umbral():
    with cliente(notas=(0.1, 0.3, 0.2))[0] as c:
        d = c.post("/buscar", json={"pregunta": "receta de paella"},
                   headers={"X-API-Key": CLAVE}).json()
    assert d["hay_respuesta"] is False and len(d["fragmentos"]) == 3


@pytest.mark.parametrize("cuerpo", [{"pregunta": "ab"}, {"pregunta": "hola que tal", "k": 50},
                                    {"pregunta": "hola que tal", "tipo_necesidad": "x' OR 1=1"}])
def test_valida_entrada(cuerpo):
    with cliente()[0] as c:
        assert c.post("/buscar", json=cuerpo, headers={"X-API-Key": CLAVE}).status_code == 422


def test_necesidades():
    with cliente()[0] as c:
        r = c.get("/necesidades", headers={"X-API-Key": CLAVE})
    assert r.json() == [{"tipo_necesidad": "tdah", "chunks": 37, "nombre": "TDAH"}]


def test_palabras_clave_usa_bm25_con_filtros():
    c, es = cliente()
    with c:
        r = c.post("/buscar", json={"pregunta": "protocolo SAAC", "modo": "palabras_clave",
                                    "tipo_documento": "protocolo", "organismo": "gobierno_vasco"},
                   headers={"X-API-Key": CLAVE})
    assert r.status_code == 200
    consulta = es.ultima["query"]["bool"]
    assert consulta["must"][0]["multi_match"]["fuzziness"] == "AUTO"
    assert {"term": {"tipo_documento": "protocolo"}} in consulta["filter"]
    assert {"term": {"organismo": "gobierno_vasco"}} in consulta["filter"]
    assert "knn" not in es.ultima                       # sin embedding en este modo


def test_hibrida_junta_las_dos_busquedas_sin_repetir():
    c, es = cliente(notas=(0.9, 0.8, 0.7))
    with c:
        d = c.post("/buscar", json={"pregunta": "pautas TDAH aula", "modo": "hibrida", "k": 10},
                   headers={"X-API-Key": CLAVE}).json()
    assert {"knn" in b for b in es.todas} == {True, False}     # una kNN y una BM25
    ids = [f["chunk_id"] for f in d["fragmentos"]]
    assert len(ids) == len(set(ids)) == 3               # los mismos 3 chunks, sin repetir


def test_filtro_por_fecha():
    c, es = cliente()
    with c:
        c.post("/buscar", json={"pregunta": "pautas TDAH", "desde": "2026-12-01"},
               headers={"X-API-Key": CLAVE})
    assert {"range": {"cargado_en": {"gte": "2026-12-01"}}} in es.ultima["knn"]["filter"]


def test_estadisticas():
    c, es = cliente()
    with c:
        r = c.get("/estadisticas", params={"campo": "tipo_necesidad"},
                  headers={"X-API-Key": CLAVE})
        malo = c.get("/estadisticas", params={"campo": "texto"}, headers={"X-API-Key": CLAVE})
    d = r.json()
    assert d["total_documentos"] == 9 and d["grupos"][0] == {"valor": "tdah", "fragmentos": 80,
                                                              "documentos": 6}
    assert es.ultima["aggs"]["grupos"]["aggs"]["documentos"] == {"cardinality": {"field": "doc_id"}}
    assert malo.status_code == 422                       # solo campos permitidos


def test_estadisticas_con_fechas():
    c, es = cliente()
    with c:
        r = c.get("/estadisticas", params={"campo": "organismo", "desde": "2026-12-01",
                                           "hasta": "2026-12-31"}, headers={"X-API-Key": CLAVE})
        al_reves = c.get("/estadisticas", params={"desde": "2026-12-31", "hasta": "2026-12-01"},
                         headers={"X-API-Key": CLAVE})
        mala = c.get("/estadisticas", params={"desde": "ayer"}, headers={"X-API-Key": CLAVE})
    assert r.status_code == 200
    assert {"range": {"cargado_en": {"gte": "2026-12-01", "lte": "2026-12-31"}}} in \
        es.ultima["query"]["bool"]["filter"]
    assert al_reves.status_code == 422 and mala.status_code == 422


def test_buscar_rango_de_fechas_al_reves():
    with cliente()[0] as c:
        r = c.post("/buscar", json={"pregunta": "pautas TDAH", "desde": "2026-12-31",
                                    "hasta": "2026-12-01"}, headers={"X-API-Key": CLAVE})
    assert r.status_code == 422


def test_evolucion_por_mes_y_necesidad():
    c, es = cliente()
    with c:
        r = c.get("/evolucion", params={"intervalo": "month", "campo": "tipo_necesidad",
                                        "desde": "2026-11-01", "organismo": "gobierno_vasco"},
                  headers={"X-API-Key": CLAVE})
    d = r.json()
    assert r.status_code == 200
    assert [p["periodo"] for p in d["periodos"]] == ["2026-11", "2026-12"]
    assert d["periodos"][1] == {"periodo": "2026-12", "fragmentos": 80, "documentos": 6,
                                "grupos": [{"valor": "tdah", "fragmentos": 80, "documentos": 6}]}
    hist = es.ultima["aggs"]["periodos"]
    assert hist["date_histogram"]["field"] == "cargado_en"
    assert hist["date_histogram"]["calendar_interval"] == "month"
    # los límites van en el formato del intervalo (con la fecha completa ES daba 400)
    assert hist["date_histogram"]["extended_bounds"] == {"min": "2026-11"}
    assert hist["aggs"]["grupos"]["terms"]["field"] == "tipo_necesidad"
    filtro = es.ultima["query"]["bool"]["filter"]
    assert {"term": {"organismo": "gobierno_vasco"}} in filtro
    assert {"range": {"cargado_en": {"gte": "2026-11-01"}}} in filtro


def test_evolucion_limites_en_formato_del_intervalo():
    for intervalo, esperado in (("year", "2020"), ("month", "2020-01"), ("day", "2020-01-01")):
        c, es = cliente()
        with c:
            c.get("/evolucion", params={"intervalo": intervalo, "desde": "2020-01-01",
                                        "hasta": "2026-12-31"}, headers={"X-API-Key": CLAVE})
        limites = es.ultima["aggs"]["periodos"]["date_histogram"]["extended_bounds"]
        assert limites["min"] == esperado and len(limites["max"]) == len(esperado)


def test_evolucion_valida_parametros():
    with cliente()[0] as c:
        for params in ({"intervalo": "trimestre"}, {"campo": "texto"}):
            assert c.get("/evolucion", params=params,
                         headers={"X-API-Key": CLAVE}).status_code == 422
        assert c.get("/evolucion").status_code == 401


def test_preguntar_exige_clave():
    with cliente()[0] as c:
        assert c.post("/preguntar", json={"pregunta": "¿qué es la dislexia?"}).status_code == 401


def test_no_arranca_sin_clave():
    with pytest.raises(RuntimeError):
        crear_app(buscador=object(), cfg=CFG.__class__(**{**CFG.__dict__, "api_clave": ""}))


# ---------------------------------------------------------------- límite de peticiones
def test_limite_de_peticiones_por_usuario():
    """A partir de la petición N+1 en un minuto: 429 con Retry-After; otro usuario sigue."""
    cfg = CFG.__class__(**{**CFG.__dict__, "limite_buscar": 3, "limite_global_factor": 5})
    b = Buscador(cfg, ElasticFalso(), lambda p: [0.0] * 1024, RerankerFalso([0.2, 0.95, 0.5]))
    with TestClient(crear_app(buscador=b, cfg=cfg)) as cliente:
        _limite_por_usuario(cliente)


def _limite_por_usuario(cliente):
    cab = {"X-API-Key": CLAVE, "X-Usuario": "docente-1"}
    codigos = [cliente.post("/buscar", json={"pregunta": "dislexia"}, headers=cab).status_code
               for _ in range(4)]
    assert codigos == [200, 200, 200, 429]
    r = cliente.post("/buscar", json={"pregunta": "dislexia"}, headers=cab)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
    otro = cliente.post("/buscar", json={"pregunta": "dislexia"},
                        headers={"X-API-Key": CLAVE, "X-Usuario": "docente-2"})
    assert otro.status_code == 200


def test_limite_global_aunque_cambie_de_usuario():
    """Cambiar X-Usuario en cada petición no da cupo infinito: hay un límite por clave e IP."""
    cfg = CFG.__class__(**{**CFG.__dict__, "limite_buscar": 2, "limite_global_factor": 2})
    b = Buscador(cfg, ElasticFalso(), lambda p: [0.0] * 1024, RerankerFalso([0.2, 0.95, 0.5]))
    with TestClient(crear_app(buscador=b, cfg=cfg)) as cliente:
        codigos = [cliente.post("/buscar", json={"pregunta": "dislexia"},
                                headers={"X-API-Key": CLAVE, "X-Usuario": f"u{i}"}).status_code
                   for i in range(5)]
    assert codigos == [200, 200, 200, 200, 429]


def test_ventana_deslizante():
    from limite import LimitePeticiones
    ahora = [0.0]
    limite = LimitePeticiones(2, ventana=60, reloj=lambda: ahora[0])
    assert limite.permitir("a")[0] and limite.permitir("a")[0]
    ok, espera = limite.permitir("a")
    assert not ok and espera == 60
    ahora[0] = 61
    assert limite.permitir("a")[0]
