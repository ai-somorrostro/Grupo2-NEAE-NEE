# Ciclo de vida de índices (ILM)

Este directorio guarda la configuración real de las políticas ILM (cuánto tiempo se
guardan los datos y cómo pasan de una fase a otra) y de sus index templates, tal como
están en el clúster de Elasticsearch 9.5.7 del proyecto.

## Políticas

| Política | Índice o data stream | Template | Retención |
| --- | --- | --- | --- |
| `politica-scraping-neae-g2` | alias `scraping-neae` → `scraping-neae-2026.12.17-000001` | `plantilla-scraping-neae-g2` | 90 días |
| `politica-consultas-chatbot-g2` | data stream `neae-consultas-activo` → `.ds-neae-consultas-activo-2026.12.09-000001` | `plantilla-consultas-chatbot-g2` | 90 días |

Ambas políticas siguen el mismo ciclo:

- **Hot:** rollover al alcanzar 10 GB por shard o por tiempo: **cada día** en scraping
  (el reto pide un índice diario de logs de scraping) y cada 7 días en consultas.
- **Warm:** a los 7 días, force merge a 1 segmento, índice de solo lectura.
- **Cold:** a los 30 días, prioridad 0.
- **Delete:** a los 90 días, con borrado de searchable snapshot.

La política de consultas tiene `migrate.enabled: false` en las fases warm y cold: el
clúster no tiene nodos dedicados a cada fase, así que los datos no se mueven de nodo.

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
- `scraping-neae-2026.12.13` (0 documentos: se creó sin ingesta ese día)
- `scraping-neae-2026.12.15` (0 documentos: se creó sin ingesta ese día)
- `scraping-neae-2026.12.17` (histórico de la prueba anterior)

Estos índices se conservan como histórico y **no los gestiona
`politica-scraping-neae-g2`**. El data view `scraping-neae-*` los muestra junto con los
índices nuevos. Para que la política los gestionara habría que reindexarlos en el alias
y borrar después los diarios; se dejan como están para no tocar datos ya cargados.

Los logs nuevos se escriben en el alias `scraping-neae`. El índice de escritura actual es
`scraping-neae-2026.12.17-000001` (lleva la fecha en el nombre); los índices antiguos
`scraping-neae-000001`, `-000002` y `-000003` siguen en el alias como histórico de solo
lectura. Los rollover siguientes mantienen el patrón con fecha `YYYY.MM.DD-NNNNNN`.

### Un índice por día

Los logs del scraping van en un índice por día: la política `politica-scraping-neae-g2`
hace rollover con `max_age: 1d`. Para cambiar una política hace falta una clave con
permiso `manage_ilm`:

```json
PUT _ilm/policy/politica-scraping-neae-g2
{ ...contenido de politica-scraping-neae-g2.json... }
```

Para que el nombre del índice lleve la fecha (`scraping-neae-2026.12.17-000001`), se crea el
índice inicial con nombre de fecha y se le pasa el alias de escritura. Antes hay que quitar
`is_write_index` al índice de escritura anterior con `POST _aliases`:

```json
PUT scraping-neae-2026.12.17-000001
{
  "aliases": {
    "scraping-neae": { "is_write_index": false }
  }
}
```

```json
POST _aliases
{
  "actions": [
    { "add": { "index": "scraping-neae-000003", "alias": "scraping-neae", "is_write_index": false } },
    { "add": { "index": "scraping-neae-2026.12.17-000001", "alias": "scraping-neae", "is_write_index": true } }
  ]
}
```

El índice nuevo hereda de la plantilla `plantilla-scraping-neae-g2` la política ILM y el
alias de rollover. Los rollover siguientes mantienen la fecha del índice inicial en el
nombre y aumentan el contador (`-000002`, `-000003`...).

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

En `politica-scraping-neae-g2` el `max_age: "1d"` va en la fase **hot** (es lo que crea un
índice por día). El `7d` de la fase warm es otra cosa: cuándo pasa el índice a solo lectura.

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
PUT scraping-neae-2026.12.17-000001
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
GET scraping-neae-2026.12.17-000001/_ilm/explain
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
