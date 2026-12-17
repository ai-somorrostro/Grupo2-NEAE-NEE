# Plantillas de índice (index templates)

Cada índice que llena Logstash tiene su plantilla, para que los campos tengan el tipo correcto
desde el primer documento y no dependan del mapping dinámico.

| Plantilla | Índices | Quién escribe |
|---|---|---|
| [`plantilla-consultas-chatbot-g2.json`](plantilla-consultas-chatbot-g2.json) | data stream `neae-consultas-activo` | chatbot → Logstash :8081 |
| [`plantilla-casos-neae-g2.json`](plantilla-casos-neae-g2.json) | `neae-casos-g2` | consumidor de Kafka y agente de casos → Logstash :8080 |
| [`plantilla-scraping-neae-g2.json`](plantilla-scraping-neae-g2.json) | `scraping-neae-*` (alias `scraping-neae`) | scraper → Logstash :8082 |

El índice principal `neae-chunks` no usa plantilla: se crea a mano con
[`../indice_neae_chunks.json`](../indice_neae_chunks.json).

## Qué tiene cada una

### Historial del chatbot (`plantilla-consultas-chatbot-g2`)

Un campo por cada uno que envía `chatbot/registro_elastic.py` y por cada uno que añade el filtro
de Logstash:

| Origen | Campos |
|---|---|
| Chatbot | `@timestamp`, `pregunta`, `pregunta_entendida`, `respuesta`, `abstencion`, `busquedas`, `tipo_necesidad`, `herramientas`, `mejor_nota_reranker`, `umbral`, `tiempo_total_s`, `tiempo_respuesta_ms`, `tiempos.*`, `modelo`, `sesion_id`, `fuentes.*` |
| Logstash | `etapa`, `edad`, `dato_anonimizado`, `modelo_familia`, `modelo_variante`, `tags` |

- **`pregunta`** es `text` (para buscar por palabras) con un subcampo **`pregunta.keyword`**
  (para agrupar). Con eso el panel "Preguntas más frecuentes" agrupa por `pregunta.keyword` y
  ya no hace falta el campo calculado `pregunta_frecuente` que tenía el data view.
- `herramientas`, `modelo`, `sesion_id`, `tipo_necesidad` son `keyword`: se filtran y se agrupan
  tal cual. Los dashboards usan ya estos nombres (sin `.keyword`).
- `tiempos` es un objeto con los tiempos conocidos como `float` y `dynamic: true`, porque el
  chatbot añade tiempos por cada llamada a la API (`api_<herramienta>_ms`).

### Casos (`plantilla-casos-neae-g2`)

Recibe dos tipos de documento:

- **Casos de aula** (`tipo_documento: caso_uso`): los campos de `data/casos/casos_simulados.json`
  más los que aplana Logstash (`problema_*`, `solucion_*`) y `fecha_hora` de los que llegan en
  tiempo real.
- **Traspasos del agente de casos** (`tipo_documento: traspaso_caso`, de
  `chatbot/agente_casos.py`): `caso_id`, `fecha_traspaso`, `destino`, `envio_estado`,
  `envio_error`, `envio_intentos`, `preguntas`. El caso completo (`caso`) y la conversación
  (`traza`) se guardan con `enabled: false`: quedan en el documento para consultarlos, pero no se
  indexan sus campos (son objetos con forma variable y no se buscan por ellos).

`etapa`, `tipo_necesidad`, `subtipo`, `publico`, `curso`, `origen` son `keyword`; `titulo` y
`nombre_necesidad` son `text` con `.keyword`.

### Scraping (`plantilla-scraping-neae-g2`)

`codigo_http` entero, `url` keyword, `fecha` date. `nivel`, `dominio`, `seccion` y `resultado`
van como `text` + `.keyword`: es lo mismo que tienen los índices diarios antiguos (creados con
mapping dinámico), y así el data view `scraping-neae-*` no tiene conflictos de tipo. Los paneles
y las consultas agrupan por `nivel.keyword`, `seccion.keyword`...

## Cómo aplicarlas (Kibana → Dev Tools, usuario `elastic`)

Las plantillas solo afectan a los índices que se creen **después**. Por eso, además de
guardarlas, hay que pasar los datos que ya existen.

### 1. Guardar las tres plantillas

```json
PUT _index_template/plantilla-consultas-chatbot-g2
{ ...contenido de plantilla-consultas-chatbot-g2.json... }

PUT _index_template/plantilla-casos-neae-g2
{ ...contenido de plantilla-casos-neae-g2.json... }

PUT _index_template/plantilla-scraping-neae-g2
{ ...contenido de plantilla-scraping-neae-g2.json... }

// Si se había guardado la de casos con el nombre antiguo
DELETE _index_template/plantilla-casos
```

### 2. Historial del chatbot: rollover y copiar lo antiguo

```json
// Nuevo índice de escritura del data stream, ya con la plantilla nueva
POST neae-consultas-activo/_rollover

// Ver los índices del data stream: el último es el nuevo; los anteriores tienen el mapping viejo
GET _data_stream/neae-consultas-activo

// Copiar cada índice antiguo al data stream (repetir con cada uno)
POST _reindex
{
  "source": { "index": ".ds-neae-consultas-activo-2026.12.09-000001" },
  "dest":   { "index": "neae-consultas-activo", "op_type": "create" }
}

// Comprobar que el número cuadra: el antiguo y los copiados
GET .ds-neae-consultas-activo-2026.12.09-000001/_count
GET neae-consultas-activo/_count

// Borrar el índice antiguo (ya no es el de escritura, se puede)
DELETE .ds-neae-consultas-activo-2026.12.09-000001

// Comprobar el mapping nuevo
GET neae-consultas-activo/_mapping/field/pregunta*
```

Hasta que se borra el índice antiguo cada consulta sale dos veces; por eso se comprueba y se
borra seguido. Así todo el historial queda con el mapping nuevo y los paneles cuentan bien.

### 3. Casos: rehacer `neae-casos-g2` con la plantilla

Parar antes el productor de casos en tiempo real (o hacerlo cuando no lleguen casos).

```json
POST _reindex
{ "source": { "index": "neae-casos-g2" }, "dest": { "index": "neae-casos-g2-copia" } }

GET neae-casos-g2/_count
GET neae-casos-g2-copia/_count          // el mismo número

DELETE neae-casos-g2

POST _reindex
{ "source": { "index": "neae-casos-g2-copia" }, "dest": { "index": "neae-casos-g2" } }

GET neae-casos-g2/_count
GET neae-casos-g2/_mapping/field/etapa  // "type": "keyword"
DELETE neae-casos-g2-copia
```

`neae-casos-g2` se vuelve a crear con la plantilla al recibir la copia. Si algo sale mal, los
casos se pueden volver a mandar con `casos_uso/reenviar_casos_logstash.py`.

### 4. Scraping

No hay que copiar nada: la plantilla se aplica al siguiente índice del alias (el de date math de
[`../ilm/README.md`](../ilm/README.md), que conviene crear **después** de este paso).

### 5. Dashboards

Importar otra vez `Dashboards_ELK/neae-casos-consultas.ndjson` y
`Dashboards_ELK/neae-casos-tiempo-real.ndjson` (Stack Management → Saved objects → Import,
con **Overwrite**). Después, en el data view `neae-consultas-activo`, pulsar "Refresh fields".

Comprobar en el dashboard `NEAE - Consultas` que "Preguntas más frecuentes" sale igual que antes
y hacer la captura para las evidencias.
