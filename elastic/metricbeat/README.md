# Metricbeat del stack ELK

Metricbeat 9.6.0 recoge métricas del sistema operativo de las máquinas del stack y las
envía a Elasticsearch (`metricbeat-*`). Las reglas de alerta de RAM, CPU y disco y los
dashboards de infraestructura dependen de estos datos.

## Módulos activos

`modules.d/system.yml` activa el módulo `system` con los metricsets:

- `cpu`: uso de CPU por núcleo y total;
- `memory`: memoria usada, libre y porcentaje (`system.memory.actual.used.pct`, usado por la
  alerta `Alerta RAM > 85%`);
- `diskio`: operaciones y bytes de disco;
- `filesystem`: uso y porcentaje de cada sistema de ficheros;
- `network`: bytes de red entrantes y salientes por interfaz (panel de ancho de banda del
  dashboard `Monitorizacion Infraestructura G2`);
- `load` y `fsstat`: carga media y estadísticas de sistemas de ficheros.

## Configuración

El ejemplo versionado está en [`metricbeat.yml.example`](metricbeat.yml.example) (sin
secretos) y los módulos en [`modules.d/system.yml`](modules.d/system.yml). La configuración
real de cada máquina se crea copiándolo y poniendo la API key restringida `metricbeat-g2` y la
CA del clúster:

```yaml
output.elasticsearch:
  hosts: ["https://192.168.136.232:9200", "https://192.168.136.254:9200", "https://192.168.136.247:9200"]
  api_key: "ID:TU_SECRETO"
  ssl.certificate_authorities: ["/home/g2/stack-elk/certs/http_ca.crt"]
  ssl.verification_mode: full
```

No usar `ssl.verification_mode: none`; el certificado CA del clúster es
`/home/g2/stack-elk/certs/http_ca.crt`.

## Instalación en cada máquina

Metricbeat va en **las cinco máquinas**: los tres nodos (192.168.136.232, .254, .247),
g2-logstash-kibana (192.168.136.213) y el servidor GPU (192.168.136.227). Cada una manda sus
propias métricas, con `host.name` distinto.

### Una sola vez, desde cualquier máquina

1. Crear la API key `metricbeat-g2` (Kibana → Dev Tools). Solo trabaja sobre `metricbeat-*`;
   necesita gestionar su plantilla y su ILM porque `metricbeat setup` los crea (permisos en
   [`../seguridad/api_keys_g2.json`](../seguridad/api_keys_g2.json)):

   ```json
   POST _security/api_key
   {
     "name": "metricbeat-g2",
     "role_descriptors": {
       "metricbeat_g2": {
         "cluster": ["monitor", "manage_index_templates", "manage_ilm"],
         "indices": [
           { "names": ["metricbeat-*"],
             "privileges": ["create_index", "write", "manage", "auto_configure"] }
         ]
       }
     }
   }
   ```

2. Instalar Metricbeat en la primera máquina (pasos de abajo) y cargar la plantilla, el data
   stream y la política de `metricbeat-*`:

   ```bash
   cd ~/metricbeat && ./metricbeat setup --index-management -e
   ```

### En cada máquina

```bash
# 1. Descargar y descomprimir (misma versión en todas)
cd ~
curl -O https://artifacts.elastic.co/downloads/beats/metricbeat/metricbeat-9.6.0-linux-x86_64.tar.gz
tar -xzf metricbeat-9.6.0-linux-x86_64.tar.gz && mv metricbeat-9.6.0-linux-x86_64 metricbeat

# 2. La CA del clúster, para comprobar el certificado de los nodos
mkdir -p ~/stack-elk/certs
scp g2@192.168.136.232:~/stack-elk/nodo1/config/certs/http_ca.crt ~/stack-elk/certs/http_ca.crt

# 3. Configuración del repositorio (copiar desde el clon del repo o con scp)
cp <repo>/elastic/metricbeat/metricbeat.yml.example ~/metricbeat/metricbeat.yml
cp <repo>/elastic/metricbeat/modules.d/system.yml   ~/metricbeat/modules.d/system.yml
nano ~/metricbeat/metricbeat.yml                    # poner la API key real (id:clave)

# 4. Metricbeat no arranca si su configuración la puede escribir otro usuario
chmod go-w ~/metricbeat/metricbeat.yml ~/metricbeat/modules.d/system.yml

# 5. Comprobar y arrancar
cd ~/metricbeat
./metricbeat test config          # "Config OK"
./metricbeat test output          # conecta con los 3 nodos y el certificado es válido
./metricbeat modules list         # "system" en Enabled
nohup ./metricbeat -e > metricbeat.log 2>&1 < /dev/null &
```

En la máquina GPU el repositorio está en `~/Grupo2-NEAE-NEE`; en las demás, copiar los dos
ficheros con `scp` desde ella.

### Comprobar que llegan datos de las cinco

En Kibana Dev Tools:

```json
GET metricbeat-*/_search
{
  "size": 0,
  "query": { "range": { "@timestamp": { "gte": "now-5m" } } },
  "aggs": {
    "maquinas": {
      "terms": { "field": "host.name", "size": 10 },
      "aggs": {
        "cpu":   { "avg": { "field": "system.cpu.total.norm.pct" } },
        "ram":   { "avg": { "field": "system.memory.actual.used.pct" } },
        "disco": { "max": { "field": "system.filesystem.used.pct" } }
      }
    }
  }
}
```

Tienen que salir las cinco máquinas, cada una con su CPU, memoria y disco.

## Notas

- Logstash y Metricbeat son procesos manuales en estas VMs; no hay unidad systemd. Si se
  reinicia la máquina hay que volver a lanzarlos.
- `Permission denied` en alguna métrica concreta de disco o proceso es un aviso no fatal:
  Metricbeat sigue enviando el resto de métricas.
- Las claves reales no se guardan en Git: solo se versiona `metricbeat.yml.example` y
  `metricbeat.yml` está en `.gitignore`.
- Metricbeat no debería ser más nuevo que Elasticsearch. El clúster es 9.5.7 y Metricbeat
  9.6.0: funciona, pero si da problemas al actualizar, usar Metricbeat 9.5.7.
