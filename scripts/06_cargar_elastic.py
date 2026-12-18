"""
06 · Carga de los chunks con sus vectores en Elasticsearch.

El índice NO lo crea este script: se crea antes en Kibana (Dev Tools) pegando
"PUT neae-chunks" + el contenido de elastic/indice_neae_chunks.json. El script solo sube
los datos, así su API key no necesita permisos para crear ni borrar índices.

Entrada : data/vectors/chunks_vectores.jsonl   (salida del 05)
Salida  : documentos en el índice neae-chunks  (1 documento = 1 chunk, _id = chunk_id)
          data/reports/elastic_resumen.json

Es incremental y deja el índice igual que el archivo:
  - los chunks nuevos o con la huella cambiada (texto, título o modelo) se indexan
  - los que no han cambiado no se vuelven a enviar
  - los que ya no están en el archivo se borran del índice
Repetir la carga no duplica nada: el _id de cada documento es su chunk_id.

Configuración (en el .env, NUNCA en el código ni en el repo):
    ES_URL       uno o varios nodos separados por comas (si uno cae, usa otro), p. ej.
                 https://192.168.136.232:9200,https://192.168.136.254:9200,https://192.168.136.247:9200
                 (por defecto http://localhost:9200)
    ES_API_KEY   API key en base64 (la que da Kibana / la API _security/api_key)
    ES_CA_CERT   ruta al http_ca.crt del clúster (está en config/certs/ de cualquier nodo).
                 Con él se verifica el certificado HTTPS en vez de desactivar la verificación
    ES_INDICE    por defecto neae-chunks

Uso:
    python scripts/06_cargar_elastic.py                  # sincroniza el índice con el archivo
    python scripts/06_cargar_elastic.py --probar "¿qué adaptaciones hay para un alumno con TDAH?"
    python scripts/06_cargar_elastic.py --probar "..." --necesidad tdah --hibrida
"""
import argparse
import importlib.util
import json
import os
import time
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
VECTORES = RAIZ / "data" / "vectors" / "chunks_vectores.jsonl"
RESUMEN = RAIZ / "data" / "reports" / "elastic_resumen.json"

LOTE = 500            # documentos por petición bulk
# Campos del jsonl que van al índice (texto_embedding no: es título + texto_contexto, ya están)
CAMPOS = ["chunk_id", "doc_id", "documento", "titulo_documento", "url", "origen",
          "tipo_necesidad", "nombre_necesidad", "subtipo", "tipo_documento", "organismo",
          "publico", "sensible", "secciones", "paginas", "texto", "texto_contexto", "n_tokens",
          "imagen", "grupo", "parte", "partes_total", "anterior", "siguiente",
          "huella", "modelo", "dimensiones", "embedding"]


# ---------------------------------------------------------------- conexión
def conectar():
    """Cliente de Elasticsearch con la configuración del .env (API key, nunca usuario/contraseña)."""
    from elasticsearch import Elasticsearch
    try:
        from dotenv import load_dotenv
        load_dotenv(RAIZ / ".env")
    except ImportError:
        pass
    url = os.getenv("ES_URL", "http://localhost:9200")
    nodos = [u.strip() for u in url.split(",") if u.strip()]
    opciones = {"request_timeout": 60, "retry_on_timeout": True, "max_retries": 3}
    if os.getenv("ES_API_KEY"):
        opciones["api_key"] = os.getenv("ES_API_KEY")
    if os.getenv("ES_CA_CERT"):
        opciones["ca_certs"] = os.getenv("ES_CA_CERT")
    es = Elasticsearch(nodos, **opciones)
    try:
        info = es.info()
    except Exception as e:
        raise SystemExit(f"No se puede conectar con Elasticsearch en {url}: {e}")
    print(f"Conectado a {url} · Elasticsearch {info['version']['number']} "
          f"· clúster {info['cluster_name']}")
    return es


def nombre_indice():
    return os.getenv("ES_INDICE", "neae-chunks")


# ---------------------------------------------------------------- índice
def comprobar_indice(es, indice):
    """El índice tiene que existir (se crea en Kibana). Devuelve las dimensiones del embedding."""
    if not es.indices.exists(index=indice):
        raise SystemExit(f"El índice {indice} no existe. Créalo en Kibana > Dev Tools con\n"
                         f"  PUT {indice}\n  + el contenido de elastic/indice_neae_chunks.json")
    # si indice es un alias (neae-chunks -> neae-chunks-v2), la respuesta viene con el nombre real
    mapeos = es.indices.get_mapping(index=indice)
    if len(mapeos) != 1:
        raise SystemExit(f"{indice} apunta a {len(mapeos)} índices ({', '.join(mapeos)}): "
                         "tiene que ser uno solo para poder escribir en él")
    real, mapeo = next(iter(mapeos.items()))
    if real != indice:
        print(f"{indice} es un alias de {real}")
    props = mapeo["mappings"].get("properties", {})
    if props.get("embedding", {}).get("type") != "dense_vector":
        raise SystemExit(f"El índice {indice} no tiene el campo embedding como dense_vector: "
                         f"revisa que se creó con elastic/indice_neae_chunks.json")
    dims = props["embedding"]["dims"]
    print(f"Índice {indice} encontrado ({dims} dimensiones)")
    return dims


# ---------------------------------------------------------------- lectura
def leer_vectores(ruta=None):
    filas = {}
    with open(ruta or VECTORES, encoding="utf-8") as f:
        for linea in f:
            if linea.strip():
                fila = json.loads(linea)
                filas[fila["chunk_id"]] = fila
    return filas


