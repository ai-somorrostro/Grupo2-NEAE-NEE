# Ciclo de vida de índices (ILM)

Este directorio guarda la configuración real de las políticas ILM y de sus
index templates. La configuración se creó y verificó en el clúster de Elasticsearch
9.x del proyecto.

## Políticas

| Política | Índice o data stream | Template | Retención |
| --- | --- | --- | --- |
| `politica-scraping-neae-g2` | alias `scraping-neae` → `scraping-neae-000001` | `plantilla-scraping-neae-g2` | 90 días |
| `politica-consultas-chatbot-g2` | data stream `neae-consultas-activo` → `.ds-neae-consultas-activo-2026.12.09-000001` | `plantilla-consultas-chatbot-g2` | 90 días |

Ambas políticas siguen el mismo ciclo:

- **Hot:** rollover al alcanzar 10 GB por shard o por tiempo: **cada día** en scraping
  (el reto pide un índice diario de logs de scraping) y cada 7 días en consultas.
- **Warm:** a los 7 días, force merge a 1 segmento, índice de solo lectura.
- **Cold:** a los 30 días, prioridad 0.
- **Delete:** a los 90 días, con borrado de searchable snapshot.

La política de consultas mantiene `migrate.enabled: false` en las fases warm y
cold, tal como estaba configurada originalmente.

## Ficheros

- `politica-scraping-neae-g2.json`: cuerpo listo para `PUT _ilm/policy/...`.
- `politica-consultas-chatbot-g2.json`: cuerpo listo para `PUT _ilm/policy/...`.
- `../index_templates/plantilla-scraping-neae-g2.json`: template de `scraping-neae-*`.
- `../index_templates/plantilla-consultas-chatbot-g2.json`: template del data stream
  `neae-consultas-activo`.

## Índices históricos de scraping

Antes de crear la política, Logstash escribía índices diarios sin ILM ni alias:

- `scraping-neae-2026.12.04`
- `scraping-neae-2026.12.07`
- `scraping-neae-2026.12.08`
- `scraping-neae-2026.12.09`
- `scraping-neae-2026.12.10`
- `scraping-neae-2026.12.11`

Estos índices se conservan como histórico y **no están gestionados por
`politica-scraping-neae-g2`**. No se borraron ni se modificaron. El data view
`scraping-neae-*` sigue mostrándolos junto con los índices nuevos.

A partir del cambio de Logstash, los logs nuevos se escriben en el alias
`scraping-neae`, cuyo índice de escritura es `scraping-neae-000001`. El primer
rollover creará `scraping-neae-000002`.

### Un índice por día (13/12/2026)

El reto pide un índice diario para los logs del scraping. En el repositorio la política
`politica-scraping-neae-g2` ya rota con `max_age: 1d`, así que hay un índice nuevo cada día
(`scraping-neae-000002`, `-000003`...). Para aplicarlo en el clúster hace falta una clave
con permiso `manage_ilm`:

```json
PUT _ilm/policy/politica-scraping-neae-g2
{ ...contenido de politica-scraping-neae-g2.json... }
```

Si además se quiere la fecha en el nombre (`scraping-neae-2026.12.14-000001`), hay que crear
un índice inicial con nombre de fecha y pasarle el alias de escritura:

```json
PUT %3Cscraping-neae-%7Bnow%2Fd%7D-000001%3E
{ "aliases": { "scraping-neae": { "is_write_index": true } } }
```

(antes, quitar `is_write_index` a `scraping-neae-000001` con `POST _aliases`). Los
rollover siguientes mantienen la fecha del día en el nombre.

Si se quisiera incorporar el histórico a la política, habría que reindexarlo en
`scraping-neae-000001` y eliminar después los índices diarios. No es necesario para
el funcionamiento actual y no se hizo para no alterar datos ya cargados.

## Crear la configuración desde cero

### 1. Crear las políticas

