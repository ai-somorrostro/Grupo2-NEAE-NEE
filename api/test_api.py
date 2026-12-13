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


def test_preguntar_exige_clave():
    with cliente()[0] as c:
        assert c.post("/preguntar", json={"pregunta": "¿qué es la dislexia?"}).status_code == 401


def test_no_arranca_sin_clave():
    with pytest.raises(RuntimeError):
        crear_app(buscador=object(), cfg=CFG.__class__(**{**CFG.__dict__, "api_clave": ""}))
