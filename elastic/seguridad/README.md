# API keys del proyecto

El inventario (sin secretos) está en [`api_keys_g2.json`](api_keys_g2.json). Aquí están los
pasos para dejar la clave de **Logstash** con los permisos mínimos y retirar las antiguas.

## Por qué hay que cambiar la clave de Logstash

| Clave | Problema |
|---|---|
| `APIKEY para los indices neae y scraping` (`9xenQKIBhaqLo_fqs82V`) | Se creó sin `role_descriptors`, así que hereda **todos** los permisos del usuario `elastic` (superusuario): podía borrar cualquier índice o cambiar la seguridad del clúster. |
| `logstash-ingesta-g2-2` (`rEshhKIBu4OLaRVbDNHQ`) | Ya se limita a los índices del proyecto, pero tiene `manage` sobre ellos (puede borrarlos, cerrarlos o cambiar sus settings) y `manage_ilm` y `manage_index_templates` sobre **todo** el clúster (puede cambiar cualquier política o plantilla, también las de otros grupos). |

Logstash solo necesita **añadir documentos**. El alias de scraping, el data stream de
consultas, las plantillas y las políticas ILM ya existen y los gestiona Elasticsearch, así que
las salidas llevan `manage_template => false` e `ilm_enabled => false` y no necesitan nada más.

| Índice | Acción de Logstash | Privilegio necesario |
|---|---|---|
| `neae-casos-g2` | `index` con `document_id` (si el caso se reenvía, se sobrescribe) | `index` (+ `create_index` por si el índice se vuelve a crear) |
| `neae-consultas-activo` (data stream) | `create` | `create_doc` |
| `scraping-neae` (alias) y `scraping-neae-*` | `create` | `create_doc` |
| Clúster | Comprobar la versión y el estado al arrancar | `monitor` (solo lectura) |

## Pasos (Kibana → Dev Tools, con el usuario `elastic`)

### 1. Crear la clave nueva

```json
POST _security/api_key
{
  "name": "logstash-ingesta-g2-3",
  "role_descriptors": {
    "logstash_ingesta_g2": {
      "cluster": ["monitor"],
      "indices": [
        { "names": ["neae-casos-g2"], "privileges": ["create_index", "index"] },
        { "names": ["neae-consultas-activo"], "privileges": ["create_doc"] },
        { "names": ["scraping-neae", "scraping-neae-*"], "privileges": ["create_doc"] }
      ]
    }
  },
  "metadata": { "proyecto": "neae-g2", "uso": "salida de Logstash" }
}
```

La respuesta trae `id` y `api_key`. En Logstash se escribe `api_key => "<id>:<api_key>"`.
Apuntar el `id` en [`api_keys_g2.json`](api_keys_g2.json) (cambiar `PENDIENTE_ID`). El
secreto no se guarda en Git.

### 2. Poner el certificado de la CA en la máquina de Logstash

Logstash ahora comprueba el certificado del clúster (`ssl_verification_mode => "full"`), así
que necesita la CA. Copiarla desde el nodo 1 a la máquina de Logstash y Kibana (192.168.136.213):

```bash
# En g2-logstash-kibana
mkdir -p ~/stack-elk/certs
scp g2@192.168.136.232:~/stack-elk/nodo1/config/certs/http_ca.crt ~/stack-elk/certs/http_ca.crt

# Comprobar que la CA vale para los tres nodos (debe responder 401 y no un error de certificado)
for ip in 232 254 247; do
  curl -s -o /dev/null -w "192.168.136.$ip -> %{http_code}\n" \
       --cacert ~/stack-elk/certs/http_ca.crt https://192.168.136.$ip:9200
done
```

`full` también comprueba que la IP a la que se conecta está en el certificado. Si `curl` da
`certificate verify failed` / `no alternative certificate subject name matches`, mirar qué
nombres tiene el certificado de cada nodo:

