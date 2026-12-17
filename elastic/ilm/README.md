# Ciclo de vida de índices (ILM)

Este directorio guarda la configuración real de las políticas ILM (cuánto tiempo se
guardan los datos y cómo pasan de una fase a otra) y de sus index templates, tal como
están en el clúster de Elasticsearch 9.5.7 del proyecto.

## Políticas

| Política | Índice o data stream | Template | Retención |
| --- | --- | --- | --- |
| `politica-scraping-neae-g2` | alias `scraping-neae` → `scraping-neae-<fecha>-NNNNNN` | `plantilla-scraping-neae-g2` | 90 días |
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

Antes de crear la política, Logstash escribía un índice por día sin ILM ni alias
(`index => "scraping-neae-%{+YYYY.MM.dd}"`):

- `scraping-neae-2026.12.04`, `.07`, `.08`, `.09`, `.10`, `.11`: con datos.
- `scraping-neae-2026.12.13` y `scraping-neae-2026.12.15`: **0 documentos** (ver abajo).
- `scraping-neae-2026.12.17`: prueba del día 17, todavía con la salida antigua.

Se conservan como histórico y **no los gestiona `politica-scraping-neae-g2`**. El data view
`scraping-neae-*` los muestra junto con los índices nuevos.

### Por qué los índices del 13 y del 15 tienen 0 documentos

Un índice con 0 documentos quiere decir que Logstash **sí intentó escribir** (el índice se
crea automáticamente con la primera petición), pero Elasticsearch **rechazó todos los
documentos**. Eso pasó porque en la máquina de Logstash seguían el filtro y la salida antiguos
mientras que en el clúster ya estaba la plantilla nueva (`plantilla-scraping-neae-g2`, creada
el 13 de diciembre para `scraping-neae-*`):

1. **`fecha`**: el filtro antiguo dejaba la fecha tal cual sale del log
   (`2026-12-13 03:00:12,345`). La plantilla la define como `date` con formato
   `strict_date_optional_time`, que no admite el espacio ni la coma → `mapper_parsing_exception`.
2. **`url`**: el input `http` añade un objeto `url` (`url.domain`, `url.path`...) y la plantilla
   espera `url` como `keyword` → `document_parsing_exception`.

El filtro corregido (en el repositorio desde el 14 de diciembre) quita los campos del input
antes del grok y pasa `fecha` a ISO8601, pero hay que copiarlo a la máquina y reiniciar
Logstash (no tiene recarga automática). Además, el scraper del repositorio no escribía ningún
log: solo `print()` por pantalla, así que al fichero `/home/g2/datos/scraping.log` no llegaba
nada.

Cómo comprobarlo en la máquina de Logstash:

```bash
grep -E "Could not index event|mapper_parsing_exception|document_parsing_exception" \
  ~/stack-elk/logstash-9.5.7/logs/logstash-plain.log | grep scraping | tail -5
```

```json
GET _cat/indices/scraping-neae-*?v&s=index&h=index,docs.count,creation.date.string
```

Qué se ha cambiado para que no vuelva a pasar:

- `scripts/00_scraping_inklusiogunea.py` escribe ahora un log por página
  (`data/logs/scraping.log`) y manda cada línea al pipeline `scraping_logs` por HTTP
  (`LOGSTASH_SCRAPING_URL`, puerto 8082). El HTTP hace falta porque el scraping corre en el
  servidor GPU y Logstash en otra máquina: el input `file` solo ve ficheros de su máquina.
- La salida de Logstash escribe en el alias `scraping-neae` (no en un nombre diario), así que
  el índice lo crea y lo rota ILM con la plantilla buena.
- Los índices vacíos se pueden borrar (no tienen nada): `DELETE scraping-neae-2026.12.13,scraping-neae-2026.12.15`.

## Un índice por día, con la fecha en el nombre

