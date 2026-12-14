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

`logstash.yml` no está porque se usa el de fábrica (sin ningún cambio).

## Cómo está montado

- **Elasticsearch 9.5.7**, clúster `g2` de **3 nodos**. Los tres tienen los roles `master`,
  `data` e `ingest`: hay 3 nodos que pueden ser maestro, así que el clúster sigue funcionando
  si cae uno (quedan 2 de 3 para elegir maestro).
- Seguridad activada: TLS en HTTP (`certs/http.p12`) y entre nodos (`certs/transport.p12`).
- `path.repo: /home/g2/snapshots` en cada nodo, para las copias de seguridad (snapshots).
- **Kibana** y **Logstash 9.5.7** en la misma máquina (192.168.136.213). Kibana se conecta
  al nodo 1 con un token de servicio. Logstash tiene tres pipelines: `casos_neae` (:8080),
  `consultas_chatbot` (:8081) y `scraping_logs` (:8082). Su salida va a los tres nodos.
- Réplicas: los índices del proyecto tienen 1 réplica, así que cada dato está en 2 nodos.

## Descubrimiento de nodos

Cada nodo encuentra al resto así:

| Nodo | Cómo encuentra al resto |
|---|---|
| nodo 1 | `cluster.initial_master_nodes: ["node-1"]` (solo se usa en el primer arranque) |
| nodo 2 | `discovery.seed_hosts: ["192.168.136.232:9300"]` (solo el nodo 1) |
| nodo 3 | `discovery.seed_hosts` con los nodos 1 y 2 |

Con los tres encendidos el clúster funciona igual. La configuración más robusta es poner en
los **tres** nodos la misma lista, para que cualquiera pueda volver a unirse aunque el nodo 1
esté caído, y quitar `cluster.initial_master_nodes`, que solo se usa al crear el clúster:

```yaml
discovery.seed_hosts: ["192.168.136.232:9300", "192.168.136.254:9300", "192.168.136.247:9300"]
```

Se aplica reiniciando los nodos **de uno en uno** (esperando a que el clúster vuelva a verde
antes de pasar al siguiente).

## Prueba de caída de un nodo

Para comprobar que el clúster aguanta la caída de un nodo, se paró `node-2` con el clúster en verde: pasó a amarillo, el chatbot siguió respondiendo,
volvió a verde con 2 nodos al recolocar las réplicas y, al arrancar `node-2` otra vez, quedó
en verde con 3 nodos. Las capturas están en
[`docs/evidencias_stack-elk/evidencias.md`](../../docs/evidencias_stack-elk/evidencias.md).