```bash
openssl s_client -connect 192.168.136.254:9200 </dev/null 2>/dev/null \
  | openssl x509 -noout -ext subjectAltName
```

Los certificados que genera Elasticsearch al instalarse incluyen la IP de cada nodo, así que lo
normal es que funcione. Si no la tuviera, se puede poner `ssl_verification_mode => "certificate"`
(comprueba la CA pero no el nombre), que sigue siendo mucho mejor que `none`.

### 3. Cambiar las salidas de Logstash

En `~/stack-elk/logstash-9.5.7/config/<pipeline>/20-output_*.conf` copiar los
`20-output_*.conf.example` de este repositorio y poner la clave nueva. Comprobar y reiniciar:

```bash
cd ~/stack-elk/logstash-9.5.7
bin/logstash --path.settings config -t        # "Configuration OK"
# parar el Logstash que está corriendo y arrancarlo otra vez
```

### 4. Comprobar que la clave nueva escribe y no puede hacer nada más

```bash
CLAVE=$(echo -n "<id>:<api_key>" | base64 -w0)
CA=~/stack-elk/certs/http_ca.crt
ES=https://192.168.136.232:9200

# Escribir en el alias de scraping: SÍ (201)
curl -s --cacert $CA -H "Authorization: ApiKey $CLAVE" -H 'Content-Type: application/json' \
  -XPOST "$ES/scraping-neae/_doc" -d '{"@timestamp":"2026-12-18T00:00:00Z","message":"prueba de permisos","tags":["prueba_api_key"]}'

# Leer: NO (403)
curl -s --cacert $CA -H "Authorization: ApiKey $CLAVE" "$ES/scraping-neae/_search?size=1"
# Borrar un índice: NO (403)
curl -s --cacert $CA -H "Authorization: ApiKey $CLAVE" -XDELETE "$ES/scraping-neae-2026.12.13"
# Cambiar una plantilla: NO (403)
curl -s --cacert $CA -H "Authorization: ApiKey $CLAVE" -H 'Content-Type: application/json' \
  -XPUT "$ES/_index_template/prueba-permisos" -d '{"index_patterns":["prueba-permisos-*"]}'
# Escribir en otro índice: NO (403)
curl -s --cacert $CA -H "Authorization: ApiKey $CLAVE" -H 'Content-Type: application/json' \
  -XPOST "$ES/neae-chunks/_doc" -d '{"texto":"no"}'
```

Después, con el usuario `elastic`, borrar el documento de prueba:

```json
POST scraping-neae/_delete_by_query
{ "query": { "term": { "tags": "prueba_api_key" } } }
```

Y comprobar que siguen entrando datos (una pregunta al chatbot y un caso):

```json
GET neae-consultas-activo/_search
{ "size": 1, "sort": [{ "@timestamp": "desc" }], "_source": ["@timestamp", "pregunta"] }
```

### 5. Invalidar las claves antiguas

Solo cuando el paso 4 funciona:

```json
DELETE _security/api_key
{ "ids": ["9xenQKIBhaqLo_fqs82V", "rEshhKIBu4OLaRVbDNHQ"] }

// Comprobar: las dos con "invalidated": true
GET _security/api_key?id=9xenQKIBhaqLo_fqs82V
GET _security/api_key?id=rEshhKIBu4OLaRVbDNHQ

// Ver todas las claves activas que quedan
GET _security/api_key?active_only=true
```

Poner la fecha en `fecha_invalidacion` de las dos claves en
[`api_keys_g2.json`](api_keys_g2.json) y el `id` real de `logstash-ingesta-g2-3`.

### 6. Captura para las evidencias

`Stack Management → API keys`, con `logstash-ingesta-g2-3` activa y sus permisos abiertos, y
las dos antiguas como invalidadas (activar "Show invalidated"). Guardarla en
`docs/evidencias_stack-elk/capturas/10_api_key_logstash.png`.
