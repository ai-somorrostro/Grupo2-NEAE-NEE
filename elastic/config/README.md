# Configuración del clúster ELK

Copias de la configuración real del clúster, sacadas de las máquinas. Sirven para documentar
el despliegue y para volver a montarlo igual. Los secretos no están aquí.

| Archivo | Máquina | Ruta en la máquina |
|---|---|---|
| `elasticsearch-nodo1.yml` | g2-es-node-1 · 192.168.136.232 | `~/stack-elk/nodo1/config/elasticsearch.yml` |
| `elasticsearch-nodo2.yml` | g2-es-node-2 · 192.168.136.254 | `~/stack-elk/nodo2/config/elasticsearch.yml` |
| `elasticsearch-nodo3.yml` | g2-es-node-3 · 192.168.136.247 | `~/stack-elk/nodo3/config/elasticsearch.yml` |
| `kibana.yml.example` | g2-logstash-kibana · 192.168.136.213 | `~/stack-elk/kibana-9.5.7/config/kibana.yml` |
| `../logstash/pipelines.yml` | g2-logstash-kibana | `~/stack-elk/logstash-9.5.7/config/pipelines.yml` |
| `../metricbeat/metricbeat.yml.example` | Las 5 máquinas (3 nodos, logstash-kibana y GPU) | `~/metricbeat/metricbeat.yml` |
| `../metricbeat/modules.d/system.yml` | Las 5 máquinas | `~/metricbeat/modules.d/system.yml` |

`logstash.yml` no está porque se usa el de fábrica (sin ningún cambio).

## Cómo está montado

- **Elasticsearch 9.5.7**, clúster `g2` de **3 nodos**. Los tres tienen los roles `master`,
  `data` e `ingest`: hay 3 nodos que pueden ser maestro, así que el clúster sigue funcionando
  si cae uno (quedan 2 de 3 para elegir maestro).
- Seguridad activada: TLS en HTTP (`certs/http.p12`) y entre nodos (`certs/transport.p12`).
- `path.repo: /home/g2/snapshots` en cada nodo, para las copias de seguridad (snapshots).
- **Kibana** y **Logstash 9.5.7** en la misma máquina (192.168.136.213). Kibana se conecta
  a los tres nodos (`elasticsearch.hosts` incluye `.232`, `.254` y `.247`) con un token de
  servicio; si cae el nodo 1, sigue disponible contra los otros dos. Logstash tiene tres
  pipelines: `casos_neae` (:8080), `consultas_chatbot` (:8081) y `scraping_logs` (:8082).
  Su salida va a los tres nodos con CA `~/stack-elk/certs/http_ca.crt` y verificación TLS
  `full`.
- **Metricbeat 9.6.0** recoge métricas del sistema (`cpu`, `memory`, `diskio`,
  `filesystem`) y las envía a `metricbeat-*` por HTTPS con la CA del clúster y una API key
  restringida. Ver [`../metricbeat/README.md`](../metricbeat/README.md).
- Réplicas: los índices del proyecto tienen 1 réplica, así que cada dato está en 2 nodos.

## Cómo volver a montarlo

Los pasos completos (instalar Elasticsearch, unir los nodos con el token de unión e instalar
Kibana, Logstash y Metricbeat) están en [`INSTALACION.md`](INSTALACION.md).

## Descubrimiento de nodos

Los tres nodos tienen la misma lista de nodos a los que llamar al arrancar:

```yaml
discovery.seed_hosts: ["192.168.136.232:9300", "192.168.136.254:9300", "192.168.136.247:9300"]
```

Así cualquier nodo que se reinicie encuentra a los otros dos y vuelve a unirse al clúster,
aunque uno de ellos esté caído.

El nodo 1 conserva además `cluster.initial_master_nodes: ["node-1"]`, que solo se usa la
primera vez, para crear el clúster. Una vez creado se ignora, y Elasticsearch avisa en el log
de que conviene quitarlo. Se quita borrando esa línea del `elasticsearch.yml` del nodo 1 y
reiniciando solo ese nodo; antes y después, `GET _cluster/health` debe estar en verde.

## Prueba de caída de un nodo

Para comprobar que el clúster aguanta la caída de un nodo, se paró `node-2` con el clúster
en verde: pasó a amarillo, el chatbot siguió respondiendo, volvió a verde con 2 nodos al recolocar las réplicas y, al arrancar `node-2` otra vez, quedó
en verde con 3 nodos. Las capturas están en
[`docs/evidencias_stack-elk/evidencias.md`](../../docs/evidencias_stack-elk/evidencias.md).
