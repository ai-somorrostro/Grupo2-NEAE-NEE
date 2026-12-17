# Monitorización de la GPU con ELK

Cómo se vigila la **NVIDIA A800 40GB** del servidor `g2-gpu` (uso, VRAM, temperatura,
consumo, procesos y RAM del host) con el mismo stack ELK del resto del proyecto, y qué hay
que hacer en cada máquina para mantenerlo.

| Qué se vigila | De dónde sale | Campo en `metricbeat-*` |
| --- | --- | --- |
| Uso de GPU (%) | dcgm-exporter | `prometheus.metrics.DCGM_FI_DEV_GPU_UTIL` |
| VRAM usada / total (MiB) | dcgm-exporter | `prometheus.metrics.DCGM_FI_DEV_FB_USED` (total = 40960) · `..._FB_FREE` |
| Temperatura (°C) | dcgm-exporter | `prometheus.metrics.DCGM_FI_DEV_GPU_TEMP` |
| Consumo (W) | dcgm-exporter | `prometheus.metrics.DCGM_FI_DEV_POWER_USAGE` (cap 240 W) |
| Reloj SM / memoria (MHz) | dcgm-exporter | `prometheus.metrics.DCGM_FI_DEV_SM_CLOCK` · `..._MEM_CLOCK` |
| **Procesos** usando la GPU | `scripts/gpu_estado.py` | `http.gpu_estado.pid` · `.usuario` · `.proceso` · `.ruta` · `.memoria_mb` · `.tiempo_activo_s` |
| RAM y disco del servidor | Metricbeat `system` | `system.memory.*` · `system.filesystem.*` |

Dos alertas nuevas (además de las que ya había):

| Regla | Condición |
| --- | --- |
| `Alerta VRAM > 90%` | máximo de 5 min de `DCGM_FI_DEV_FB_USED` > **36864 MiB** |
| `Alerta GPU > 85°C` | máximo de 5 min de `DCGM_FI_DEV_GPU_TEMP` > **85** |

La alerta de RAM > 85 % que ya existía en Kibana agrupa por `host.name`, así que con el
módulo `system` nuevo pasa a cubrir también `g2-gpu` sin crear ninguna regla extra.

## Por qué la recogida va de la GPU hacia ELK

Lo primero que se comprobó fue si las VMs del clúster podían hacer scrape a la GPU, y no
pueden:

```bash
# desde g2-logstash-kibana (.213) y g2-es-node-1 (.232):
curl -i --connect-timeout 3 http://192.168.136.227:9400/metrics
curl: (28) Failed to connect ... Timeout was reached
```

Además, en `g2-gpu` la interfaz `eth0` es `10.104.96.2`: la IP `192.168.136.227` es un
reenvío del clúster hacia el puerto 2202 (SSH), no una ruta de red directa. En cambio, la
dirección **contraria sí funciona**: de `g2-gpu` ya salen datos hacia Logstash
(`:8080-8082`) y hacia Elasticsearch (`ES_URL` en el `.env`).

Por eso el diseño es:

```text
                        g2-gpu (192.168.136.227 / 10.104.96.2)
  ┌──────────────────────────────────────────────────────────────────┐
  │  dcgm-exporter (Docker, :9400)  ◄──┐   métricas de la A800      │
  │  gpu_estado.py  (systemd, :9401) ──┼──► Metricbeat (systemd)     │
  │  módulo system de Metricbeat ──────┘        │                    │
  └─────────────────────────────────────────────┼────────────────────┘
                                                │  solo SALIDA hacia ELK
                                                ▼
              ES nodes (.232/.254/.247) ◄── Kibana (.213) · dashboards y alertas
```

Todo lo que está en `g2-gpu` escucha solo en `127.0.0.1`; ninguna VM necesita abrir
puertos hacia la GPU.

## Componentes

### 1. `dcgm-exporter` (contenedor, `docker-compose.yml`)

Convierte las métricas de DCGM (el gestor de datoscenter de NVIDIA) al formato Prometheus
que Metricbeat sabe leer. Servicio `dcgm-exporter` del compose principal, con el mismo
acceso CDI que el servicio `api` (el servidor es LXC, no admite `--gpus` clásico) y
`SYS_ADMIN`, que DCGM necesita para hablar con el driver.

### 2. `scripts/gpu_estado.py` (systemd, unidad `scripts/gpu-estado.service`)