La política `politica-scraping-neae-g2` hace rollover con `max_age: 1d`. Para que **cada**
índice lleve su fecha, el índice inicial tiene que crearse con un nombre con **date math**
(`<scraping-neae-{now/d}-000001>`). Elasticsearch guarda ese patrón y, en cada rollover, vuelve
a calcular la fecha: `scraping-neae-2026.12.18-000002`, `scraping-neae-2026.12.19-000003`...

Si el índice inicial se crea con la fecha escrita a mano (`PUT scraping-neae-2026.12.17-000001`),
**todos** los siguientes salen con esa misma fecha (`scraping-neae-2026.12.17-000002`,
`-000003`...), que es lo que pasaba con el índice de escritura actual.

Desde ILM 8.4 un índice vacío no rota (`min_docs: 1` por defecto): los días sin scraping no se
crea un índice nuevo vacío, el siguiente se crea el primer día en que vuelve a haber logs.

### Pasar del índice actual a uno con date math (Kibana → Dev Tools)

Antes, guardar la plantilla nueva (`PUT _index_template/plantilla-scraping-neae-g2`, ver
[`../index_templates/README.md`](../index_templates/README.md)) para que el índice nuevo la use.

```json
// 1. Índice inicial con date math (en la URL va codificado: <scraping-neae-{now/d}-000001>)
PUT %3Cscraping-neae-%7Bnow%2Fd%7D-000001%3E
{ "aliases": { "scraping-neae": { "is_write_index": false } } }

// 2. Mirar el nombre que ha salido (p. ej. scraping-neae-2026.12.18-000001)
GET _cat/indices/scraping-neae-*?v&s=index

// 3. Pasarle la escritura del alias
POST _aliases
{
  "actions": [
    { "add": { "index": "scraping-neae-2026.12.17-000001", "alias": "scraping-neae", "is_write_index": false } },
    { "add": { "index": "scraping-neae-2026.12.18-000001", "alias": "scraping-neae", "is_write_index": true } }
  ]
}

// 4. Avisar a ILM de que los antiguos ya no reciben datos (si no, su paso de rollover da error
//    porque ya no son el índice de escritura)
PUT scraping-neae-2026.12.17-000001,scraping-neae-000003/_settings
{ "index.lifecycle.indexing_complete": true }

// 5. Comprobar
GET _alias/scraping-neae
GET scraping-neae-*/_ilm/explain?only_errors=true
GET scraping-neae-2026.12.18-000001/_settings?filter_path=**.provided_name
```

El último comando debe devolver `"provided_name": "<scraping-neae-{now/d}-000001>"`: es lo que
hace que el siguiente rollover calcule otra vez la fecha.

### Captura con datos de varios días

En Discover, data view `scraping-neae-*`, rango **Last 30 days**, con las columnas `nivel`,
`url`, `seccion` y `resultado`, y el histograma por día visible. La captura actual
([`mejoras_scraping_logs.png`](../../docs/evidencias_stack-elk/capturas/mejoras_scraping_logs.png))
tiene documentos del 2, 4, 7, 8, 9, 10 y 17 de diciembre (372 en total). Después de lanzar el
scraping con el cambio nuevo conviene repetirla y añadir `GET _cat/indices/scraping-neae-*?v`,
para que se vean los índices con fecha y sus documentos.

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

Con date math, para que cada rollover lleve la fecha del día:

```json
PUT %3Cscraping-neae-%7Bnow%2Fd%7D-000001%3E
{
  "aliases": {
    "scraping-neae": {
      "is_write_index": true
    }
  }
}
```

### 4. Configurar Logstash

El ejemplo de salida de scraping escribe en el alias, no en un índice diario. El alias, la
plantilla y la política ya existen, así que Logstash no tiene que crearlos (y su API key no
necesita permisos para ello):

```ruby
index => "scraping-neae"
action => "create"
manage_template => false
ilm_enabled => false
```

El fichero real `20-output_scraping.conf` no se versiona porque contiene la API key.

## Verificación

```json
GET _ilm/policy/politica-scraping-neae-g2
GET _index_template/plantilla-scraping-neae-g2
GET _alias/scraping-neae
GET scraping-neae-*/_ilm/explain?only_managed=true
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
