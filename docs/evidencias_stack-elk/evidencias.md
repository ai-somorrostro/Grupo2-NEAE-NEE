# Evidencias stack-elk

Capturas de la prueba de redundancia del clúster `g2`. El nodo detenido en la prueba fue `node-2`; `node-1` se mantuvo como maestro.

| Criterio | Evidencia | Archivo |
|---|---|---|
| Clúster estable con 3 nodos | `_cluster/health` en verde y `_cat/nodes` con node-1, node-2 y node-3 | [01_cluster_verde_3_nodos.png](capturas/01_cluster_verde_3_nodos.png) |
| Caída de node-2 | `_cluster/health` en amarillo, node-2 ausente y réplicas sin asignar | [02_failover_node2_caido_replicas.png](capturas/02_failover_node2_caido_replicas.png) |
| Servicio disponible durante la caída | El chatbot responde con node-2 parado | [03_failover_chatbot_responde.png](capturas/03_failover_chatbot_responde.png) |
| Alta disponibilidad | Clúster en verde con solo node-1 y node-3 | [04_cluster_verde_sin_node2.png](capturas/04_cluster_verde_sin_node2.png) |
| Recuperación | node-2 vuelve y el clúster queda en verde con 3 nodos | [05_cluster_recuperado_3_nodos.png](capturas/05_cluster_recuperado_3_nodos.png) |
| Kibana con un nodo caído | Kibana apunta a los 3 nodos; con node-1 parado `/api/status` sigue en `available`, node-2 pasa a maestro y las alertas de Kibana siguen leyendo el clúster | [`kibana_nodo1_caido.txt`](consultas/kibana_nodo1_caido.txt) |

## Mejoras

| Criterio | Evidencia | Archivo |
|---|---|---|
| Logs de scraping por día | Discover `Logs Scraping`, 372 documentos del 1 al 18 de diciembre, con `@timestamp`, `nivel`, `url`, `seccion` y `resultado` | [mejoras_scraping_logs.png](capturas/mejoras_scraping_logs.png) |
| Dashboard de consultas | Vista `NEAE - Consultas` con consultas totales, tasa de abstención, tiempo medio, modelo y sesiones | [mejoras_dashboard_consultas.png](capturas/mejoras_dashboard_consultas.png) |
| Preguntas frecuentes | Panel `Preguntas más frecuentes` del dashboard de consultas, agrupado con `pregunta.keyword` | [mejoras_preguntas_frecuentes.png](capturas/mejoras_preguntas_frecuentes.png) |

## Alertas

| Criterio | Evidencia | Archivo |
|---|---|---|
| Alerta RAM activa | Regla `Alerta RAM > 85%` habilitada, ejecuciones y alertas activas | [06_alerta_ram_activa.png](capturas/06_alerta_ram_activa.png) |
| Alerta disparada | Vista de infraestructura con la alerta activa y la RAM por encima del umbral | [07_alerta_ram_disparada.png](capturas/07_alerta_ram_disparada.png) |
| Documentos de alerta | La acción `.index` escribe en `alertas-reto1` | [`alertas_reto1_search.json`](consultas/alertas_reto1_search.json) |
| Mapeo del índice de alertas | Sin campo `@timestamp`; por eso no se ordena por ese campo | [`alertas_reto1_mapping.json`](consultas/alertas_reto1_mapping.json) |
| Umbral final | Condición `IS ABOVE 85 %` sobre `system.memory.actual.used.pct` | [09_alerta_ram_umbral_85.png](capturas/09_alerta_ram_umbral_85.png) |
| Regla exportada | `Alerta RAM > 85%` con umbral `0.85` y conector `alertas-reto1` | [`alertas-stack-monitoring.ndjson`](../../elastic/kibana/saved_objects/alertas-stack-monitoring.ndjson) |

## Ciclo de vida de índices

| Criterio | Evidencia | Archivo |
|---|---|---|
| ILM de consultas | Política y explicación de la fase hot | [`ilm_consultas_policy.json`](consultas/ilm_consultas_policy.json) · [`ilm_consultas_explain.json`](consultas/ilm_consultas_explain.json) |
| Alias de escritura de scraping | `scraping-neae-000002` es el write index | [`ilm_scraping_alias.json`](consultas/ilm_scraping_alias.json) |
| Índices de scraping | Índices históricos e índices gestionados | [`ilm_scraping_indices.txt`](consultas/ilm_scraping_indices.txt) |
| Política ILM de scraping | Fase hot con `max_age: 1d` y rollover manual aplicado | [`ilm_scraping_policy.json`](consultas/ilm_scraping_policy.json) · [08_ilm_scraping.png](capturas/08_ilm_scraping.png) |
| Explicación ILM de scraping | `scraping-neae-000002` en fase hot, esperando rollover | [`ilm_scraping_explain.json`](consultas/ilm_scraping_explain.json) |

> Nota de estado: los JSON y capturas de ILM anteriores documentan la prueba inicial. Ahora
> el índice de escritura se crea con date math (`<scraping-neae-{now/d}-000001>`) para que cada
> rollover lleve la fecha del día; la verificación vigente es
> `GET scraping-neae-*/_ilm/explain?only_managed=true` (pasos en `elastic/ilm/README.md`).

## API keys

Inventario de claves del proyecto, sin secretos:

[`elastic/seguridad/api_keys_g2.json`](../../elastic/seguridad/api_keys_g2.json)

## Notas

- La captura `02` muestra el estado transitorio con réplicas `UNASSIGNED`; es el comportamiento esperado mientras Elasticsearch recoloca shards.
- La captura `04` demuestra que el clúster sigue en verde con un nodo menos una vez recolocadas las réplicas.
- La captura `05` demuestra la reincorporación de node-2.
- La regla exportada muestra `"enabled": false` porque Kibana deshabilita las reglas al exportarlas por diseño; al importarlas se reactivan. El umbral configurado es `0.85`, equivalente a 85 %.
- Las capturas `06` y `07` documentan la regla habilitada y su disparo durante la prueba; la captura `09` deja constancia del umbral final corregido a `85 %`.