Pequeño servidor HTTP en `127.0.0.1:9401` que ejecuta `nvidia-smi` bajo demanda y
devuelve **un elemento por proceso** en un array JSON. Metricbeat lo recoge con el módulo
`http` y `json.is_array: true`, que crea **un documento por elemento**: así en Kibana se
puede hacer una tabla de procesos (PID, usuario, nombre, VRAM y tiempo activo).

Por cada proceso añade `usuario` (de `/proc/<pid>/status`) y `tiempo_activo_s` (uptime
menos el arranque del proceso). Si el proceso muere entre la llamada a `nvidia-smi` y la
lectura de `/proc`, `usuario` sale como `"?"` y `tiempo_activo_s` como **`null`**: null no
mapea, y así el campo no se convierte en `keyword` (si saliera `"?"`, el mapeo dinámico
rechazaría todos los números posteriores).

Prueba manual: `python3 scripts/gpu_estado.py --probar`.

### 3. Metricbeat en `g2-gpu` (systemd, unidad `elastic/metricbeat/metricbeat-gpu.service`)

Instancia **nueva** y aparte de la que ya corre en las VMs ELK. Configuración real
`metricbeat-gpu.yml` (no se sube a git, igual que `metricbeat.yml`); el molde está en
[`../elastic/metricbeat/metricbeat-gpu.yml.example`](../elastic/metricbeat/metricbeat-gpu.yml.example).
Tres módulos: `system`, `prometheus` (dcgm-exporter) y `http` (procesos), con salida al
clúster de 3 nodos.

### 4. Alertas (`elastic/kibana/crear_alertas.py`)

Dos reglas nuevas, con el mismo patrón que las demás (conectores **Index** → índice
`alertas-reto1` y **Server log**). Se crean/actualizan con:

```bash
python elastic/kibana/crear_alertas.py
```

### 5. Dashboard (`Dashboards_ELK/monitorizacion-gpu.ndjson`)

Exportación de Kibana con **4 objetos**: las data views `metricbeat-*` y
`neae-consultas-activo` (copias de las que ya existen), la data view nueva
`alertas-reto1` y el dashboard **«Monitorización GPU · g2-gpu (A800)»**, con 9 paneles:

| Panel | Qué muestra |
| --- | --- |
| Cabecera markdown | Título del dashboard con los umbrales (90 % VRAM, 85 °C) |
| **Alertas recientes** | Último aviso por regla: fecha, host/grupo y valor. Ordena por `fecha_alerta` (runtime field) |
| 5 tarjetas | Uso (%), VRAM (GB, fondo verde/amarillo/rojo a partir de 36 GB), temperatura (mismo semáforo desde 80 °C), consumo (W) y peticiones del chatbot |
| Uso y VRAM (%) | Serie de uso y de VRAM sobre el total (40960 MiB), con línea de umbral al 90 % |
| Procesos en la GPU | PID, usuario, proceso, VRAM y tiempo activo, ordenado por VRAM |

Detalles que conviene saber:

- **Actualización**: el dashboard abre con rango `now-30m` y *refresh* cada **10 s**.
- **La tabla de alertas no usa el selector de fechas**: la data view `alertas-reto1` no
  tiene *time field* (las alertas son discretas y las reglas antiguas no llevan fecha), así
  que siempre muestra el histórico completo, con lo más reciente arriba.
- `alertas-reto1` mezcla documentos antiguos (`rule`, `alert_id`, `message`, `value`, sin
  fecha) y nuevos (`regla`, `alerta`, `mensaje`, `valor`, `fecha`); la data view resuelve
  los dos idiomas con **runtime fields** (`regla_total`, `alerta_total`, `mensaje_total`,
  `valor_total`, `fecha_alerta`).

**Importarlo** (desde `g2-logstash-kibana` o cualquier máquina con acceso a Kibana):
Stack Management → Saved Objects → **Import** → elegir el NDJSON → si aparece el aviso de
conflictos con `metricbeat-*` / `neae-consultas-activo`, marcar **Overwrite** (son copias
idénticas; en `alertas-reto1` no hay conflicto porque es nueva) → abrir el dashboard.

## Instalación paso a paso (en `g2-gpu`)

