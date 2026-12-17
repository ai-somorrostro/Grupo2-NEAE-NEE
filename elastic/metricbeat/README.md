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
- `load` y `fsstat`: carga media y estadísticas de sistemas de ficheros.

## Configuración

El ejemplo versionado está en `metricbeat.yml.example` (sin secretos). La configuración real
de cada máquina se crea copiándolo y poniendo la API key restringida `metricbeat-g2` y la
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

## Instalación en una máquina del stack

1. Copiar `metricbeat.yml.example` a `metricbeat.yml` en el directorio donde esté instalado
   Metricbeat en la máquina y rellenar la API key real.
2. Copiar `modules.d/system.yml` a `modules.d/system.yml`.
3. Validar la configuración y arrancar Metricbeat:

```bash
cd ~/metricbeat   # o el directorio donde esté instalado Metricbeat
./metricbeat test config
./metricbeat -e -c metricbeat.yml
```

4. En Kibana Dev Tools, comprobar que llegan documentos recientes:

```json
GET metricbeat-*/_search
{
  "size": 1,
  "sort": [{"@timestamp": "desc"}],
  "_source": ["@timestamp", "host.name", "system.cpu.total.pct", "system.memory.actual.used.pct"]
}
```

5. Comprobar en `GET metricbeat-*/_search` que aparecen los campos
   `system.cpu.total.pct`, `system.memory.actual.used.pct`,
   `system.diskio.*` y `system.filesystem.used.pct`.

## Notas

- Logstash y Metricbeat son procesos manuales en estas VMs; no hay unidad systemd. Si se
  reinicia la máquina hay que volver a lanzarlos.
- `Permission denied` en alguna métrica concreta de disco o proceso es un aviso no fatal:
  Metricbeat sigue enviando el resto de métricas.
- Las claves reales no se guardan en Git; `metricbeat.yml` está en `.gitignore`.