```json
PUT _ilm/policy/politica-scraping-neae-g2
{
  "policy": {
    "phases": {
      "hot": {
        "min_age": "0ms",
        "actions": {
          "set_priority": { "priority": 100 },
          "rollover": {
            "max_age": "1d",
            "max_primary_shard_size": "10gb"
          }
        }
      },
      "warm": {
        "min_age": "7d",
        "actions": {
          "set_priority": { "priority": 50 },
          "forcemerge": { "max_num_segments": 1 },
          "readonly": {}
        }
      },
      "cold": {
        "min_age": "30d",
        "actions": { "set_priority": { "priority": 0 } }
      },
      "delete": {
        "min_age": "90d",
        "actions": {
          "delete": { "delete_searchable_snapshot": true }
        }
      }
    }
  }
}
```

El hot de `politica-scraping-neae-g2` debe tener `max_age: "1d"`. Si en el clúster
aparece `7d`, la política no se ha aplicado correctamente: hay que actualizar la
fase hot, no la fase warm.

```json
PUT _ilm/policy/politica-consultas-chatbot-g2
{
  "policy": {
    "phases": {
      "hot": {
        "min_age": "0ms",
        "actions": {
          "set_priority": { "priority": 100 },
          "rollover": {
            "max_age": "7d",
            "max_primary_shard_size": "10gb"
          }
        }
      },
      "warm": {
        "min_age": "7d",
        "actions": {
          "set_priority": { "priority": 50 },
          "forcemerge": { "max_num_segments": 1 },
          "migrate": { "enabled": false },
          "readonly": {}
        }
      },
      "cold": {
        "min_age": "30d",
        "actions": {
          "set_priority": { "priority": 0 },
          "migrate": { "enabled": false }
        }
      },
      "delete": {
        "min_age": "90d",
        "actions": {
          "delete": { "delete_searchable_snapshot": true }
        }
      }
    }
  }
}
```

### 2. Crear los index templates

Los cuerpos completos están en:

- `elastic/index_templates/plantilla-scraping-neae-g2.json`
- `elastic/index_templates/plantilla-consultas-chatbot-g2.json`

Se aplican con:

```json
PUT _index_template/plantilla-scraping-neae-g2
{ ... }
```

```json
PUT _index_template/plantilla-consultas-chatbot-g2
{ ... }
```

### 3. Crear el alias de escritura de scraping

```json
PUT scraping-neae-000001
{
  "aliases": {
    "scraping-neae": {
      "is_write_index": true
    }
  }
}
```

### 4. Configurar Logstash

El ejemplo de salida de scraping escribe en el alias, no en un índice diario:

```ruby
index => "scraping-neae"
ilm_enabled => true
ilm_rollover_alias => "scraping-neae"
ilm_pattern => "{now/d}-000001"
ilm_policy => "politica-scraping-neae-g2"
```

El fichero real `20-output_scraping.conf` no se versiona porque contiene la API key.

## Verificación

```json
GET _ilm/policy/politica-scraping-neae-g2
GET _index_template/plantilla-scraping-neae-g2
GET _alias/scraping-neae
GET scraping-neae-000001/_ilm/explain
```

Resultado esperado:

- `managed: true`
- `policy: politica-scraping-neae-g2`
- alias `scraping-neae` con `is_write_index: true`
- fase `hot`, acción `rollover`

Para consultas:

```json
GET _ilm/policy/politica-consultas-chatbot-g2
GET _data_stream/neae-consultas-activo
GET neae-consultas-activo/_ilm/explain
```

El data stream debe mostrar `ilm_policy: politica-consultas-chatbot-g2` y el
índice `.ds-neae-consultas-activo-2026.12.09-000001` como gestionado por ILM.

## Exportar la configuración desde el clúster

```json
GET _ilm/policy/politica-consultas-chatbot-g2
GET _index_template/plantilla-consultas-chatbot-g2
GET _data_stream/neae-consultas-activo
GET neae-consultas-activo/_ilm/explain
```

Los JSON de este directorio son la versión lista para `PUT`; las respuestas de
`GET` contienen además metadatos de estado (`in_use_by`, fechas, versión) que no
se incluyen en el cuerpo de creación.