```bash
# 0. Entrar en el servidor (desde cualquier máquina del clúster)
ssh -p 2202 g2@192.168.136.227

# 1. dcgm-exporter: solo levantar el servicio nuevo del compose
cd ~/Grupo2-NEAE-NEE && docker compose up -d dcgm-exporter
curl -s http://127.0.0.1:9400/metrics | grep DCGM_FI_DEV_GPU_TEMP   # debe dar la temperatura

# 2. Endpoint de procesos
sudo cp scripts/gpu-estado.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now gpu-estado
curl -s http://127.0.0.1:9401/                                       # lista de procesos JSON

# 3. Metricbeat
tar -xzf ~/Grupo2-NEAE-NEE/metricbeat-9.5.5-linux-x86_64.tar.gz -C ~/
cp elastic/metricbeat/metricbeat-gpu.yml.example ~/metricbeat-9.5.5-linux-x86_64/metricbeat.yml
#    ...y rellenar las API keys en ese metricbeat.yml (setup.kibana y output.elasticsearch)
~/metricbeat-9.5.5-linux-x86_64/metricbeat test config               # debe decir "Config OK"
sudo cp elastic/metricbeat/metricbeat-gpu.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now metricbeat-gpu
journalctl -u metricbeat-gpu -f                                       # sin errores de conexión

# 4. Alertas (desde una máquina con el repo y acceso a Kibana)
python elastic/kibana/crear_alertas.py
```

Comprobación final en Kibana → **Discover**, índice `metricbeat-*`, últimas 15 min: deben
aparecer documentos con `prometheus.metrics.DCGM_FI_*`, `http.gpu_estado.*` y
`system.memory.*` de `host.name: g2-gpu`.

## Troubleshooting

| Síntoma | Causa probable | Solución |
| --- | --- | --- |
| `docker compose logs dcgm-exporter` da error de inicialización | DCGM no arranca dentro del LXC | **Fallback**: ampliar `gpu_estado.py` para que exponga también uso/temp/consumo con `nvidia-smi --query-gpu=...` y apuntar el módulo `http` a esos campos en vez del `prometheus`. Mientras tanto, la GPU no se vigila. |
| `curl :9400` o `:9401` no contestan | Contenedor/servicio parado | `docker compose up -d dcgm-exporter` · `systemctl status gpu-estado` |
| No hay documentos nuevos en `metricbeat-*` | Metricbeat caído o API key mala | `systemctl status metricbeat-gpu` · `journalctl -u metricbeat-gpu -n 50` · `metricbeat test config` |
| Alerta `Metricbeat sin datos (5 min)` | Se cayó un beat (VM o GPU) | Identificar la máquina con `journalctl` y reiniciar el servicio correspondiente (ver runbook) |
| Alerta de VRAM/temp no dispara aunque la GPU está al límite | El campo no existe (beat recién montado) | Verificar en Discover que llegan los `prometheus.metrics.DCGM_FI_*`; refrescar el índice de campos si hace falta |
| Procesos no aparecen | `nvidia-smi` falla para el usuario `g2` | `python3 scripts/gpu_estado.py --probar` a mano y mirar el error |
| Dashboard de GPU en blanco o con paneles en error | No se importó el NDJSON, o sin Overwrite en las data views | Importar `Dashboards_ELK/monitorizacion-gpu.ndjson` con **Overwrite** (sección 5) |
| Un proceso de la GPU desaparece de la tabla y `tiempo_activo_s` da error de mapeo | Un índice `metricbeat-*` mapeó `"?"` como `keyword` antes del cambio a `null` | Los documentos nuevos ya no llevan `"?"`; en los índices nuevos (tras el rollover) el campo vuelve a ser numérico. Si urge, excluir el índice afectado |

## Qué hacer en cada máquina (runbook)

Resumen operativo de **todo** el stack de monitorización, máquina por máquina. El detalle
de por qué está montado así está en este documento y en
[`evidencias_stack-elk/evidencias.md`](evidencias_stack-elk/evidencias.md).

### `g2-es-node-1` · 192.168.136.232 (y `node-2` .254, `node-3` .247 — idéntico)

**Qué corre:** Elasticsearch 9.5.7 (rol master+data+ingest) y **Metricbeat** de las VMs
(config `~/metricbeat-*/metricbeat.yml`, módulos `system`).

