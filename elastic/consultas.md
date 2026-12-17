# Consultas a Elasticsearch del proyecto

Todas las consultas que hace el proyecto, en el formato de la consola de Kibana
(*Dev Tools*), para poder probarlas a mano. Las de búsqueda son las mismas que
construye la API en [`api/buscador.py`](../api/buscador.py); las de historial y scraping
son las que usan los dashboards.

Cada consulta tiene tres partes:

- **Pregunta que responde**: para qué sirve, dicho como lo preguntaría alguien del proyecto.
- **Cómo se lee el resultado**: dónde mirar en la respuesta de Elasticsearch.
- **Ejemplo real**: lo que devolvió con nuestros datos. Sale de las evidencias de la API
  ([`pruebas/resultados/evidencias_api/`](../pruebas/resultados/evidencias_api/resumen.md), 14/12/2026,
  2.863 fragmentos), de los dashboards de Kibana
  ([`docs/evidencias_stack-elk/capturas/`](../docs/evidencias_stack-elk/capturas/)) o, donde se
  indica, de contar sobre `data/clean/chunks_limpios.json`, que son los mismos 2.863 fragmentos
  que hay cargados en el índice.

Índices:

| Índice | Qué guarda | Quién escribe |
|---|---|---|
| `neae-chunks-v2` | Fragmentos de las guías con su embedding (1024 dimensiones, pplx-embed) | `scripts/06_cargar_elastic.py` y el flujo de Prefect |
| `neae-consultas-activo` | Historial de preguntas del chatbot (sin datos personales) | chatbot → Logstash :8081 |
| `neae-casos-*` | Casos de uso que envían los docentes | Kafka → Logstash :8080 |
| `scraping-neae` (alias, un índice por día) | Logs del scraping diario | Prefect → Logstash :8082 |

---

## 1. Búsquedas en las guías (`neae-chunks-v2`)

### 1.1 Semántica (kNN)

**Pregunta que responde:** «Tengo un alumno que no para quieto en clase y se distrae con todo,
¿qué puedo hacer en el aula?». Sirve cuando el docente lo cuenta con sus palabras y en las
guías está con otras ("TDAH", "impulsividad", "distractores").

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

**Cómo se lee el resultado:** `hits.hits` trae los 20 fragmentos más parecidos, ordenados por
`_score` (similitud coseno, de 0 a 1). De cada uno interesan `_source.titulo_documento`,
`_source.secciones` y `_source.texto`. El `filter` se aplica **dentro** del kNN: los 20 son
todos de la necesidad pedida (si se pusiera fuera, podrían quedar menos de 20).

**Ejemplo real** (sin filtro de necesidad, ya reordenado por el reranker,
[`01_semantica.json`](../pruebas/resultados/evidencias_api/01_semantica.json)): los primeros son
*Síndrome de Tourette: dossier informativo…* (0,9924), *Disarmonía evolutiva psicótica
(infografía FP)* (0,9868) y *Dificultades de atención (TDAH) en la Formación Profesional*
(0,9784). Ninguno contiene "no para quieto", pero todos hablan de movimiento, atención y
estímulos en el aula: eso es lo que aporta la búsqueda semántica.

### 1.2 Por palabras clave (BM25, con erratas)

**Pregunta que responde:** «¿Qué dicen los documentos del Gobierno Vasco sobre el PTI?». Para
siglas y nombres exactos (SAAC, PTI, nombres de protocolos), que el vector no distingue bien.

El título y el nombre de la necesidad pesan el doble. `fuzziness: AUTO` acepta una o dos
letras cambiadas y `prefix_length: 2` obliga a que las dos primeras estén bien (así "PTI" no
encaja con cualquier palabra de tres letras).

```json
POST neae-chunks-v2/_search
{
  "query": {
    "bool": {
      "must": [{
        "multi_match": {
          "query": "PTI atención temprana intervención",
          "fields": ["texto", "titulo_documento^2", "secciones^1.5", "nombre_necesidad^2"],
          "fuzziness": "AUTO",
          "prefix_length": 2
        }
      }],
      "filter": [ { "term": { "organismo": "gobierno_vasco" } } ]
    }
  },
  "_source": ["titulo_documento", "secciones", "organismo"],
  "size": 20
}
```

**Cómo se lee el resultado:** `hits.total.value` es cuántos fragmentos tienen alguna de las
palabras; `hits.hits` va de más a menos puntuación BM25 (la puntuación no está entre 0 y 1: solo
sirve para comparar resultados de la misma consulta).

