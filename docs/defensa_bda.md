# Defensa de BDA: guía con todos los comandos

Chuleta para la validación de BDA delante del profesor. Está ordenada como la rúbrica: para
cada criterio, **qué tenemos, dónde está y qué comandos enseñarlo**. Las consultas en bloque
`GET`/`POST`/`PUT` se pegan en **Kibana → Dev Tools**; las de `bash`, en la terminal de la
máquina que se indica.

| Máquina | IP | Qué tiene |
|---|---|---|
| g2-es-node-1 | 192.168.136.232 | Elasticsearch `node-1` (`~/stack-elk/nodo1`) |
| g2-es-node-2 | 192.168.136.254 | Elasticsearch `node-2` (`~/stack-elk/nodo2`) |
| g2-es-node-3 | 192.168.136.247 | Elasticsearch `node-3` (`~/stack-elk/nodo3`) |
| g2-logstash-kibana | 192.168.136.213 | Kibana (:5601) y Logstash (:8080, :8081, :8082) |
| Servidor GPU | 192.168.136.227 | API del chatbot (`neae-api`, :8000), Ollama, Kafka, PostgreSQL |

## Índice

0. [Antes de empezar](#0-antes-de-empezar)
1. [Mapa: rúbrica → qué enseñar](#1-mapa-rúbrica--qué-enseñar)
2. [Ingesta con Logstash (15 %)](#2-ingesta-con-logstash-15-)
3. [Métricas de las VMs con Metricbeat (10 %)](#3-métricas-de-las-vms-con-metricbeat-10-)
4. [Configuración del clúster (15 %)](#4-configuración-del-clúster-15-)
5. [Índices: mappings, settings, analizadores y plantillas (15 %)](#5-índices-mappings-settings-analizadores-y-plantillas-15-)
6. [Consultas a Elasticsearch (10 %)](#6-consultas-a-elasticsearch-10-)
7. [Prueba de redundancia: caída de un nodo (10 %)](#7-prueba-de-redundancia-caída-de-un-nodo-10-)
8. [API keys (5 %)](#8-api-keys-5-)
9. [Ciclo de vida de los índices, ILM (5 %)](#9-ciclo-de-vida-de-los-índices-ilm-5-)
10. [Historial de consultas del chatbot](#10-historial-de-consultas-del-chatbot)
11. [Kibana: dashboards y alertas (10 %)](#11-kibana-dashboards-y-alertas-10-)
12. ["Bórrame esto" y otras operaciones en directo](#12-bórrame-esto-y-otras-operaciones-en-directo)
13. [Preguntas que puede hacer el profesor](#13-preguntas-que-puede-hacer-el-profesor)
14. [Puntos débiles que conviene conocer](#14-puntos-débiles-que-conviene-conocer)
15. [Si algo no sale](#15-si-algo-no-sale)

---

## 0. Antes de empezar

**Abrir las terminales** (desde Windows, en la raíz del repo):

```powershell
.\ssh-terminales.ps1                     # una pestaña por nodo y otra para logstash-kibana
ssh -p 2202 g2@192.168.136.227           # servidor GPU (API del chatbot)
```

**Abrir en el navegador:** Kibana <http://192.168.136.213:5601> → **Dev Tools**, **Stack
Monitoring**, **Dashboards** y **Alerts**; y el chatbot (Streamlit).

**Cómo se arranca y se para cada servicio** (así se montó, según el documento de
planteamiento de los nodos; todo son carpetas descomprimidas, sin systemd):

| Servicio | Máquina y carpeta | Arrancar | Parar |
|---|---|---|---|
| Elasticsearch | cada nodo, `~/stack-elk/nodoN` | `bin/elasticsearch -d -p pid.txt` | `kill $(cat pid.txt)` |
| Kibana | logstash-kibana, `~/stack-elk/kibana-9.5.7` | `nohup bin/kibana > kibana.log 2>&1 &` | `pkill -f kibana` |
| Logstash | logstash-kibana, `~/stack-elk/logstash-9.5.7` | `nohup bin/logstash > ~/logstash.log 2>&1 &` (sin `-f`: lee `pipelines.yml`) | `pkill -f logstash` |
| Metricbeat | las 5 máquinas, en su carpeta | `nohup ./metricbeat -e > metricbeat.log 2>&1 < /dev/null &` | `pkill -f metricbeat` |

`-d` = en segundo plano; `-p pid.txt` guarda el número de proceso para pararlo luego.
`tail -f kibana.log` (o `logs/g2.log` en un nodo) para ver que sigue vivo.

```bash
ps -ef | grep [e]lasticsearch | head -3     # en cada nodo: debe salir .../stack-elk/nodoN/...
ps -ef | grep -E "[l]ogstash|[k]ibana" | head -4   # en logstash-kibana
ps -ef | grep [m]etricbeat                  # en cada máquina
```

**Arrancar todo desde cero, en orden** (si mañana hay algo apagado). El orden importa:
Kibana, Logstash y Metricbeat necesitan Elasticsearch, y el chatbot necesita Elasticsearch y
Logstash.

```bash
# 1. Elasticsearch: en cada nodo (al menos 2 de los 3 para que haya mayoría)
cd ~/stack-elk/nodo1 && bin/elasticsearch -d -p pid.txt     # node-1 (192.168.136.232)
cd ~/stack-elk/nodo2 && bin/elasticsearch -d -p pid.txt     # node-2 (192.168.136.254)
cd ~/stack-elk/nodo3 && bin/elasticsearch -d -p pid.txt     # node-3 (192.168.136.247)
tail -f logs/g2.log                                         # esperar a "started"; Ctrl+C

# 2. Kibana: máquina logstash-kibana (192.168.136.213); tarda ~1 min en abrir la web
cd ~/stack-elk/kibana-9.5.7 && nohup bin/kibana > kibana.log 2>&1 &
tail -f kibana.log                                          # esperar a "Kibana is now available"

# 3. Logstash: misma máquina, desde la raíz de Logstash (no desde config/)
cd ~/stack-elk/logstash-9.5.7 && nohup bin/logstash > ~/logstash.log 2>&1 &
grep running_pipelines ~/logstash.log                       # los 3 pipelines

# 4. Metricbeat: en cada una de las 5 máquinas, dentro de su carpeta
nohup ./metricbeat -e > metricbeat.log 2>&1 < /dev/null &

# 5. Servidor GPU (ssh -p 2202 g2@192.168.136.227): API, chatbot, Kafka, PostgreSQL
cd ~/Grupo2-NEAE-NEE && docker compose up -d
docker ps --format "table {{.Names}}\t{{.Status}}"       # neae-api, neae_frontend, neae_kafka...
curl -s localhost:8000/salud; echo

# 6. Prefect (scraping diario a la 01:00 y preparación de datos a las 02:00), en el servidor GPU
nohup .venv/bin/prefect server start > /tmp/prefect_server.log 2>&1 &
nohup .venv/bin/python pipeline/flujo_scraping.py --servir > /tmp/prefect_scraping.log 2>&1 &
tail -n 10 /tmp/prefect_scraping.log    # "Your flow 'scraping-diario-neae' is being served..."
```

Para apagar, al revés: Prefect y contenedores, Metricbeat, Logstash, Kibana y por último los
nodos (`kill $(cat pid.txt)` en cada uno).

**Partir de verde:**

```
GET _cluster/health
GET _cat/nodes?v&h=name,ip,node.role,master,heap.percent,ram.percent,cpu,disk.used_percent
```

Si no está en `green` con 3 nodos, **no empezar**: arreglarlo antes.

> Desde la terminal, en cualquier nodo (pide la contraseña de `elastic`):
> ```bash
> curl -s --cacert ~/stack-elk/nodo2/config/certs/http_ca.crt -u elastic \
>   "https://192.168.136.254:9200/_cluster/health?pretty"
> ```

---

## 1. Mapa: rúbrica → qué enseñar

| Criterio (peso) | Qué tenemos | Dónde está | Apartado |
|---|---|---|---|
| Ingesta con Logstash (15 %) | 3 pipelines (`pipelines.yml`), plugins http, file, grok, date, mutate, translate; `sincedb`; índice diario dinámico | `elastic/logstash/` | 2 |
| Métricas operativas (10 %) | Metricbeat en las VMs, salida a los 3 nodos con API key | `elastic/metricbeat/` | 3 |
| Clúster (15 %) | 3 nodos en 3 VMs, todos `master`+`data`+`ingest`, TLS, misma `discovery.seed_hosts` | `elastic/config/` | 4 |
| Índices (15 %) | Mapping de `neae-chunks` con analizador `es_neae` y `dense_vector`; 2 index templates | `elastic/indice_neae_chunks.json`, `elastic/index_templates/` | 5 |
| Consultas (10 %) | Catálogo con la pregunta que responde cada una: kNN, BM25 con fuzziness, bool, agregaciones con sub-agregaciones, date_histogram | `elastic/consultas.md` | 6 |
| Redundancia (10 %) | Prueba hecha con capturas; Kibana, Logstash, Metricbeat y API apuntan a los 3 nodos | `docs/evidencias_stack-elk/` | 7 |
| API keys (5 %) | 4 claves con permisos por función; inventario sin secretos | `elastic/seguridad/api_keys_g2.json` | 8 |
| ILM (5 %) | 2 políticas (scraping diario, consultas semanal) con rollover, alias/data stream y template | `elastic/ilm/` | 9 |
| Kibana (10 %) | 5 dashboards + alertas RAM, CPU, disco, Metricbeat sin datos y consultas sin respuesta | `Dashboards_ELK/`, `elastic/kibana/` | 11 |
| Documentación (5 %) | README por pieza y evidencias | `elastic/*/README.md`, `docs/evidencias_stack-elk/evidencias.md` | — |

---

## 2. Ingesta con Logstash (15 %)

### Qué tenemos

| Pipeline | Entrada | Plugins de filtro | Salida |
|---|---|---|---|
| `casos_neae` | `http` :8080 (JSON, desde el consumidor de Kafka) | `drop` (sin `chunk_id`), `mutate` (copy, remove_field), `date` | `neae-casos-g2`, con `document_id => chunk_id` (no duplica) |
| `consultas_chatbot` | `http` :8081 (JSON, cada pregunta del chatbot) | `mutate` (convert), **`grok`** (etapa, edad, dato anonimizado, modelo), `translate` (etapas en euskera → castellano) | data stream `neae-consultas-activo` (`action => create`) |
| `scraping_logs` | **`file`** `/home/g2/datos/scraping.log` con **`sincedb`** + `http` :8082 | **`grok`** (2 patrones: con URL y sin URL), `date`, `mutate`, grok sobre la URL (dominio y sección), condicionales por código HTTP | alias `scraping-neae` (índice inicial con date math `<scraping-neae-{now/d}-000001>` + rollover diario): un índice por día con la fecha en el nombre |

- **Carga inicial y lectura continua:** el input `file` lee el log desde el principio
  (`start_position => "beginning"`) la primera vez y después sigue el fichero; el `sincedb`
  guarda hasta dónde ha leído para no repetir líneas al reiniciar.
- **Salida dinámica por día:** el índice inicial se creó con date math
  (`<scraping-neae-{now/d}-000001>`) y la política hace rollover diario, así que cada índice lleva
  su fecha → `scraping-neae-2026.12.18-000001`, `scraping-neae-2026.12.19-000002`...
  Logstash solo escribe en el alias (`manage_template => false`, `ilm_enabled => false`).
- **Etiquetas:** cada input pone un `tag` y los filtros y salidas empiezan con
  `if "<tag>" in [tags]`, así un evento nunca acaba en el índice de otro pipeline.
- **Salidas a los 3 nodos** y autenticación con **API key**.

### Comandos (máquina logstash-kibana)

```bash
cd ~/stack-elk/logstash-9.5.7
cat config/pipelines.yml | grep -v "^#"            # los 3 pipelines
ls config/casos_neae config/consultas_chatbot config/scraping_logs
cat config/scraping_logs/10-filter_scraping.conf    # el grok principal
cat /home/g2/datos/sincedb_scraping                 # inodo, posición leída... (el sincedb)

# API de monitorización de Logstash: pipelines cargados y eventos que han pasado por cada uno
curl -s localhost:9600/_node/pipelines?pretty | head -40
curl -s localhost:9600/_node/stats/pipelines?pretty | grep -E '"(in|out|filtered)"' | head -20

# Ver el log de Logstash: al arrancar debe salir
#   running_pipelines => [:casos_neae, :consultas_chatbot, :scraping_logs]
grep running_pipelines ~/logstash.log | tail -1

# Comprobar que la configuración es válida (sin arrancar)
bin/logstash -t -f config/scraping_logs/
```

**Demostración en directo del grok:** mandar una línea de log y verla separada en campos.

```bash
curl -XPOST http://192.168.136.213:8082 -H 'Content-Type: text/plain' \
  --data-binary '[2026-12-15 10:00:01,002] ERROR - URL: https://www.inklusiogunea.eus/defensa - Estado: 503 - prueba en la defensa'
```

```
GET scraping-neae/_search
{ "size": 1, "sort": [{ "@timestamp": "desc" }],
  "_source": ["@timestamp", "nivel", "url", "codigo_http", "dominio", "seccion", "resultado", "detalle"] }

GET _cat/indices/scraping-neae-*?v&s=index        // un índice por día
```

Debe salir `nivel: ERROR`, `codigo_http: 503`, `dominio`, `seccion: defensa` y `resultado:
error_servidor`, sacados de una línea de texto.

**Demostración del sincedb: Logstash parado no pierde ni duplica líneas** (es la que
se hizo en la presentación):

```
GET scraping-neae/_count                       // apuntar el número
```

```bash
# Máquina logstash-kibana
pkill -f logstash                              # Logstash parado
MARCA=prueba-clase-$(date +%H%M%S)
echo "[$(date '+%F %T')] INFO - URL: https://www.inklusiogunea.eus/$MARCA - Estado: 200 - prueba" >> /home/g2/datos/scraping.log
echo $MARCA
```

```
GET scraping-neae/_count                       // el mismo número: con Logstash parado no entra nada
```

```bash
cd ~/stack-elk/logstash-9.5.7
nohup bin/logstash > ~/logstash.log 2>&1 &     # tarda ~30-60 s en levantar los 3 pipelines
```

```
GET scraping-neae/_count                       // +1: ha leído solo la línea nueva
GET scraping-neae/_search?q=url:*prueba-clase*
```

Al arrancar, el input `file` mira en `sincedb_scraping` hasta qué byte había leído y sigue
desde ahí: entra la línea escrita mientras estaba parado y no se repite ninguna de antes. Si
se borrara el sincedb, con `start_position => "beginning"` volvería a leer el fichero entero
(y duplicaría): por eso no se borra.

**Lo mismo con una consulta del chatbot** (grok de etapa y edad):

```bash
curl -XPOST http://192.168.136.213:8081 -H 'Content-Type: application/json' \
  -d '{"pregunta":"Tengo una alumna de 7 años en Lehen Hezkuntza con dislexia","modelo":"qwen3.5:9b","tiempo_respuesta_ms":"4200"}'
```

```
GET neae-consultas-activo/_search
{ "size": 1, "sort": [{ "@timestamp": "desc" }],
  "_source": ["pregunta", "etapa", "edad", "modelo_familia", "modelo_variante", "tiempo_respuesta_ms"] }
```

Debe salir `etapa: Primaria` (traducido del euskera con `translate`), `edad: 7` (entero) y el
modelo partido en familia y variante.

---

## 3. Métricas de las VMs con Metricbeat (10 %)

### Qué tenemos

Metricbeat 9.6.0 en **las 5 máquinas** (g2-gpu, g2-logstash-kibana y los 3 nodos), con el
módulo `system` (CPU, memoria, disco, red), enviando a los **3 nodos** con su propia API key
(`metricbeat-g2`, solo sobre `metricbeat-*`). Se preparó en una máquina
(`./metricbeat setup --index-management -e`), se copió la carpeta a las demás con `scp -r` y se
arrancó con `nohup` en cada una. Lo usan el dashboard *Monitorizacion Infraestructura G2* y
las alertas de RAM, CPU, disco y "Metricbeat sin datos".

### Comandos

```bash
# En cualquiera de las 5 máquinas, dentro de la carpeta de Metricbeat
ps -ef | grep [m]etricbeat
./metricbeat modules list          # módulos activos (system)
./metricbeat test output           # comprueba la conexión con los 3 nodos
```

```
// ¿De qué máquinas llegan datos y cuándo fue el último?
GET metricbeat-*/_search
{
  "size": 0,
  "query": { "range": { "@timestamp": { "gte": "now-15m" } } },
  "aggs": { "maquinas": {
    "terms": { "field": "host.name", "size": 10 },
    "aggs": {
      "ultimo_dato": { "max": { "field": "@timestamp" } },
      "cpu_media":   { "avg": { "field": "system.cpu.total.norm.pct" } },
      "ram_media":   { "avg": { "field": "system.memory.actual.used.pct" } }
    }
  } }
}
```

Deben salir las 5 máquinas, cada una con su último dato de hace segundos. Para enseñar la
alerta "Metricbeat sin datos", se puede parar en una máquina (`pkill -f metricbeat`) y ver
que esa deja de aparecer; se vuelve a arrancar con el `nohup` de la tabla del apartado 0.

---

## 4. Configuración del clúster (15 %)

### Qué tenemos

- **3 nodos, cada uno en su VM**, Elasticsearch 9.5.7, clúster `g2`.
- **Los 3 con roles `master`, `data` e `ingest`** (`node.roles: [ master, data, ingest ]`):
  todos pueden ser maestro y todos guardan datos.
- **Misma `discovery.seed_hosts` en los 3** (las 3 IP:9300): cualquiera que se reinicie
  encuentra a los demás.
- **Seguridad:** X-Pack activado, TLS en HTTP (9200) y entre nodos (9300).
- `path.repo` para snapshots.

### Comandos

```bash
grep -v "^#" ~/stack-elk/nodo1/config/elasticsearch.yml     # en cada nodo (nodo1/2/3)
```

```
GET _cat/nodes?v&h=name,ip,node.role,master
GET _cluster/health
GET _nodes/_all/settings?filter_path=nodes.*.name,nodes.*.settings.node.roles,nodes.*.settings.discovery
GET _cluster/state?filter_path=metadata.cluster_coordination.last_committed_config
```

- `node.role` = `dim` → **d**ata, **i**ngest, **m**aster en los 3.
- `*` en `master` → el maestro actual.
- `last_committed_config` → los 3 nodos que votan para elegir maestro (con 2 hay mayoría).

---

## 5. Índices: mappings, settings, analizadores y plantillas (15 %)

### Índices del proyecto

| Índice | Qué guarda | Cómo se crea |
|---|---|---|
| `neae-chunks` | 2.863 fragmentos de las guías con su vector de 1.024 dimensiones | Mapping propio (`elastic/indice_neae_chunks.json`) |
| `neae-consultas-activo` | Historial del chatbot (data stream) | Template `plantilla-consultas-chatbot-g2` + ILM |
| `scraping-neae-*` (alias `scraping-neae`) | Logs del scraping, un índice por día | Template `plantilla-scraping-neae-g2` + ILM |
| `neae-casos-g2` | Casos de uso que llegan por Kafka y traspasos del agente de casos | Template `plantilla-casos-neae-g2` |
| `metricbeat-*` | Métricas de las VMs | Metricbeat |
| `alertas-reto1` | Disparos de las alertas | Conector Index de Kibana |

```
GET _cat/indices/neae-*,scraping-*,alertas-*?v&s=index&h=index,health,pri,rep,docs.count,store.size
GET _cat/aliases?v
GET _data_stream/neae-consultas-activo
```

### Mapping y settings de `neae-chunks` (el índice principal)

```
GET neae-chunks/_mapping
GET neae-chunks/_settings
```

Decisiones que explicar:

- **`keyword`** en todo lo que se filtra o agrega (`tipo_necesidad`, `tipo_documento`,
  `organismo`, `doc_id`...): se compara entero y permite `terms`/`cardinality`.
- **`text` con el analizador `es_neae`** en `texto`, `titulo_documento`, `secciones` y
  `nombre_necesidad`: lo que se busca por palabras.
- **`dense_vector`** de 1.024 dimensiones, `similarity: cosine`, indexado (HNSW) para kNN.
- **`date`** en `cargado_en` (filtros por fecha y comparativas por periodo); **`integer`** en
  `n_tokens`, `paginas`...
- **1 shard y 1 réplica:** el índice ocupa poco (unos miles de documentos); un solo shard
  evita repartir la búsqueda sin necesidad, y la réplica pone cada dato en 2 nodos.

### El analizador personalizado `es_neae`

`tokenizer standard` + `lowercase` + `asciifolding` (quita tildes) + stopwords en español +
stemmer `light_spanish` (raíz suave de las palabras).

```
POST neae-chunks/_analyze
{ "analyzer": "es_neae", "text": "Adaptaciones metodológicas para los alumnos con dislexia" }

// Comparar con el estándar: este no quita tildes, ni "para"/"los", ni reduce palabras
POST _analyze
{ "analyzer": "standard", "text": "Adaptaciones metodológicas para los alumnos con dislexia" }
```

Así "metodológicas" encuentra "metodologica", y "alumnos" encuentra "alumno".

### Index templates

```
GET _index_template/plantilla-scraping-neae-g2
GET _index_template/plantilla-consultas-chatbot-g2
GET _index_template/plantilla-casos-neae-g2
```

- `plantilla-scraping-neae-g2`: para `scraping-neae-*` (el índice diario del log de
  scraping, lo que pide el enunciado). Pone 1 shard, 1 réplica, la política ILM, el alias de
  rollover y el mapping (`codigo_http` entero, `url` keyword, `nivel`/`dominio`/`seccion`/`resultado` text + `.keyword` para no chocar con los índices diarios antiguos).
- `plantilla-consultas-chatbot-g2`: crea el data stream de consultas con su ILM y mapping.

### Shards y réplicas ajustados al clúster

```
GET _cat/shards/neae-chunks,neae-consultas-activo?v&h=index,shard,prirep,state,docs,node
```

Cada primario (`p`) tiene su réplica (`r`) en **otro** nodo. Con 3 nodos, 1 réplica permite
perder cualquier nodo sin perder datos. Se puede cambiar en caliente:

```
PUT neae-chunks/_settings
{ "index": { "number_of_replicas": 2 } }       // ahora el dato está en los 3 nodos

GET _cat/shards/neae-chunks?v
PUT neae-chunks/_settings
{ "index": { "number_of_replicas": 1 } }       // y se deja como estaba
```

---

## 6. Consultas a Elasticsearch (10 %)

Catálogo completo, con la pregunta que responde cada una: [`elastic/consultas.md`](../elastic/consultas.md).
Aquí las más completas para enseñar en directo.

### 6.1 `bool` con must, should, must_not y filter + fuzziness, slop, highlight y _source

**Pregunta:** ¿qué fragmentos sobre adaptaciones de exámenes hay en las guías de dislexia,
mejor si hablan de "tiempo extra", sin contar presentaciones?

```
POST neae-chunks/_search
{
  "_source": ["titulo_documento", "tipo_documento", "secciones"],
  "size": 5,
  "query": {
    "bool": {
      "must":     [ { "match": { "texto": { "query": "adaptacion examnes", "fuzziness": "AUTO" } } } ],
      "should":   [ { "match_phrase": { "texto": { "query": "tiempo extra", "slop": 3 } } } ],
      "must_not": [ { "term": { "tipo_documento": "presentacion" } } ],
      "filter":   [ { "term": { "tipo_necesidad": "dislexia" } } ]
    }
  },
  "highlight": { "fields": { "texto": { "fragment_size": 150, "number_of_fragments": 2 } } }
}
```

Qué enseñar:

- **`must`** puntúa; **`filter`** solo filtra (no puntúa y Elasticsearch lo guarda en caché:
  más rápido). Por eso la necesidad va en `filter`.
- **`fuzziness: AUTO`**: "examnes" (mal escrito) encuentra "exámenes".
- **`slop: 3`**: "tiempo extra" encaja aunque haya hasta 3 palabras en medio ("tiempo de
  examen extra").
- **`should`** sube la nota de los que además lo cumplen, sin excluir a los demás.
- **`highlight`**: devuelve el trozo exacto que coincide, marcado con `<em>`.
- **`_source`**: solo los campos necesarios (sin el vector de 1.024 números).

### 6.2 Agregaciones con sub-agregaciones y métricas

**Pregunta:** ¿cuántos documentos y fragmentos hay por necesidad, de qué tipo son y qué tamaño
medio tienen los fragmentos?

```
POST neae-chunks/_search
{
  "size": 0,
  "aggs": {
    "por_necesidad": {
      "terms": { "field": "tipo_necesidad", "size": 20, "order": { "documentos": "desc" } },
      "aggs": {
        "documentos":   { "cardinality": { "field": "doc_id" } },
        "tokens_medio": { "avg": { "field": "n_tokens" } },
        "por_tipo":     { "terms": { "field": "tipo_documento", "size": 5 } }
      }
    }
  }
}
```

`doc_count` = fragmentos; `documentos` = documentos distintos (`cardinality`); `por_tipo` =
sub-agregación dentro de cada necesidad.

### 6.3 Por fecha: comparativa entre periodos

**Pregunta:** ¿cuántos documentos de cada necesidad entraron cada mes? (`date_histogram` +
`terms` + `cardinality`; es la herramienta `comparar_periodos` del agente). Ver el apartado 1.5
bis de `elastic/consultas.md`.

### 6.4 Historial: tiempo de respuesta por día

**Pregunta:** ¿cuánto tarda el chatbot cada día, de media y en el peor 5 %, y cuántas veces no
encuentra respuesta?

```
POST neae-consultas-activo/_search
{
  "size": 0,
  "aggs": { "por_dia": {
    "date_histogram": { "field": "@timestamp", "calendar_interval": "day" },
    "aggs": {
      "media_ms":     { "avg": { "field": "tiempo_respuesta_ms" } },
      "p95_ms":       { "percentiles": { "field": "tiempo_respuesta_ms", "percents": [95] } },
      "abstenciones": { "filter": { "term": { "abstencion": true } } }
    }
  } }
}
```

### 6.5 Paginación

```
// Página 2 de 5 en 5 (from/size): sirve para pocas páginas
POST neae-chunks/_search
{ "from": 5, "size": 5, "_source": ["titulo_documento"],
  "query": { "match": { "texto": "autismo" } } }

// Para recorrer muchos resultados: search_after con un orden estable
POST neae-chunks/_search
{ "size": 5, "_source": ["chunk_id", "titulo_documento"],
  "query": { "term": { "tipo_necesidad": "tea" } },
  "sort": [ { "chunk_id": "asc" } ] }
// Se repite añadiendo "search_after": ["<chunk_id del último resultado>"]
```

### 6.6 Búsqueda semántica (kNN)

La que usa el chatbot. El vector de la pregunta lo calcula la API con el mismo modelo que los
fragmentos; desde Dev Tools se enseña la estructura (apartado 1.1 de `consultas.md`) o se
lanza por la API:

```bash
# Servidor GPU
curl -s -X POST localhost:8000/buscar -H "X-API-Key: $API_CLAVE" -H "Content-Type: application/json" \
  -d '{"pregunta": "mi alumno no para quieto en clase", "k": 3, "modo": "semantica"}' | head -c 600; echo
```

---

## 7. Prueba de redundancia: caída de un nodo (10 %)

**Por qué aguanta, en una frase:** los 3 nodos pueden ser maestro y cada índice tiene 1
réplica, así que cada dato está en 2 nodos y con 2 de 3 vivos sigue habiendo mayoría para
elegir maestro. Además, todo lo que habla con Elasticsearch tiene la lista de los **tres**
nodos: Kibana (`elasticsearch.hosts`), Logstash y Metricbeat (`hosts`) y la API (`ES_URL`).

Evidencias de la prueba ya hecha: [`evidencias_stack-elk/evidencias.md`](evidencias_stack-elk/evidencias.md).

### 7.1 Estado inicial

```
GET _cluster/health
GET _cat/nodes?v&h=name,ip,master
GET _cat/shards/neae-chunks?v&h=index,shard,prirep,state,docs,node
GET neae-chunks/_count                 // apuntar el número (2.863)
```

### 7.2 Tirar el nodo 1 (el maestro)

Es el caso más exigente: se cae el maestro.

```bash
# Terminal de node-1
cd ~/stack-elk/nodo1
kill $(cat pid.txt)                    # parada ordenada (el PID lo guardó -p pid.txt)
# Si no existe pid.txt:  pkill -f "stack-elk/nodo1"
# (kill -9 $(cat pid.txt) simula una caída brusca: mismo resultado, tarda unos segundos más)
```

Enseñar justo después en Dev Tools (Kibana ya habla con node-2 o node-3):

```
GET _cluster/health                    // yellow: faltan réplicas, NO datos; number_of_nodes 2
GET _cat/nodes?v&h=name,ip,master      // node-2 o node-3 tiene ahora el * de maestro
GET neae-chunks/_count                 // el mismo número que antes: 100 % de los datos
GET neae-chunks/_search
{ "size": 1, "_source": ["titulo_documento"], "query": { "match": { "texto": "dislexia" } } }
GET _cat/shards/neae-chunks?v&h=index,shard,prirep,state,node   // réplicas UNASSIGNED
GET _cluster/allocation/explain        // por qué: espera 1 min por si el nodo vuelve
```

**Kibana sigue funcionando** (terminal de logstash-kibana):

```bash
grep elasticsearch.hosts ~/stack-elk/kibana-9.5.7/config/kibana.yml   # los 3 nodos
curl -s http://192.168.136.213:5601/api/status | head -c 200; echo     # "available"
```

Y en el navegador abrir un dashboard: carga normal. En Alerts / Stack Monitoring saltan
*Nodes changed* y *Cluster health (yellow)*.

**El chatbot sigue respondiendo** (servidor GPU):

```bash
curl -s localhost:8000/salud; echo
```

Y una pregunta en el chatbot desde el navegador.

**Al cabo de 1-2 minutos:** `GET _cluster/health` → **green con 2 nodos**: se han vuelto a
copiar las réplicas que faltaban.

### 7.3 Levantar el nodo 1

```bash
cd ~/stack-elk/nodo1
bin/elasticsearch -d -p pid.txt                  # -d = en segundo plano
tail -f logs/g2.log                              # ver cómo se une (Ctrl+C para salir)
```

```
GET _cat/nodes?v&h=name,ip,master      // 3 nodos; el maestro NO vuelve a node-1
GET _cluster/health                    // green
```

### 7.4 Con cualquier nodo

Repetir 7.2 y 7.3 con `nodo2` o `nodo3`. Esperar a **verde** antes de tirar el siguiente.

### 7.5 Levantar el clúster desde cualquier nodo (solo si lo pide; al final)

Implica parar los 3 nodos: Kibana y el chatbot dejan de funcionar un par de minutos.

```bash
# En cada nodo (cada uno en su VM)
cd ~/stack-elk/nodoN && kill $(cat pid.txt)

# Arrancar PRIMERO el que diga el profesor, por ejemplo node-2:
cd ~/stack-elk/nodo2 && bin/elasticsearch -d -p pid.txt && tail -f logs/g2.log
# Luego otro, por ejemplo node-1, y al final node-3
cd ~/stack-elk/nodo1 && bin/elasticsearch -d -p pid.txt
```

En la presentación se hizo así: se paró node-3, se arrancaron node-2 y node-1 y después
node-3, comprobando `GET _cluster/health` y `GET _cat/nodes?v` en cada paso.

Solo, espera (`master not discovered yet`): un nodo de 3 no es mayoría y no se pone de
maestro, para evitar dos clústeres a la vez (*split brain*). Al arrancar un segundo nodo
(cualquiera) ya hay mayoría y el clúster responde; con el tercero, verde. Funciona empezando
por cualquiera porque los 3 tienen la misma `discovery.seed_hosts`.

---

## 8. API keys (5 %)

### Qué tenemos (`elastic/seguridad/api_keys_g2.json`, sin secretos)

| Clave | Para quién | Índices | Permisos |
|---|---|---|---|
| `neae-carga-v2` | Script de carga `06_cargar_elastic.py` | `neae-chunks*` | `index`, `delete`, `read`, `view_index_metadata`, `maintenance`; clúster `monitor` |
| `neae-api-lectura` | API del chatbot | `neae-chunks*` | Solo `read` y `view_index_metadata` |
| `metricbeat-g2` | Metricbeat | `metricbeat-*` | `create_index`, `write`, `manage`, `auto_configure`; clúster `monitor`, `manage_index_templates`, `manage_ilm` |
| `APIKEY para los indices neae y scraping` | Logstash | `neae-*`, `scraping-*` | Ver el apartado 14 |

Logstash, Metricbeat, los scripts y la API usan **API key, no usuario y contraseña**. Los
secretos están solo en las máquinas y en el `.env` (que no se sube al repo).

### Comandos

```
GET _security/api_key?owner=false&active_only=true&filter_path=api_keys.id,api_keys.name,api_keys.role_descriptors
GET _security/api_key?name=neae-api-lectura
```

**Crear una clave de solo lectura para un índice** (demostración):

```
POST _security/api_key
{
  "name": "defensa-solo-lectura",
  "expiration": "1d",
  "role_descriptors": {
    "lectura_chunks": {
      "cluster": [],
      "indices": [ { "names": ["neae-chunks"], "privileges": ["read"] } ]
    }
  },
  "metadata": { "para": "demostración en la defensa" }
}
```

Devuelve `id`, `api_key` y `encoded`. **Probar que lee pero no puede escribir ni borrar**
(terminal de un nodo, con el `encoded`):

```bash
K="<encoded>"
CA=~/stack-elk/nodo2/config/certs/http_ca.crt
curl -s --cacert $CA -H "Authorization: ApiKey $K" "https://192.168.136.254:9200/neae-chunks/_count"; echo
#   -> {"count":2863,...}  : leer, SÍ
curl -s --cacert $CA -H "Authorization: ApiKey $K" -X POST "https://192.168.136.254:9200/neae-chunks/_doc" \
     -H "Content-Type: application/json" -d '{"texto":"no deberia entrar"}'; echo
#   -> 403 security_exception : escribir, NO
curl -s --cacert $CA -H "Authorization: ApiKey $K" "https://192.168.136.254:9200/neae-consultas-activo/_count"; echo
#   -> 403 : otro índice, NO
```

**Revocarla:**

```
DELETE _security/api_key
{ "name": "defensa-solo-lectura" }
```

---

## 9. Ciclo de vida de los índices, ILM (5 %)

### Qué tenemos

| Política | Para | Hot (rollover) | Warm | Cold | Delete |
|---|---|---|---|---|---|
| `politica-scraping-neae-g2` | alias `scraping-neae` | cada **1 día** o 10 GB por shard | 7 d: force merge + solo lectura | 30 d | 90 d |
| `politica-consultas-chatbot-g2` | data stream `neae-consultas-activo` | cada **7 días** o 10 GB | 7 d: force merge + solo lectura | 30 d | 90 d |

Rollover + **alias** (scraping) o **data stream** (consultas) + **index template** que aplica
la política a cada índice nuevo. Los logs del scraping rotan a diario porque el enunciado pide
un índice por día; las consultas son pocas y rotan por semanas. A los 90 días se borran: no
guardamos historial de consultas más de lo necesario (minimización de datos, RGPD).

### Comandos

```
GET _ilm/policy/politica-scraping-neae-g2
GET _ilm/policy/politica-consultas-chatbot-g2
GET scraping-neae-*/_ilm/explain?filter_path=indices.*.index,indices.*.phase,indices.*.action,indices.*.age
GET .ds-neae-consultas-activo-*/_ilm/explain?filter_path=indices.*.index,indices.*.phase,indices.*.age
GET _alias/scraping-neae                   // cuál es el índice de escritura (is_write_index)
GET _data_stream/neae-consultas-activo     // índices de respaldo y política

// Forzar un rollover para enseñarlo (crea el siguiente índice y mueve el alias)
POST scraping-neae/_rollover
GET _cat/indices/scraping-neae-*?v&s=index
```

---

## 10. Historial de consultas del chatbot

Cada pregunta al chatbot se guarda **sin datos personales** (`chatbot/anonimizar.py`) en el
data stream `neae-consultas-activo`, a través de Logstash :8081: fecha, pregunta, respuesta,
fuentes, herramientas del agente, tiempo de respuesta, si se abstuvo y la nota del reranker.

```
GET neae-consultas-activo/_mapping
GET neae-consultas-activo/_search
{ "size": 3, "sort": [{ "@timestamp": "desc" }],
  "_source": ["@timestamp", "pregunta", "tiempo_respuesta_ms", "abstencion", "etapa", "herramientas"] }

// Preguntas sin respuesta de la última semana (qué falta en el corpus)
POST neae-consultas-activo/_search
{ "size": 10, "sort": [{ "@timestamp": "desc" }],
  "query": { "bool": { "filter": [
    { "term": { "abstencion": true } },
    { "range": { "@timestamp": { "gte": "now-7d" } } } ] } },
  "_source": ["@timestamp", "pregunta", "mejor_nota_reranker"] }
```

---

## 11. Kibana: dashboards y alertas (10 %)

### Dashboards (`Dashboards_ELK/*.ndjson`)

| Dashboard | Qué enseña |
|---|---|
| **Monitorizacion Infraestructura G2** | CPU, memoria, disco y red de las VMs (Metricbeat) |
| **NEAE - Consultas** | Uso del chatbot: consultas por día y por hora, tiempos de respuesta, preguntas sin respuesta, herramientas del agente |
| **NEAE · Casos** / **Casos en tiempo real** | Casos de aula que llegan por Kafka, por necesidad y en el tiempo |
| **Actividad Scraping Inklusiogunea G2** | Páginas descargadas por día, errores HTTP, secciones de la web |

Kibana → Dashboards → abrir cada uno. Para importarlos en otro Kibana: Stack Management →
Saved Objects → Import → el `.ndjson`.

### Alertas (licencia Basic: conectores **Index** y **Server log**)

| Regla | Condición |
|---|---|
| Alerta RAM > 85 % | `system.memory.actual.used.pct` > 0,85 por máquina |
| Alerta CPU > 85 % | CPU por máquina |
| Alerta disco > 85 % | `system.filesystem.used.pct` > 0,85 |
| Metricbeat sin datos (5 min) | No llega nada a `metricbeat-*`: se ha caído una VM o el beat |
| Muchas consultas sin respuesta | Más de 5 abstenciones del chatbot en 1 hora |
| De Stack Monitoring | *Nodes changed*, *Cluster health*, CPU/disco de los nodos |

Cada disparo escribe un documento en el índice `alertas-reto1` y una línea en el log de Kibana.
Las reglas se crean con `python elastic/kibana/crear_alertas.py`.

```
GET kbn:/api/alerting/rules/_find?per_page=50&fields=name,enabled,rule_type_id,schedule
GET alertas-reto1/_search
{ "size": 5 }
```

(`kbn:` en Dev Tools llama a la API de Kibana en vez de a la de Elasticsearch.)

---

## 12. "Bórrame esto" y otras operaciones en directo

> **No borrar índices reales del proyecto delante del profesor.** Si pide borrar algo, crear
> antes un índice de prueba y borrar ese, explicando que con los reales es igual. Además,
> Elasticsearch no deja borrar con comodines (`DELETE neae-*`) porque
> `action.destructive_requires_name` está activado por defecto: hay que escribir el nombre
> exacto.

### Crear, consultar y borrar un índice de prueba

```
PUT prueba-defensa
{ "settings": { "number_of_shards": 2, "number_of_replicas": 1 },
  "mappings": { "properties": {
    "titulo":    { "type": "text", "analyzer": "spanish" },
    "necesidad": { "type": "keyword" },
    "fecha":     { "type": "date" } } } }

POST prueba-defensa/_bulk
{ "index": {} }
{ "titulo": "Pautas para el aula con TDAH", "necesidad": "tdah", "fecha": "2026-12-15" }
{ "index": {} }
{ "titulo": "Guía de dislexia en secundaria", "necesidad": "dislexia", "fecha": "2026-12-15" }
{ "index": {} }
{ "titulo": "Protocolo de autismo", "necesidad": "tea", "fecha": "2026-12-14" }

GET _cat/indices/prueba-defensa?v
GET _cat/shards/prueba-defensa?v                  // 2 primarios + 2 réplicas, en nodos distintos
GET prueba-defensa/_search
GET prueba-defensa/_count
```

### Borrar documentos

```
// Uno por id
GET prueba-defensa/_search?filter_path=hits.hits._id,hits.hits._source.titulo
DELETE prueba-defensa/_doc/<id>

// Varios con una consulta
POST prueba-defensa/_delete_by_query
{ "query": { "term": { "necesidad": "tea" } } }

// Actualizar con una consulta
POST prueba-defensa/_update_by_query
{ "query": { "term": { "necesidad": "tdah" } },
  "script": { "source": "ctx._source.necesidad = 'tdah_revisado'" } }
```

### Borrar el índice

```
DELETE prueba-defensa
GET _cat/indices/prueba-*?v                       // ya no está
```

### Otras que puede pedir

```
// Ver un documento concreto del índice principal
GET neae-chunks/_search
{ "size": 1, "_source": { "excludes": ["embedding"] } }

// Contar por un campo
GET neae-chunks/_count
{ "query": { "term": { "tipo_necesidad": "tea" } } }

// Copiar un índice a otro (reindex), por ejemplo para cambiar el mapping
POST _reindex
{ "source": { "index": "neae-chunks", "query": { "term": { "tipo_necesidad": "tdah" } } },
  "dest":   { "index": "prueba-reindex" } }
DELETE prueba-reindex

// Cerrar y abrir un índice (cerrado no ocupa memoria ni se puede buscar)
POST prueba-defensa/_close
POST prueba-defensa/_open

// Añadir un alias
POST _aliases
{ "actions": [ { "add": { "index": "neae-chunks", "alias": "guias" } } ] }
GET guias/_count
POST _aliases
{ "actions": [ { "remove": { "index": "neae-chunks", "alias": "guias" } } ] }

// Tamaño en disco y reparto de shards por nodo
GET _cat/allocation?v
GET _cat/indices?v&s=store.size:desc&h=index,docs.count,store.size&bytes=mb

// Repositorio de snapshots (path.repo = /home/g2/snapshots en cada nodo)
GET _snapshot
```

> Un snapshot con un repositorio `fs` necesita que `/home/g2/snapshots` sea **la misma
> carpeta compartida** en los tres nodos (por ejemplo, por NFS). Si no lo es,
> `POST _snapshot/<repo>/_verify` falla: decirlo así si lo pregunta.

---

## 13. Preguntas que puede hacer el profesor

**¿Qué problemas tuvisteis al montarlo?** (del documento de planteamiento de los nodos)

| Problema | Causa | Solución |
|---|---|---|
| Nodo que no arranca (error 137) | Falta de memoria en el contenedor | Heap fijo de 1 GB en `jvm.options.d/memoria.options` |
| Logstash no arrancaba (exit 127) | `scraping.log` no existía y se lanzaba desde `config/` | `touch` del fichero y arrancar desde la raíz de Logstash |
| Metricbeat: `401 invalid ApiKey` | Se puso la clave en formato *Encoded* (Base64) y Beats pide `id:secreto` | `base64 -d` para sacar `id:secreto` |
| Metricbeat: `403` en `setup -e` | La clave restringida no puede importar dashboards en Kibana | `setup --index-management -e` y dashboards propios |
| Kibana no arrancaba tras generar las claves de cifrado | Se pegó toda la salida de `kibana-encryption-keys generate` en `kibana.yml` | Dejar solo las 3 líneas `xpack.*.encryptionKey` |
| SSH colgado al lanzar Metricbeat en remoto | `nohup ... &` dejaba abierta la entrada estándar | `< /dev/null` |

**¿Por qué amarillo y no rojo al caer un nodo?** Amarillo = todos los primarios están
asignados (todos los datos se leen y escriben), pero falta alguna réplica. Rojo = falta algún
primario. Con 1 réplica, al caer un nodo su réplica en otro nodo pasa a ser el primario.

**¿Por qué vuelve a verde con 2 nodos?** Con 1 primario + 1 réplica basta con 2 nodos para
ponerlos en sitios distintos. Elasticsearch vuelve a copiar las réplicas que faltaban.

**¿Y si caen dos nodos?** El que queda no es mayoría (1 de 3), no se elige maestro y el
clúster deja de aceptar peticiones hasta que vuelva otro. Es a propósito, para evitar el
*split brain*. Para aguantar dos caídas harían falta 5 nodos con rol de maestro.

**¿Por qué tarda un minuto en recolocar las réplicas?** `index.unassigned.node_left.delayed_timeout`
(1 minuto por defecto): si el nodo vuelve enseguida, no se copian sus datos por la red.

**¿Cómo sabe Kibana a qué nodo conectarse?** `elasticsearch.hosts` tiene los 3; si uno no
responde, usa otro. Igual Logstash y Metricbeat (`hosts`) y la API (`ES_URL`).

**¿Para qué sirve `discovery.seed_hosts`? ¿Y `cluster.initial_master_nodes`?** El primero dice
a quién llamar al arrancar (los 3, igual en todos). El segundo solo se usa la primera vez que
se crea el clúster; luego se ignora.

**¿Por qué 1 shard?** El índice es pequeño (miles de documentos, pocos MB). Más shards
reparten una búsqueda pequeña en trozos y la hacen más lenta; la recomendación es shards de
10-50 GB. La redundancia la dan las réplicas, no los shards.

**`filter` o `must`?** `filter` no calcula puntuación y se cachea: para condiciones de sí/no
(necesidad, fechas). `must` para lo que tiene que influir en el orden (el texto buscado).

**¿Qué es el `sincedb`?** Un fichero donde el input `file` de Logstash guarda hasta qué byte
ha leído de cada fichero (por inodo). Al reiniciar sigue desde ahí y no duplica.

**¿Por qué un índice por día para el scraping?** Lo pide el enunciado, y además así se borran
días enteros a los 90 días sin `delete_by_query` (borrar un índice es instantáneo; borrar
documentos sueltos, no).

**¿Por qué data stream para las consultas?** Son datos de solo añadir con fecha
(`@timestamp`): el data stream gestiona solo el rollover y los índices de respaldo.

**¿La comunicación va cifrada?** Sí: TLS en HTTP (9200) y entre nodos (9300), con X-Pack, y
autenticación con usuario o API key para todo.

**¿Cómo se suma el chatbot al ELK?** Cada pregunta se anonimiza y se envía a Logstash :8081
en un hilo aparte (si Logstash cae, el chat sigue); acaba en `neae-consultas-activo` y de ahí
al dashboard *NEAE - Consultas*.

---

## 14. Puntos débiles que conviene conocer

Mejor decirlos nosotros, con su solución, que que los encuentre el profesor:

| Punto | Explicación y solución |
|---|---|
| La API key de Logstash no tiene `role_descriptors` | Hereda los permisos del usuario `elastic` (todo). Lo correcto: una clave con `create_doc`/`create_index`/`auto_configure` solo en `neae-*` y `scraping-*`, como el ejemplo del apartado 8 |
| Certificados | Logstash y Metricbeat ya comprueban el certificado (`ssl_certificate_authorities` con `http_ca.crt` y `ssl_verification_mode => "full"`), como la API (`ES_CA_CERT`) |
| `cluster.initial_master_nodes` sigue en node-1 | No afecta (se ignora tras crear el clúster); se quita borrando la línea y reiniciando ese nodo |
| Índices diarios de scraping antiguos sin ILM | `scraping-neae-2026.12.04` a `.11` son de antes de la política; se dejan como histórico para no tocar datos. Los nuevos sí los gestiona ILM |
| `neae-casos-g2` sin template propio | Usa mapping dinámico; funciona, pero los textos quedan como `text` + `keyword` |

---

## 15. Si algo no sale

| Problema | Qué hacer |
|---|---|
| Un nodo no vuelve a unirse | `tail -n 50 ~/stack-elk/nodoN/logs/g2.log`; comprobar el puerto de los otros: `nc -zv 192.168.136.254 9300` |
| Amarillo más de 5 minutos | `GET _cluster/allocation/explain`; si es el disco, `GET _cat/allocation?v` |
| Kibana no carga justo tras la caída | Esperar unos 30 s (cambia de nodo); `curl -s http://192.168.136.213:5601/api/status` |
| `bin/elasticsearch -d` no arranca | Ver el log; si el puerto está en uso, el proceso anterior sigue vivo: `pgrep -f stack-elk/nodoN -a` |
| Error 137 al arrancar un nodo | Se ha quedado sin memoria: el heap está fijado en `config/jvm.options.d/memoria.options` (`-Xms1g`, `-Xmx1g`); `free -h` para ver la RAM libre |
| Réplicas sin asignar que no se recolocan | `POST _cluster/reroute?retry_failed=true` |
| Logstash arranca y se cae | Arrancarlo desde `~/stack-elk/logstash-9.5.7` (no desde `config/`) y comprobar que existe `/home/g2/datos/scraping.log` |
| En Discover no salen los logs antiguos | Ampliar el rango de tiempo (arriba a la derecha) a *Last 30 days* |
| Logstash no recibe | `curl -s localhost:9600/_node/pipelines?pretty`; `ps -ef \| grep [l]ogstash` |
| No llegan métricas | `metricbeat test output` en esa VM |
| El chatbot no responde | `docker ps --filter name=neae-api` y `curl localhost:8000/salud` en el servidor GPU |
| Error 403 en Dev Tools | Estás con un usuario o clave sin permisos: entrar en Kibana como `elastic` |
