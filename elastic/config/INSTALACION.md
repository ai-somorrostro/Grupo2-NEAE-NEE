# Instalar el stack ELK desde cero

Pasos para volver a montar el clúster `g2` igual que está: tres nodos de Elasticsearch 9.5.7,
Kibana y Logstash 9.5.7 en otra máquina y Metricbeat en las cinco. Todo se instala desde el
`.tar.gz` oficial en `~/stack-elk/` del usuario `g2`, sin `apt` ni systemd (los procesos se
arrancan a mano, como en [`docs/defensa_bda.md`](../../docs/defensa_bda.md)).

| Máquina | IP | Qué lleva |
|---|---|---|
| g2-es-node-1 | 192.168.136.232 | Elasticsearch `node-1` (`~/stack-elk/nodo1`) + Metricbeat |
| g2-es-node-2 | 192.168.136.254 | Elasticsearch `node-2` (`~/stack-elk/nodo2`) + Metricbeat |
| g2-es-node-3 | 192.168.136.247 | Elasticsearch `node-3` (`~/stack-elk/nodo3`) + Metricbeat |
| g2-logstash-kibana | 192.168.136.213 | Kibana, Logstash + Metricbeat |
| g2-gpu | 192.168.136.227 | API, chatbot, Kafka, PostgreSQL (Docker) + Metricbeat |

Puertos: 9200 (HTTP de Elasticsearch, con TLS), 9300 (transporte entre nodos, con TLS), 5601
(Kibana), 8080-8082 (entradas HTTP de Logstash).

## 1. Preparar cada nodo de Elasticsearch

En las tres máquinas de Elasticsearch:

```bash
# Elasticsearch necesita muchas zonas de memoria mapeada (si no, no arranca en modo producción)
echo "vm.max_map_count=262144" | sudo tee /etc/sysctl.d/99-elasticsearch.conf
sudo sysctl --system

# Y poder abrir muchos ficheros
echo "g2 - nofile 65535" | sudo tee /etc/security/limits.d/elasticsearch.conf
# (cerrar sesión y volver a entrar; comprobar con: ulimit -n)

mkdir -p ~/stack-elk ~/snapshots && cd ~/stack-elk
curl -O https://artifacts.elastic.co/downloads/elasticsearch/elasticsearch-9.5.7-linux-x86_64.tar.gz
curl -O https://artifacts.elastic.co/downloads/elasticsearch/elasticsearch-9.5.7-linux-x86_64.tar.gz.sha512
shasum -a 512 -c elasticsearch-9.5.7-linux-x86_64.tar.gz.sha512
tar -xzf elasticsearch-9.5.7-linux-x86_64.tar.gz
mv elasticsearch-9.5.7 nodo1        # nodo2 y nodo3 en las otras máquinas
```

## 2. Primer nodo (`node-1`, 192.168.136.232)

1. Poner en `~/stack-elk/nodo1/config/elasticsearch.yml` solo esto (la seguridad la añade
   Elasticsearch al arrancar por primera vez):

   ```yaml
   cluster.name: g2
   node.name: node-1
   node.roles: [ master, data, ingest ]
   network.host: [192.168.136.232, 127.0.0.1]
   path.repo: ["/home/g2/snapshots"]
   ```

2. Arrancarlo en primer plano la primera vez:

   ```bash
   cd ~/stack-elk/nodo1 && bin/elasticsearch
   ```

   Al ser el primer arranque, Elasticsearch **configura la seguridad solo**: genera la CA y los
   certificados en `config/certs/` (`http_ca.crt`, `http.p12`, `transport.p12`), añade a
   `elasticsearch.yml` el bloque `xpack.security.*` y `cluster.initial_master_nodes: ["node-1"]`,
   y escribe por pantalla la contraseña de `elastic` y un token para Kibana. Guardar la
   contraseña (si se pierde: `bin/elasticsearch-reset-password -u elastic`).

3. Comprobar desde otra terminal:

   ```bash
   curl --cacert ~/stack-elk/nodo1/config/certs/http_ca.crt -u elastic https://192.168.136.232:9200
   ```

## 3. Unir `node-2` y `node-3`

1. En **node-1**, crear un token de unión (dura 30 minutos):

   ```bash
   cd ~/stack-elk/nodo1 && bin/elasticsearch-create-enrollment-token -s node
   ```

2. En **node-2**, con `elasticsearch.yml` solo con `cluster.name`, `node.name: node-2`,
   `node.roles`, `network.host: [192.168.136.254, 127.0.0.1]` y `path.repo`, arrancar con el token:

   ```bash
   cd ~/stack-elk/nodo2 && bin/elasticsearch --enrollment-token <TOKEN>
   ```

   El nodo pide a node-1 la CA y sus certificados, los guarda en `config/certs/` y entra en el
   clúster. Repetir en **node-3** (192.168.136.247) con otro token.

3. Cuando están los tres, parar cada nodo (`Ctrl+C`) y dejar su `elasticsearch.yml` como el del
   repositorio ([`elasticsearch-nodo1.yml`](elasticsearch-nodo1.yml),
   [`-nodo2.yml`](elasticsearch-nodo2.yml), [`-nodo3.yml`](elasticsearch-nodo3.yml)): lo
   importante es que **los tres** tengan en `discovery.seed_hosts` las tres IP con el puerto 9300
   (el token solo pone la de node-1), para que cualquiera encuentre a los otros al reiniciarse.