**Ejemplo real** ([`03_filtro_fuente.json`](../pruebas/resultados/evidencias_api/03_filtro_fuente.json)):
con solo `"PTI"` y el filtro del Gobierno Vasco, el reranker da 0,39 al mejor resultado (no
fiable); con `"PTI atención temprana intervención"` sube a 0,989 y salen *La atención temprana
en el ámbito educativo* y *Respuesta educativa al alumnado con discapacidad auditiva de la CAV*.

### 1.3 Consulta completa: `must`, `should`, `must_not`, `filter`, frase con `slop` y `highlight`

**Pregunta que responde:** «¿Qué guías hablan de adaptaciones en el aula para TDAH, dando
prioridad a primaria y sin contar protocolos?»

```json
POST neae-chunks-v2/_search
{
  "size": 10,
  "_source": ["titulo_documento", "tipo_documento", "secciones"],
  "query": {
    "bool": {
      "must": [
        { "bool": {
            "should": [
              { "match": { "texto": "TDAH" } },
              { "match": { "nombre_necesidad": "TDAH" } },
              { "match_phrase": { "texto": { "query": "déficit atención hiperactividad", "slop": 2 } } }
            ],
            "minimum_should_match": 1
        } }
      ],
      "should": [
        { "match": { "texto": { "query": "adaptaciones medidas estrategias aula", "boost": 2 } } },
        { "match": { "secciones": { "query": "primaria", "boost": 3 } } },
        { "match": { "texto": { "query": "primaria", "boost": 2 } } }
      ],
      "must_not": [
        { "term": { "tipo_documento": "protocolo" } }
      ],
      "filter": [
        { "term": { "publico": "docentes" } }
      ]
    }
  },
  "highlight": {
    "fields": {
      "texto": { "fragment_size": 150, "number_of_fragments": 2 },
      "secciones": {}
    }
  }
}
```

Qué hace cada parte:

- **`must`**: el fragmento tiene que hablar de TDAH. Vale con la sigla, con la necesidad o con
  el nombre completo.
- **`match_phrase` + `slop: 2`**: busca la **frase** "déficit atención hiperactividad". El
  analizador `es_neae` quita "de" y "e", así que en el texto "déficit **de** atención **e**
  hiperactividad" hay un hueco entre cada palabra; `slop: 2` permite esos dos huecos. Sin
  `slop` no encontraría la frase.
- **`should`**: no quita resultados, solo sube la nota de los que hablan de adaptaciones o
  medidas en el aula y, sobre todo, de los que mencionan primaria. Es la "prioridad".
- **`must_not`**: quita los protocolos.
- **`filter`**: solo documentos para docentes. No puntúa y Elasticsearch lo guarda en caché.
- **`highlight`**: devuelve el trozo exacto donde está la coincidencia, con las palabras
  marcadas con `<em>`, para ver por qué ha salido sin abrir la guía.

**Cómo se lee el resultado:**

- `hits.total.value`: cuántos fragmentos cumplen el `must` y el `filter` y no son protocolos.
- `hits.hits[]`: ordenados por `_score`. Los que mencionan primaria y adaptaciones están arriba.
  Para cada uno: `_source.titulo_documento` (qué guía), `_source.tipo_documento` (nunca
  `protocolo`) y `highlight.texto` (la frase que lo justifica).
- Para ver el efecto del `must_not`, quitarlo y comparar `hits.total.value`.

