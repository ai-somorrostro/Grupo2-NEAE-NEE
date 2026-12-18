# Guía paso a paso: caída y recuperación de un nodo Elasticsearch

Guía rápida para demostrar en directo ante el profesor la alta disponibilidad del clúster `g2` (3 nodos con `number_of_replicas: 1` y roles `master, data, ingest` en los tres).

## 0. Máquinas y rutas del clúster

| Máquina | IP | Nodo / Servicio | Ruta en la VM |
|---|---|---|---|
| `g2-es-node-1` | `192.168.136.232` | `node-1` (Elasticsearch) | `~/stack-elk/nodo1/` |
| `g2-es-node-2` | `192.168.136.254` | `node-2` (Elasticsearch) | `~/stack-elk/nodo2/` |
| `g2-es-node-3` | `192.168.136.247` | `node-3` (Elasticsearch) | `~/stack-elk/nodo3/` |
| `g2-logstash-kibana` | `192.168.136.213` | Kibana (`:5601`) y Logstash (`:8080–8082`) | `~/stack-elk/kibana-9.5.7/` |
| Servidor GPU | `192.168.136.227` (`-p 2202`) | API, Frontend Streamlit (`:8501`), Kafka, Postgres | `~/docker` |

---

## 1. Estado inicial: ver los 3 nodos en verde

1. Abrir **Kibana** (`http://192.168.136.213:5601`).
2. Ir al menú lateral (`☰`) → **Management** → **Dev Tools** (*Console*).
3. Ejecutar:

```http
GET _cluster/health
GET _cat/nodes?v
GET _cat/shards/neae-*?v
```

**Qué enseñar:**
- `"status": "green"`, `"number_of_nodes": 3` y `"unassigned_shards": 0`.
- En `_cat/nodes?v` aparecen `node-1`, `node-2` y `node-3` con rol `dim` (`data, ingest, master`) y uno marcado con `*` como maestro.
- En `_cat/shards/neae-*?v` cada índice tiene shard primario (`p`) y réplica (`r`) repartidos en distintos nodos (`STARTED`).

---

## 2. Desconectar (matar) un nodo

### Opción A: Tirar `node-2` (nodo normal de datos/réplica)

Conectar por SSH a `g2-es-node-2`:

```bash
ssh g2@192.168.136.254
```

1. Buscar el proceso de Elasticsearch:

   ```bash
   pgrep -af elasticsearch
   ```

   *(El primer número que aparece es el `PID`.)*

2. Detener el nodo:

   ```bash
   # Parada ordenada (o con el archivo pid si se arrancó con -p):
   kill <PID>

   # Alternativa para simular una caída brusca sin apagado ordenado:
   kill -9 <PID>
   ```

3. Comprobar que el proceso ha terminado (no debe devolver nada):

   ```bash
   pgrep -af elasticsearch
   ```

### Opción B: Tirar `node-1` (nodo maestro)

El procedimiento es exactamente el mismo en `g2-es-node-1` (`ssh g2@192.168.136.232`). Como los 3 nodos tienen rol `master` y Kibana apunta a las 3 IPs en `elasticsearch.hosts`, `node-2` o `node-3` gana la elección de maestro automáticamente y Kibana sigue disponible.

---

## 3. Comprobar que el nodo está caído pero todo sigue funcionando

Volver a **Kibana → Dev Tools** y ejecutar de nuevo:

```http
GET _cluster/health
GET _cat/nodes?v
GET _cat/shards/neae-*?v
```

**Qué ocurre y qué explicar:**

1. **Un nodo menos:** en `_cat/nodes?v` solo salen 2 nodos (`node-1` y `node-3`). Si se tiró `node-1`, el `*` de maestro habrá pasado a otro nodo.
2. **Transición `yellow` → `green`:**
   - Al instante pasa a `"status": "yellow"` y en `_cat/shards/neae-*?v` las réplicas (`r`) que estaban en el nodo caído aparecen como `UNASSIGNED`, mientras que los shards primarios (`p`) siguen `STARTED` en los nodos vivos.
   - Pasado un momento (~1 minuto), Elasticsearch recoloca las réplicas entre los 2 nodos que quedan y el clúster vuelve a `"status": "green"` con 2 nodos.
3. **Servicio 100 % operativo:**
   - **Chatbot** (`http://localhost:8501` vía túnel SSH): hacer cualquier pregunta; responde con normalidad porque `ES_URL` contiene los 3 nodos y la API hace failover automático.
   - **Kibana** (`http://192.168.136.213:5601/api/status`): sigue en `available` y los dashboards cargan.

---

## 4. Volver a levantar el nodo y recuperar el clúster

1. En la terminal SSH del nodo caído (por ejemplo `g2-es-node-2`):

   ```bash
   ~/stack-elk/nodo2/bin/elasticsearch -d -p ~/stack-elk/nodo2/es.pid
   ```

   *(Cambiar `nodo2` por `nodo1` o `nodo3` si se detuvo otro nodo. Si en la VM está configurado como servicio `systemd`, usar `sudo systemctl start elasticsearch`.)*

2. Esperar ~15–20 segundos a que contacte con `discovery.seed_hosts` (puerto `9300`).
3. Comprobar en **Kibana → Dev Tools**:

   ```http
   GET _cluster/health
   GET _cat/nodes?v
   GET _cat/shards/neae-*?v
   ```

**Resultado esperado:** `"number_of_nodes": 3`, los 3 nodos visibles en `_cat/nodes?v`, shards rebalanceados y `"status": "green"` con `"unassigned_shards": 0`.

---

## Anexo: comandos rápidos de arranque desde cero

- **Nodos Elasticsearch** (en cada VM `nodo1`, `nodo2`, `nodo3`):
  ```bash
  ~/stack-elk/nodo1/bin/elasticsearch -d -p ~/stack-elk/nodo1/es.pid
  ```
- **Kibana y Logstash** (en `192.168.136.213`):
  ```bash
  nohup ~/stack-elk/kibana-9.5.7/bin/kibana > ~/stack-elk/kibana.log 2>&1 &
  nohup ~/stack-elk/logstash-9.5.7/bin/logstash > ~/stack-elk/logstash.log 2>&1 &
  ```
- **Chatbot, API, Kafka y PostgreSQL** (en el servidor GPU `192.168.136.227:2202`):
  ```bash
  ssh -p 2202 -L 8501:localhost:8501 -L 8080:localhost:8080 g2@192.168.136.227
  cd ~/docker && docker compose -p grupo2-neae-nee up -d
  ```
