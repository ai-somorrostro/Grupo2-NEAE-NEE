# Consultas a Elasticsearch del proyecto

Todas las consultas que hace el proyecto, en el formato de la consola de Kibana
(*Dev Tools*), para poder probarlas a mano. Las de búsqueda son las mismas que
construye la API en [`api/buscador.py`](../api/buscador.py); las de historial y scraping
son las que usan los dashboards.

Índices:

| Índice | Qué guarda | Quién escribe |
|---|---|---|
| `neae-chunks-v2` | Fragmentos de las guías con su embedding (1024 dimensiones, pplx-embed) | `scripts/06_cargar_elastic.py` y el flujo de Prefect |
| `neae-consultas-activo` | Historial de preguntas del chatbot (sin datos personales) | chatbot → Logstash :8081 |
| `neae-casos-*` | Casos de uso que envían los docentes | Kafka → Logstash :8080 |
| `scraping-neae` (alias, un índice por día) | Logs del scraping diario | Prefect → Logstash :8082 |

---

## 1. Búsquedas del chatbot (`neae-chunks-v2`)

### 1.1 Semántica (kNN)

La pregunta se convierte en vector con el mismo modelo que los fragmentos y se buscan los
más cercanos. `num_candidates` es 10 veces `k`; después el reranker reordena.

```json
POST neae-chunks-v2/_search
{
  "knn": {
    "field": "embedding",
    "query_vector": [0.012, -0.034, "... 1024 números ..."],
    "k": 20,
    "num_candidates": 200,
    "filter": [ { "term": { "tipo_necesidad": "tdah" } } ]
  },
  "_source": { "excludes": ["embedding"] },
  "size": 20
}
```

### 1.2 Por palabras clave (BM25, con erratas)

Para siglas y nombres exactos (SAAC, PTI, nombres de protocolos). El título y el nombre de la
necesidad pesan el doble. `fuzziness: AUTO` acepta una o dos letras cambiadas.

```json
POST neae-chunks-v2/_search
{
  "query": {
    "bool": {
      "must": [{
        "multi_match": {
          "query": "protocolo SAAC",
          "fields": ["texto", "titulo_documento^2", "secciones^1.5", "nombre_necesidad^2"],
          "fuzziness": "AUTO",
          "prefix_length": 2
        }
      }],
      "filter": [ { "term": { "tipo_documento": "protocolo" } } ]
    }
  },
  "_source": { "excludes": ["embedding"] },
  "size": 20
}
```

### 1.2 bis Consulta combinada: TDAH en primaria sin protocolos (`should`, `must_not`, `highlight`, `match_phrase` + `slop`)

**Pregunta que responde:** ¿Qué guías hablan de adaptaciones en el aula para TDAH, dando prioridad a primaria y sin contar protocolos?

```json
POST neae-chunks-v2/_search
{
  "size": 10,
  "_source": { "excludes": ["embedding"] },
  "query": {
    "bool": {
      "must": [
        {
          "match_phrase": {
            "texto": { "query": "con TDAH", "slop": 2 }
          }
        }
      ],
      "should": [
        { "match": { "secciones": { "query": "primaria", "boost": 3 } } },
        { "match": { "titulo_documento": { "query": "TDAH primaria", "boost": 2 } } },
        { "match": { "texto_contexto": { "query": "primaria", "boost": 2 } } }
      ],
      "must_not": [
        { "term": { "tipo_documento": "protocolo" } }
      ],
      "filter": [
        { "term": { "tipo_necesidad": "tdah" } }
      ],
      "minimum_should_match": 0
    }
  },
  "highlight": {
    "fields": {
      "texto": {},
      "titulo_documento": {},
      "secciones": {}
    },
    "pre_tags": ["<mark>"],
    "post_tags": ["</mark>"]
  }
}
```

**Cómo se lee la consulta:**