**Ejemplo** (contado sobre `data/clean/chunks_limpios.json`; al ejecutarla en Kibana, pegar
aquí los tres primeros `hits` con su `highlight`): 105 fragmentos hablan de TDAH;
34 son protocolos (33 de *Protocolos diagnósticos en neuropediatría* y 1 de la *Guía-protocolo de
altas capacidades*), así que el `must_not` deja **71 fragmentos de 16 documentos** (todos para docentes). Deberían
quedar arriba los que además nombran primaria y medidas en el aula: *TDAH · Intervención* (sección "Proceso de
detección e identificación del TDAH"), *Trastorno por déficit de atención e hiperactividad
(TDAH)* y *Respuesta educativa al alumnado con discapacidad auditiva de la CAV*; después,
*Dificultades de atención (TDAH) en la Formación Profesional* (sección "Adaptación de trabajos /
ejercicios / exámenes"). La frase con `slop` encuentra "déficit de atención e hiperactividad" en
23 fragmentos del corpus.

### 1.4 Híbrida

**Pregunta que responde:** la que haga el docente: la API no sabe de antemano si conviene buscar
por significado o por palabras.

La API hace la 1.1 y la 1.2, junta los resultados sin repetir (por `chunk_id`) y el reranker
los ordena todos con la misma escala (`"modo": "hibrida"` en `POST /buscar`).

**Cómo se lee el resultado:** la API devuelve `puntuacion_reranker` (0 a 1) en cada fragmento.
Si el mejor no llega al umbral (0,95), el chatbot no responde con esos fragmentos.

**Ejemplo real** ([`02_palabras_clave.json`](../pruebas/resultados/evidencias_api/02_palabras_clave.json)):
«¿Qué es un SAAC y cuándo se usa?» → mejor nota 0,9995, *Protocolo para la implementación de los
sistemas aumentativos y alternativos de comunicación (SAAC)*.

### 1.5 Filtros disponibles

**Pregunta que responde:** «¿Qué pautas sobre TEA del Gobierno Vasco se han cargado en
diciembre?». Se combinan en el `filter` de las búsquedas 1.1 y 1.2:

```json
"filter": [
  { "term":  { "tipo_necesidad": "tea" } },
  { "term":  { "tipo_documento": "guia" } },
  { "term":  { "organismo": "gobierno_vasco" } },
  { "range": { "cargado_en": { "gte": "2026-12-01", "lte": "2026-12-31" } } }
]
```

**Cómo se lee el resultado:** igual que la búsqueda en la que se meta; los filtros no cambian
la puntuación, solo quitan lo que no cumple.

**Ejemplo real** ([`07_filtro_fecha.json`](../pruebas/resultados/evidencias_api/07_filtro_fecha.json)):
«¿Qué pautas sobre TEA se han incorporado desde el 1 de diciembre de 2026?» devuelve *Trastorno
del espectro autista (TEA) · Introducción* (0,9998), *TEA · Definición* y *TEA · Escolarización*.

### 1.6 Conteos del corpus (agregaciones)

**Pregunta que responde:** «¿Cuántas guías hay sobre TDAH?» o «¿Qué necesidades tienen más
documentos?». Es la herramienta `contar_documentos` del agente (`GET /estadisticas`).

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

**Cómo se lee el resultado:** `hits.total.value` son **fragmentos**; `aggregations.documentos.value`
son **documentos distintos** (una guía tiene muchos fragmentos). En `aggregations.grupos.buckets`,
cada `key` es una necesidad con su `doc_count` (fragmentos) y `documentos.value`.

**Ejemplo real** ([`04_conteo.json`](../pruebas/resultados/evidencias_api/04_conteo.json) y
[`05_conteo_temas.json`](../pruebas/resultados/evidencias_api/05_conteo_temas.json)): TDAH tiene
**37 fragmentos de 4 documentos**. Sin el filtro, el corpus tiene 2.863 fragmentos de 128
documentos; por necesidad: general 1.153 fragmentos / 32 documentos, altas capacidades 692 / 11,
salud mental 288 / 19, discapacidad auditiva 220 / 2. Altas capacidades tiene muchos fragmentos
con pocos documentos porque incluye un manual muy largo.

### 1.7 Comparativa entre periodos (date_histogram)

**Pregunta que responde:** «¿Cuántos documentos de cada necesidad se han incorporado al corpus
cada mes?». Es la herramienta `comparar_periodos` del agente (`GET /evolucion`).

`min_doc_count: 0` y `extended_bounds` hacen que salgan también los meses sin cargas, para que la
comparación no engañe. La sub-agregación `terms` reparte cada mes por necesidad y la
`cardinality` cuenta documentos distintos.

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

**Cómo se lee el resultado:** cada elemento de `aggregations.periodos.buckets` es un mes
(`key_as_string`), con `doc_count` fragmentos, `documentos.value` documentos distintos y, dentro
de `grupos`, el reparto por necesidad.

**Ejemplo real** ([`06_periodos.json`](../pruebas/resultados/evidencias_api/06_periodos.json)):
noviembre sale con 0 y diciembre de 2026 con los 128 documentos (todo el corpus se cargó en
diciembre): general 32, TEA 20, salud mental 19, altas capacidades 11...

### 1.8 Necesidades con guías (para el desplegable del frontend)

**Pregunta que responde:** «¿De qué necesidades hay guías?», para no ofrecer en el desplegable
una necesidad sin documentos.

```json
POST neae-chunks-v2/_search
{
  "size": 0,
  "aggs": { "necesidades": { "terms": { "field": "tipo_necesidad", "size": 100 } } }
}
```

**Cómo se lee el resultado:** cada `key` de `aggregations.necesidades.buckets` es una opción del
desplegable. Si `sum_other_doc_count` no es 0, faltan necesidades y hay que subir `size`.

**Ejemplo real:** la lista empieza por `general`, `altas_capacidades`, `salud_mental`,
`discapacidad_auditiva` y `enfermedad` (mismos números que en la 1.6).

### 1.9 Un fragmento y sus vecinos

**Pregunta que responde:** «¿Qué dice la guía justo antes y después de este fragmento?». Cada
fragmento guarda `anterior` y `siguiente`, para leer el texto seguido.

```json
GET neae-chunks-v2/_search
{ "query": { "ids": { "values": ["6c25980887c6-c0027", "6c25980887c6-c0026", "6c25980887c6-c0028"] } },
  "_source": { "excludes": ["embedding"] } }
```

**Cómo se lee el resultado:** tres `hits`, uno por id (no vienen en orden: ordenar por
`_source.parte` o por el número del `chunk_id`).

**Ejemplo:** `6c25980887c6-c0027` es la sección "Adaptación de trabajos / ejercicios / exámenes"
de *Dificultades de atención (TDAH) en la Formación Profesional*; sus vecinos son el `-c0026` y el
`-c0028` de la misma presentación.

---

## 2. Historial del chatbot (`neae-consultas-activo`)

Los ejemplos reales de esta parte salen del dashboard `NEAE - Consultas`
([`mejoras_preguntas_frecuentes.png`](../docs/evidencias_stack-elk/capturas/mejoras_preguntas_frecuentes.png)).

### 2.1 Preguntas sin respuesta (para ver qué falta en el corpus)

**Pregunta que responde:** «¿Qué han preguntado los docentes esta semana que el chatbot no ha
sabido responder?». Es la lista de temas para buscar guías nuevas.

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

**Cómo se lee el resultado:** `hits.total.value` es cuántas preguntas se quedaron sin respuesta;
en cada hit, `pregunta` (ya sin datos personales) y `mejor_nota_reranker`: cuanto más lejos del
umbral (0,95), más claro es que el corpus no tiene ese tema.

**Ejemplo real:** «¿Qué es la dislexia y cómo se detecta en primaria?» se hizo 7 veces y 1 se
quedó sin respuesta.

### 2.2 Tiempo de respuesta por día (media y percentil 95)

**Pregunta que responde:** «¿El chatbot va más lento algunos días? ¿Cuánto tardan las preguntas
más lentas?»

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

**Cómo se lee el resultado:** un bucket por día con `doc_count` (preguntas), `media_ms.value`,
`p95_ms.values["95.0"]` (el 95 % de las preguntas tardó menos que eso) y `abstenciones.doc_count`.
Si el p95 se aleja mucho de la media, hay unas pocas preguntas muy lentas (normalmente las que
hacen que el agente busque varias veces).

**Ejemplo real:** en el dashboard la media está entre 5 y 9 s y el p95 llega a unos 14 s el 13 y
el 14 de diciembre; el 15 bajan las dos a unos 5 s.

### 2.3 Qué herramientas usa el agente

**Pregunta que responde:** «¿El agente busca más por significado o por palabras clave?»

```json
POST neae-consultas-activo/_search
{
  "size": 0,
  "aggs": { "herramientas": { "terms": { "field": "herramientas", "size": 10 } } }
}
```

**Cómo se lee el resultado:** `herramientas` es una lista por pregunta, así que cada pregunta
cuenta una vez en cada herramienta que usó: la suma de `doc_count` puede ser mayor que el número
de preguntas.

**Ejemplo real:** `buscar_semantica` 66,48 % y `buscar_palabras_clave` 33,52 %.

### 2.4 Guías más consultadas

**Pregunta que responde:** «¿Qué guías usa más el chatbot para responder?». Ayuda a saber qué
documentos no pueden faltar y cuáles no se usan nunca.

```json
POST neae-consultas-activo/_search
{
  "size": 0,
  "aggs": { "guias": { "terms": { "field": "fuentes.titulo_documento.keyword", "size": 10 } } }
}
```

**Cómo se lee el resultado:** cada bucket es una guía (`key`) y `doc_count` es en cuántas
respuestas salió como fuente.

**Ejemplo real:** *Pautas para la inclusión educativa del alumnado con NEAE en Formación
Profesional* (46), *Propuestas inclusivas para la intervención con el alumnado con NEAE* (24) y
*Alumnado con cáncer: guía para docentes* (16).

### 2.5 Preguntas más frecuentes (`pregunta.keyword`)

**Pregunta que responde:** «¿Qué preguntas se repiten más?»

```json
POST neae-consultas-activo/_search
{
  "size": 0,
  "aggs": {
    "preguntas": {
      "terms": { "field": "pregunta.keyword", "size": 10 },
      "aggs": { "sin_respuesta": { "filter": { "term": { "abstencion": true } } } }
    }
  }
}
```

**Cómo se lee el resultado:** cada bucket de `aggregations.preguntas.buckets` es una pregunta
(`key`) con las veces que se ha hecho (`doc_count`) y cuántas quedaron sin respuesta. Se agrupa
por `pregunta.keyword` porque `pregunta` es `text` (se busca por palabras y no se puede agrupar);
la plantilla le añade el subcampo `keyword`, así que no hace falta un campo calculado en Kibana.

**Ejemplo real:** «¿Qué es la dislexia y cómo se detecta en primaria?» 7 veces (1 sin
respuesta); «Tengo un chaval que no para quieto en clase y no deja dar la clase, ¿qué hago?» 2
veces.

---

## 3. Scraping diario (`scraping-neae`)

### 3.1 Errores del último día

**Pregunta que responde:** «¿Ha fallado alguna página en el scraping de anoche?»

```json
POST scraping-neae-*/_search
{
  "size": 50,
  "sort": [ { "@timestamp": "desc" } ],
  "query": { "bool": { "filter": [
    { "terms": { "nivel.keyword": ["ERROR", "WARNING"] } },
    { "range": { "@timestamp": { "gte": "now-1d" } } }
  ] } },
  "_source": ["@timestamp", "nivel", "url", "codigo_http", "detalle"]
}
```

**Cómo se lee el resultado:** si `hits.total.value` es 0, el scraping fue bien. Si no, cada hit
es una página con su `url`, `codigo_http` (0 = no hubo respuesta) y `detalle`.

**Ejemplo real:** en la captura [`mejoras_scraping_logs.png`](../docs/evidencias_stack-elk/capturas/mejoras_scraping_logs.png)
(372 líneas entre el 2 y el 17 de diciembre) las páginas que se ven son `INFO` con
`resultado: ok`; si en el rango no hay ninguna `ERROR` o `WARNING`, `hits.total.value` es 0.

### 3.2 Páginas por sección y resultado

**Pregunta que responde:** «¿Qué secciones de la web dan más errores?»

```json
POST scraping-neae-*/_search
{
  "size": 0,
  "aggs": {
    "secciones": {
      "terms": { "field": "seccion.keyword", "size": 20 },
      "aggs": { "resultado": { "terms": { "field": "resultado.keyword" } } }
    }
  }
}
```

**Cómo se lee el resultado:** un bucket por sección de la web y, dentro, cuántas páginas
acabaron en `ok`, `redireccion`, `error_cliente` o `error_servidor`.

**Ejemplo real:** en la captura salen las secciones `tdah` y `arloaren-edukia`, todas `ok`.

### 3.3 Un índice por día

**Pregunta que responde:** «¿Se está creando un índice por día y lo gestiona ILM?»

El alias `scraping-neae` apunta al índice de escritura del día
(`scraping-neae-<fecha>-NNNNNN`, creado con date math). La política
`politica-scraping-neae-g2` lo rota cada día (`max_age: 1d`) y borra los de más de 90 días
(cómo aplicarlo, y por qué los índices del 13 y del 15 tienen 0 documentos, en
[`ilm/README.md`](ilm/README.md)).

```
GET _cat/indices/scraping-neae-*?v&s=index&h=index,docs.count,creation.date.string
GET _cat/aliases/scraping-neae?v
GET scraping-neae-*/_ilm/explain?only_managed=true
```

**Cómo se lee el resultado:** en `_cat/indices`, un índice por día con su fecha en el nombre y
sus documentos; en `_cat/aliases`, solo uno con `is_write_index = true`; en `_ilm/explain`, cada
índice con `policy: politica-scraping-neae-g2` y su fase (`hot` el de hoy).

---

## 4. Estado del clúster

**Pregunta que responde:** «¿Está bien el clúster y dónde está cada copia de los datos?»

```
GET _cluster/health
GET _cat/nodes?v
GET _cat/shards/neae-*?v
GET _cat/indices/neae-*?v
```

**Cómo se lee el resultado:** `status: green` y `number_of_nodes: 3`; en `_cat/shards`, cada
primario (`p`) tiene su réplica (`r`) en otro nodo.

**Ejemplo real:** [`01_cluster_verde_3_nodos.png`](../docs/evidencias_stack-elk/capturas/01_cluster_verde_3_nodos.png).