4. Arrancar los tres en segundo plano:

   ```bash
   cd ~/stack-elk/nodoN && bin/elasticsearch -d -p pid.txt
   ```

5. Comprobar (Kibana → Dev Tools o `curl`):

   ```
   GET _cat/nodes?v&h=name,ip,node.role,master     // 3 nodos, "dim", uno con *
   GET _cluster/health                              // "status": "green", "number_of_nodes": 3
   ```

`cluster.initial_master_nodes` solo sirve para el **primer** arranque del clúster. Una vez
formado se puede quitar de node-1; si se deja, se ignora (el clúster ya tiene su configuración de
votación guardada).

## 4. Kibana (192.168.136.213)

```bash
mkdir -p ~/stack-elk/certs && cd ~/stack-elk
curl -O https://artifacts.elastic.co/downloads/kibana/kibana-9.5.7-linux-x86_64.tar.gz
tar -xzf kibana-9.5.7-linux-x86_64.tar.gz

# La CA del clúster, para Kibana, Logstash y Metricbeat de esta máquina
scp g2@192.168.136.232:~/stack-elk/nodo1/config/certs/http_ca.crt ~/stack-elk/certs/http_ca.crt
```

1. Token de servicio para que Kibana se conecte al clúster. Se crea **con la API** (no con
   `bin/elasticsearch-service-tokens`, que lo guarda en un fichero de un solo nodo): así vale en
   los tres nodos y Kibana puede cambiar de nodo si cae uno.

   ```json
   POST _security/service/elastic/kibana/credential/token/kibana-g2
   ```

2. Claves de cifrado: `bin/kibana-encryption-keys generate` (da las tres `xpack.*.encryptionKey`).

3. Copiar [`kibana.yml.example`](kibana.yml.example) a `~/stack-elk/kibana-9.5.7/config/kibana.yml`
   y poner el token, las claves y la CA (`elasticsearch.ssl.certificateAuthorities:
   [/home/g2/stack-elk/certs/http_ca.crt]`). `elasticsearch.hosts` lleva **los tres nodos**: si
   cae uno, Kibana sigue con los otros dos
   ([prueba](../../docs/evidencias_stack-elk/consultas/kibana_nodo1_caido.txt)).

4. Arrancar y abrir `http://192.168.136.213:5601` (usuario `elastic`):

   ```bash
   cd ~/stack-elk/kibana-9.5.7 && nohup bin/kibana > kibana.log 2>&1 &
   tail -f kibana.log        # "Kibana is now available"
   ```

## 5. Logstash (192.168.136.213)

```bash
cd ~/stack-elk
curl -O https://artifacts.elastic.co/downloads/logstash/logstash-9.5.7-linux-x86_64.tar.gz
tar -xzf logstash-9.5.7-linux-x86_64.tar.gz
mkdir -p ~/datos                       # scraping.log y el sincedb del pipeline de scraping
```

1. Antes, en Kibana: crear las plantillas y las políticas ILM
   ([`../index_templates/README.md`](../index_templates/README.md),
   [`../ilm/README.md`](../ilm/README.md)), el alias de scraping con date math, y la API key de
   Logstash ([`../seguridad/README.md`](../seguridad/README.md)).
2. Copiar [`../logstash/pipelines.yml`](../logstash/pipelines.yml) a
   `~/stack-elk/logstash-9.5.7/config/` y las carpetas `casos_neae/`, `consultas_chatbot/` y
   `scraping_logs/` a `~/stack-elk/logstash-9.5.7/config/`.
3. En cada carpeta, copiar `20-output_*.conf.example` a `20-output_*.conf` y poner la API key
   (estos `.conf` no se suben a Git).
4. Comprobar y arrancar desde la raíz de Logstash:

   ```bash
   cd ~/stack-elk/logstash-9.5.7
   bin/logstash -t                                  # "Configuration OK"
   nohup bin/logstash > ~/logstash.log 2>&1 &
   grep running_pipelines ~/logstash.log            # [:casos_neae, :consultas_chatbot, :scraping_logs]
   curl -s localhost:9600/_node/pipelines?pretty | grep -E '"(casos_neae|consultas_chatbot|scraping_logs)"'
   ```

## 6. Metricbeat (las cinco máquinas)

Pasos en [`../metricbeat/README.md`](../metricbeat/README.md).

## 7. Comprobación final

```
GET _cluster/health                                   // green, 3 nodos
GET _cat/indices/neae-*,scraping-neae-*,metricbeat-*?v&s=index
GET metricbeat-*/_search?size=0
{ "query": { "range": { "@timestamp": { "gte": "now-5m" } } },
  "aggs": { "maquinas": { "terms": { "field": "host.name" } } } }   // las 5 máquinas
```

Después, importar los dashboards (`Dashboards_ELK/*.ndjson`, con **Overwrite**) y crear las
alertas (`python elastic/kibana/crear_alertas.py`).