- `must` + `match_phrase` + `slop: 2`: exige que aparezca la frase «con TDAH», permitiendo hasta dos palabras intercaladas. Así se buscan frases y no solo términos sueltos.
- `should`: no excluye documentos, pero da más puntuación a los que mencionan primaria en `secciones`, en el título o en el contexto. Por eso los resultados de primaria suben en el orden.
- `must_not`: excluye los documentos cuyo `tipo_documento` es `protocolo`.
- `filter`: deja solo la necesidad `tdah`; no puntúa y permite que Elasticsearch use caché.
- `minimum_should_match: 0`: primaria es una preferencia, no un requisito; si se quisiera obligar a que aparezca primaria, se sube a `1`.
- `highlight`: devuelve en `highlight` los fragmentos coincidentes con etiquetas `<mark>` para leer el contexto sin abrir la guía.

**Cómo se lee el resultado:** en `hits.hits` cada resultado trae `_source.titulo_documento`, `_source.tipo_documento` y `highlight.texto`; el orden de `hits.hits` es el orden de relevancia (`_score`). Los protocolos no aparecen; si se quita el `must_not`, vuelven a salir.

### 1.3 Híbrida

La API hace las dos anteriores, junta los resultados sin repetir (por `chunk_id`) y el
reranker los ordena todos con la misma escala (`"modo": "hibrida"` en `POST /buscar`).

### 1.4 Filtros disponibles

Se pueden combinar en las búsquedas (`filter` de 1.1 y 1.2):

```json
"filter": [
  { "term":  { "tipo_necesidad": "tea" } },
  { "term":  { "tipo_documento": "guia" } },
  { "term":  { "organismo": "gobierno_vasco" } },
  { "range": { "cargado_en": { "gte": "2026-12-01", "lte": "2026-12-31" } } }
]
```

### 1.5 Conteos del corpus (agregaciones)

Lo que usa la herramienta `contar_documentos` del agente (`GET /estadisticas` en la API):
fragmentos y documentos distintos por necesidad, tipo de documento, fuente o público.

```json
POST neae-chunks-v2/_search
{
  "size": 0,
  "track_total_hits": true,
  "query": { "bool": { "filter": [ { "term": { "tipo_necesidad": "tdah" } } ] } },
  "aggs": {
    "documentos": { "cardinality": { "field": "doc_id" } },
    "grupos": {
      "terms": { "field": "tipo_necesidad", "size": 60 },
      "aggs": { "documentos": { "cardinality": { "field": "doc_id" } } }
    }
  }
}
```

### 1.5 bis Comparativa entre periodos (date_histogram)

**Pregunta que responde:** ¿cuántos documentos de cada necesidad se han incorporado al corpus
cada mes? Es lo que usa la herramienta `comparar_periodos` del agente (`GET /evolucion` en la API).
`min_doc_count: 0` y `extended_bounds` hacen que salgan también los meses sin cargas, para que la
comparación no engañe. La sub-agregación `terms` reparte cada mes por necesidad y la
`cardinality` cuenta documentos distintos (un documento tiene muchos fragmentos).

```json
POST neae-chunks-v2/_search
{
  "size": 0,
  "track_total_hits": true,
  "query": { "bool": { "filter": [ { "range": { "cargado_en": { "gte": "2026-11-01" } } } ] } },
  "aggs": {
    "documentos": { "cardinality": { "field": "doc_id" } },
    "periodos": {
      "date_histogram": {
        "field": "cargado_en", "calendar_interval": "month", "format": "yyyy-MM",
        "min_doc_count": 0, "extended_bounds": { "min": "2026-11-01" }
      },
      "aggs": {
        "documentos": { "cardinality": { "field": "doc_id" } },
        "grupos": {
          "terms": { "field": "tipo_necesidad", "size": 20 },
          "aggs": { "documentos": { "cardinality": { "field": "doc_id" } } }
        }
      }
    }
  }
}
```

**Cómo leerlo:** cada elemento de `aggregations.periodos.buckets` es un mes (`key_as_string`),
con `doc_count` fragmentos, `documentos.value` documentos distintos y, dentro de `grupos`, el
reparto por necesidad.

### 1.6 Necesidades con guías (para el desplegable del frontend)

```json
POST neae-chunks-v2/_search
{
  "size": 0,
  "aggs": { "necesidades": { "terms": { "field": "tipo_necesidad", "size": 100 } } }
}
```