| Acción | Comando |
| --- | --- |
| Ver el estado del nodo | `curl -s -u elastic:... https://localhost:9200/_cluster/health?pretty` (o desde Kibana Dev Tools) |
| Ver Metricbeat | `systemctl status metricbeat` · `journalctl -u metricbeat -f` |
| Reiniciar Metricbeat | `sudo systemctl restart metricbeat` |
| Reiniciar Elasticsearch | `sudo systemctl restart elasticsearch` (revisar antes `_cluster/health`: si quedan < 2 nodos, el clúster pasa a amarillo/rojo) |

- **No tocar nada de GPU aquí**: este beat solo manda métricas de su propia VM.
- Si se cae uno, el clúster sigue en verde con los otros dos (réplicas 1). La alerta
  `Metricbeat sin datos (5 min)` avisa si el beat de esta VM se para.

### `g2-logstash-kibana` · 192.168.136.213

**Qué corre:** Kibana (:5601), Logstash (3 pipelines: `casos_neae` :8080,
`consultas_chatbot` :8081, `scraping_logs` :8082).

| Acción | Comando |
| --- | --- |
| Estado de Kibana | `curl -s localhost:5601/api/status` |
| Estado de Logstash | `systemctl status logstash` (o el servicio/ proceso que lo lance en `~/stack-elk/`) |
| Reiniciar Logstash | `sudo systemctl restart logstash` — *revisar después que los 3 pipelines arrancan en el log* |
| Reglas de alerta | Stack Management → Rules, o `python elastic/kibana/crear_alertas.py` (desde una máquina con el repo) |
| Importar dashboards | Stack Management → Saved Objects → Import → `Dashboards_ELK/*.ndjson` (marcar **Overwrite**) |
| Ver alertas disparadas | Índice `alertas-reto1` en Discover, o el log de Kibana (`log-servidor-reto1`) |

- Las alertas de **VRAM y temperatura GPU** se disparan aquí aunque los datos salgan de
  `g2-gpu`: Kibana lee `metricbeat-*` del clúster.
- El dashboard **Monitorización GPU** se importa con
  `Dashboards_ELK/monitorizacion-gpu.ndjson` (sección 5); si `metricbeat-*` o
  `neae-consultas-activo` ya existen, marcar **Overwrite**.
- Si Kibana no responde 503 al crear reglas, el propio script reintenta; esperar y
  relanzar.

### `g2-gpu` · 192.168.136.227 (SSH `ssh -p 2202 g2@192.168.136.227`)

**Qué corre:** todo el proyecto Docker (Kafka, PostgreSQL, API, frontend, casos),
Ollama, Prefect, y **desde esta monitorización**: `dcgm-exporter`, `gpu-estado` y
`metricbeat-gpu`.

| Acción | Comando |
| --- | --- |
| Estado general | `docker compose ps` (en `~/Grupo2-NEAE-NEE`) |
| Métricas de GPU crudas | `curl -s http://127.0.0.1:9400/metrics \| grep DCGM_FI` |
| Procesos en la GPU | `curl -s http://127.0.0.1:9401/` · o `nvidia-smi` a mano |
| Reiniciar recolectores | `docker compose up -d dcgm-exporter` · `sudo systemctl restart gpu-estado metricbeat-gpu` |
| Ver que Metricbeat envía | `journalctl -u metricbeat-gpu -f` |
| Parar/levantar todo el proyecto | `docker compose down` / `docker compose up -d --build` (los recolectores usan `restart: unless-stopped` y las unidades systemd, así que sobreviven a `compose down` salvo que se paren a mano) |

- **Si se reinicia el servidor**, comprobar tras el arranque:
  `docker compose ps` (dcgm-exporter), `systemctl is-active gpu-estado metricbeat-gpu`.
- La RAM de este host alimenta la alerta `Alerta RAM > 85%` preexistente (ahora incluye
  `host.name: g2-gpu`).

### Orden recomendado si algo falla

1. ¿Llegan datos? → Discover en `metricbeat-*`, filtro `host.name: g2-gpu`.
2. Si no llegan: `journalctl -u metricbeat-gpu -n 50` en `g2-gpu`.
3. Si el beat está bien pero no hay métricas GPU: `curl :9400` y `curl :9401` → según
   cuál falle, `docker compose logs dcgm-exporter` o `systemctl status gpu-estado`.
4. Si el problema es de visualización/alertas: Kibana en `.213` → Rules y `alertas-reto1`.