def huellas_en_indice(es, indice):
    """{chunk_id: huella} de lo que ya hay en el índice (sin traer los vectores)."""
    from elasticsearch.helpers import scan
    return {h["_id"]: h["_source"].get("huella")
            for h in scan(es, index=indice, query={"query": {"match_all": {}}},
                          _source=["huella"], size=1000)}


def documento(fila, ahora):
    doc = {k: fila.get(k) for k in CAMPOS}
    doc["sensible"] = None if doc["sensible"] is None else str(doc["sensible"])
    doc["cargado_en"] = ahora
    return doc


def acciones(filas, indexar, borrar, indice, ahora):
    for cid in indexar:
        yield {"_op_type": "index", "_index": indice, "_id": cid, "_source": documento(filas[cid], ahora)}
    for cid in borrar:
        yield {"_op_type": "delete", "_index": indice, "_id": cid}


# ---------------------------------------------------------------- carga
def cargar():
    from elasticsearch.helpers import streaming_bulk
    inicio = time.time()
    es, indice = conectar(), nombre_indice()
    dims = comprobar_indice(es, indice)

    filas = leer_vectores()
    if not filas:
        raise SystemExit(f"{VECTORES} está vacío: ejecuta antes el 05")
    malos = [c for c, f in filas.items() if len(f.get("embedding") or []) != dims]
    if malos:
        raise SystemExit(f"{len(malos)} vectores no tienen {dims} dimensiones (p. ej. {malos[0]})")

    en_indice = huellas_en_indice(es, indice)
    indexar = [c for c, f in filas.items() if en_indice.get(c) != f.get("huella")]
    borrar = [c for c in en_indice if c not in filas]
    print(f"{len(filas)} chunks en el archivo · {len(en_indice)} en el índice\n"
          f"  a indexar: {len(indexar)} · sin cambios: {len(filas) - len(indexar)} · a borrar: {len(borrar)}")

    ahora = datetime.now().astimezone().isoformat(timespec="seconds")
    errores = []
    for ok, item in streaming_bulk(es, acciones(filas, indexar, borrar, indice, ahora),
                                   chunk_size=LOTE, raise_on_error=False, max_retries=3):
        if not ok:
            op, detalle = next(iter(item.items()))
            if not (op == "delete" and detalle.get("status") == 404):   # ya no estaba: da igual
                errores.append(detalle)
    for e in errores[:5]:
        print(f"  ✗ {e.get('_id')}: {e.get('error')}")

    es.indices.refresh(index=indice)
    total = es.count(index=indice)["count"]
    resumen = {"fecha": ahora, "indice": indice, "chunks_archivo": len(filas), "chunks_indice": total,
               "indexados": len(indexar) - len(errores), "borrados": len(borrar), "errores": len(errores),
               "segundos": round(time.time() - inicio, 1)}
    RESUMEN.parent.mkdir(parents=True, exist_ok=True)
    RESUMEN.write_text(json.dumps(resumen, ensure_ascii=False, indent=2), encoding="utf-8")
    if errores or total != len(filas):
        raise SystemExit(f"✗ La carga no cuadra: {total} en el índice, {len(filas)} en el archivo, "
                         f"{len(errores)} errores")
    print(f"✓ {indice}: {total} chunks ({resumen['segundos']} s)")
    return resumen


# ---------------------------------------------------------------- búsqueda de prueba
def modelo_05():
    """Reutiliza cargar_modelo y codificar_consulta del 05: mismo modelo y mismo prompt."""
    spec = importlib.util.spec_from_file_location("emb", RAIZ / "scripts" / "05_embeddings.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def probar(pregunta, necesidad=None, hibrida=False, k=5):
    es, indice = conectar(), nombre_indice()
    emb = modelo_05()
    vector = emb.codificar_consulta(emb.cargar_modelo(), pregunta)
    filtro = [{"term": {"tipo_necesidad": necesidad}}] if necesidad else []

    cuerpo = {"knn": {"field": "embedding", "query_vector": vector, "k": k,
                      "num_candidates": max(50, k * 10), "filter": filtro},
              "size": k, "_source": ["chunk_id", "titulo_documento", "tipo_necesidad",
                                     "secciones", "texto", "url"]}
    if hibrida:   # vector + palabras clave (BM25): las puntuaciones se suman
        cuerpo["query"] = {"bool": {"must": [{"multi_match": {
            "query": pregunta, "fields": ["texto", "titulo_documento^2", "secciones"]}}],
            "filter": filtro}}
    r = es.search(index=indice, **cuerpo)

    modo = "híbrida" if hibrida else "vectorial"
    print(f"\nPregunta: {pregunta}  [{modo}{', ' + necesidad if necesidad else ''}]\n")
    for h in r["hits"]["hits"]:
        s = h["_source"]
        print(f"{h['_score']:.3f}  {s['chunk_id']}  [{s['tipo_necesidad']}]  {s['titulo_documento']}")
        print(f"       {s.get('secciones') or '-'}")
        print(f"       {s['texto'][:160].replace(chr(10), ' ')}...")
        if s.get("url"):
            print(f"       {s['url']}")
        print()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Carga los chunks con sus vectores en Elasticsearch")
    p.add_argument("--probar", metavar="PREGUNTA", help="búsqueda de prueba contra el índice")
    p.add_argument("--necesidad", help="con --probar: filtra por tipo_necesidad (p. ej. tdah)")
    p.add_argument("--hibrida", action="store_true", help="con --probar: vector + palabras clave")
    p.add_argument("-k", type=int, default=5, help="resultados de --probar")
    a = p.parse_args()
    if a.probar:
        probar(a.probar, a.necesidad, a.hibrida, a.k)
    else:
        cargar()