### 1.7 Un fragmento y sus vecinos

Cada fragmento guarda `anterior` y `siguiente`, para leer el texto seguido.

```json
GET neae-chunks-v2/_search
{ "query": { "ids": { "values": ["<chunk_id>", "<anterior>", "<siguiente>"] } },
  "_source": { "excludes": ["embedding"] } }
```

---

## 2. Historial del chatbot (`neae-consultas-activo`)

### 2.1 Preguntas sin respuesta (para ver qué falta en el corpus)

```json
POST neae-consultas-activo/_search
{
  "size": 20,
  "sort": [ { "@timestamp": "desc" } ],
  "query": { "bool": { "filter": [
    { "term": { "abstencion": true } },
    { "range": { "@timestamp": { "gte": "now-7d" } } }
  ] } },
  "_source": ["@timestamp", "pregunta", "mejor_nota_reranker"]
}
```

### 2.2 Tiempo de respuesta por día (media y percentil 95)

```json
POST neae-consultas-activo/_search
{
  "size": 0,
  "aggs": { "por_dia": {
    "date_histogram": { "field": "@timestamp", "calendar_interval": "day" },
    "aggs": {
      "media_ms": { "avg": { "field": "tiempo_respuesta_ms" } },
      "p95_ms": { "percentiles": { "field": "tiempo_respuesta_ms", "percents": [95] } },
      "abstenciones": { "filter": { "term": { "abstencion": true } } }
    }
  } }
}
```

### 2.3 Qué herramientas usa el agente

```json
POST neae-consultas-activo/_search
{
  "size": 0,
  "aggs": { "herramientas": { "terms": { "field": "herramientas.keyword", "size": 10 } } }
}
```

### 2.4 Guías más consultadas

```json
POST neae-consultas-activo/_search
{
  "size": 0,
  "aggs": { "guias": { "terms": { "field": "fuentes.titulo_documento.keyword", "size": 10 } } }
}
```

### 2.5 Preguntas más frecuentes (campo `pregunta.keyword`)

**Pregunta que responde:** ¿qué preguntas se repiten más en el historial del chatbot?

```json
POST neae-consultas-activo/_search
{
  "size": 0,
  "aggs": {
    "preguntas": { "terms": { "field": "pregunta.keyword", "size": 10 } }
  }
}
```

**Cómo se lee:** cada bucket de `aggregations.preguntas.buckets` es una pregunta normalizada (`key`) con su número de veces (`doc_count`). El campo `pregunta` es `text` y tiene un subcampo `keyword`; por eso se agrupa con `pregunta.keyword` sin necesidad de un campo calculado en Kibana.

---

## 3. Scraping diario (`scraping-neae`)

### 3.1 Errores del último día

```json
POST scraping-neae/_search
{
  "size": 50,
  "sort": [ { "@timestamp": "desc" } ],
  "query": { "bool": { "filter": [
    { "terms": { "nivel": ["ERROR", "WARNING"] } },
    { "range": { "@timestamp": { "gte": "now-1d" } } }
  ] } }
}
```

### 3.2 Un índice por día

El alias `scraping-neae` apunta al índice de escritura con fecha
`scraping-neae-2026.12.17-000001`. La política `politica-scraping-neae-g2` lo rota cada día
(`max_age: 1d`) y borra los de más de 90 días (cómo aplicarlo, en
[`ilm/README.md`](ilm/README.md)). Los índices `scraping-neae-2026.12.13` y
`scraping-neae-2026.12.15` tienen 0 documentos porque se crearon sin ingesta esos días; no
son write index y no afectan al alias. Para ver los índices:

```
GET _cat/indices/scraping-neae-*?v&s=index
GET _cat/aliases/scraping-neae?v
GET scraping-neae-2026.12.17-000001/_ilm/explain
GET scraping-neae-*/_search
```

---

## 4. Estado del clúster

```
GET _cluster/health
GET _cat/nodes?v
GET _cat/shards/neae-*?v
GET _cat/indices/neae-*?v
```
