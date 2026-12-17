# Logstash

Logstash 9.5.7 corre en la máquina **g2-logstash-kibana (192.168.136.213)**, junto a Kibana.
Tiene tres pipelines, declarados en [`pipelines.yml`](pipelines.yml). Cada uno está en su
carpeta, con un archivo por sección:

| Archivo | Qué hace |
|---|---|
| `01-input_*.conf` | Por dónde entran los datos (puerto HTTP o fichero) |
| `10-filter_*.conf` | Las transformaciones (grok, date, mutate, translate...) |
| `20-output_*.conf.example` | A qué índice van. En la máquina es `.conf` y lleva la API key; aquí está sin secretos |

En la máquina las carpetas están en `~/stack-elk/logstash-9.5.7/config/<pipeline>/` y
`logstash.yml` es el de fábrica.

| Pipeline | Entrada | Quién envía | Índice de destino |
|---|---|---|---|
| `casos_neae` | HTTP :8080 (JSON) | `casos_uso/consumer_casos.py` (Kafka → Logstash) | `neae-casos-g2` |
| `consultas_chatbot` | HTTP :8081 (JSON) | `chatbot/registro_elastic.py` (cada pregunta al chatbot) | data stream `neae-consultas-activo` |
| `scraping_logs` | HTTP :8082 (texto) y fichero `/home/g2/datos/scraping.log` | `scripts/00_scraping_inklusiogunea.py` (una línea por página) | alias `scraping-neae` (un índice por día, ILM) |

Las salidas van a los **tres nodos** del clúster (`hosts` con las tres IP), así que si cae
uno Logstash sigue escribiendo en los otros dos. Se autentican con la API key
`logstash-ingesta-g2-3`, que **solo puede añadir documentos** en los índices del proyecto (la
real está solo en la máquina; permisos y cómo crearla en
[`../seguridad/README.md`](../seguridad/README.md)). Comprueban el certificado del clúster
con su CA (`ssl_certificate_authorities` + `ssl_verification_mode => "full"`), y llevan
`manage_template => false` e `ilm_enabled => false`: plantillas, alias y políticas ya están en
Elasticsearch y Logstash no tiene permiso para tocarlos.

Todos los eventos llevan una **etiqueta** (`tags`) que pone el input (`casos_neae`,
`consultas_chatbot`, `scraping_logs`). Los filtros y las salidas empiezan con
`if "<etiqueta>" in [tags]`: así un evento nunca acaba en el índice de otro pipeline.

---

## 1. `scraping_logs`: logs del scraping (grok)

Es el pipeline de **texto sin estructura**, así que es donde más trabajo hace grok.

### Entrada ([`01-input_scraping.conf`](scraping_logs/01-input_scraping.conf))

- `http` en el puerto 8082: es por donde llega el log del scraping. El scraper
  (`scripts/00_scraping_inklusiogunea.py`) corre en el servidor GPU, escribe cada línea en su
  `data/logs/scraping.log` y la manda también aquí con un POST de texto
  (`LOGSTASH_SCRAPING_URL`).
- `file`: lee `/home/g2/datos/scraping.log` desde el principio (`start_position =>
  "beginning"`) y guarda por dónde va en `sincedb_scraping`, para no repetir líneas al
  reiniciar. Sirve para cargar un log copiado a esta máquina (por ejemplo, el de una ejecución
  en la que Logstash estaba parado): `scp g2@192.168.136.227:<repo>/data/logs/scraping.log ~/datos/`.

Formato de cada línea:

```
[2026-12-13 03:00:12,345] INFO - URL: https://www.inklusiogunea.eus/tdah - Estado: 200 - 3 PDF descargados
[2026-12-13 03:05:00] INFO - Scraping terminado: 58 páginas
```

### Filtro ([`10-filter_scraping.conf`](scraping_logs/10-filter_scraping.conf))

1. **`mutate` (remove_field)**: quita los campos que añaden los inputs (`url`, `http`,
   `user_agent`, `host`, `log`, `event`, `@version`). Se hace **antes** del grok porque el
   input HTTP crea un objeto `url` que chocaría con la URL que saca el grok (el mapping la
   espera como `keyword`).
2. **`grok`** sobre `message`, con dos patrones que se prueban en orden:

   | Patrón | Para qué líneas | Campos |
   |---|---|---|
   | `\[%{TIMESTAMP_ISO8601:fecha}\] %{LOGLEVEL:nivel} - URL: %{URI:url} - Estado: %{INT:codigo_http:int}( - %{GREEDYDATA:detalle})?` | Una página descargada (o fallida) | `fecha`, `nivel`, `url`, `codigo_http` (entero), `detalle` (opcional) |
   | `\[%{TIMESTAMP_ISO8601:fecha}\] %{LOGLEVEL:nivel} - %{GREEDYDATA:detalle}` | Mensajes generales (inicio, resumen...) | `fecha`, `nivel`, `detalle` |

   Los patrones van anclados (`^...$`) para que no encajen a medias. Si una línea no
   encaja en ninguno, se guarda igual (con el `message` original) y con la etiqueta
   **`_grok_scraping_fallo`**, para encontrarla en Kibana (`tags : _grok_scraping_fallo`)
   en vez de perderla.
3. **`date`**: convierte `fecha` (hora de Madrid, con o sin milisegundos, o ISO8601) en
   `@timestamp`, y `mutate copy` deja `fecha` también en ISO8601. Hace falta porque el
   formato del log (`2026-12-13 03:00:12,345`) no cumple el `strict_date_optional_time` de la
   plantilla, y Elasticsearch rechazaría el documento. Si la fecha no se puede leer, pone la
   etiqueta `_fecha_scraping_fallo`.
4. **`mutate uppercase`** de `nivel` (INFO, WARNING, ERROR...).
5. **Segundo `grok`**, sobre el campo `url`: saca `dominio` (`inklusiogunea.eus`, sin
   `www.`) y `seccion` (primer tramo de la ruta sin el idioma `/es/`, p. ej. `tdah`). Así en Kibana se puede ver
   qué secciones de la web fallan más.
6. **Condicionales** sobre `codigo_http`: añade `resultado` = `ok` (2xx), `redireccion`
   (3xx), `error_cliente` (4xx) o `error_servidor` (5xx).

Ejemplo de evento final:

```json
{
  "@timestamp": "2026-12-13T02:00:12.345Z",
  "fecha": "2026-12-13T02:00:12.345Z",
  "nivel": "INFO",
  "url": "https://www.inklusiogunea.eus/tdah/guias?x=1",
  "dominio": "inklusiogunea.eus",
  "seccion": "tdah",
  "codigo_http": 200,
  "resultado": "ok",
  "detalle": "3 PDF descargados",
  "tags": ["scraping_logs"]
}
```

### Salida ([`20-output_scraping.conf.example`](scraping_logs/20-output_scraping.conf.example))

Escribe en el alias `scraping-neae` (`action => "create"`). El alias se creó con date math
(`<scraping-neae-{now/d}-000001>`) y la política `politica-scraping-neae-g2` hace rollover
diario, así que hay un índice por día con su fecha en el nombre
(`scraping-neae-2026.12.18-000001`, `scraping-neae-2026.12.19-000002`...). Detalles en
[`../ilm/README.md`](../ilm/README.md). Plantilla:
[`../index_templates/plantilla-scraping-neae-g2.json`](../index_templates/plantilla-scraping-neae-g2.json).

---

## 2. `consultas_chatbot`: historial del chatbot (grok sobre la pregunta)

### Entrada ([`01-input_consultas.conf`](consultas_chatbot/01-input_consultas.conf))

`http` en el puerto 8081 con `codec => json`: el chatbot manda un JSON por pregunta
(`pregunta`, `respuesta`, `abstencion`, `tipo_necesidad`, `tiempos`, `fuentes`,
`modelo`...). Antes de enviarla, `chatbot/anonimizar.py` cambia los datos personales por
marcadores como `[PERSONA]` o `[EMAIL]`.

### Filtro ([`10-filter_consultas.conf`](consultas_chatbot/10-filter_consultas.conf))

1. **`mutate`**: `tiempo_respuesta_ms` a entero (para medias y percentiles en Kibana) y
   quita `headers`, `host` y `@version`.
2. **`grok` de etapa** sobre `pregunta`: busca la etapa educativa que nombra el docente
   (infantil, primaria, secundaria/ESO, bachillerato, FP, y en euskera haur hezkuntza,
   lehen hezkuntza, DBH), sin distinguir mayúsculas. Guarda la palabra en `etapa`.
3. **`mutate lowercase` + `translate`**: normaliza la etapa a un valor fijo (`Infantil`,
   `Primaria`, `ESO`, `Bachillerato`, `FP`). Así "secundaria", "ESO" y "DBH" cuentan como
   lo mismo en un gráfico.
4. **`grok` de edad**: `%{INT:edad:int} (años|urte)` guarda la edad del alumno como entero.
5. **`grok` de anonimización**: si la pregunta tiene un marcador (`[PERSONA]`, `[EMAIL]`,
   `[DNI]`, `[TELEFONO]`, `[FECHA]`, `[AULA]`), guarda el primero en `dato_anonimizado` y
   añade la etiqueta `anonimizada`. Sirve para medir cuántas consultas traían datos
   personales (riesgo R1 del documento de riesgos).
6. **`grok` del modelo**: parte `modelo` en `modelo_familia` y `modelo_variante`
   (`qwen3.6:35b-a3b` → `qwen3.6` y `35b-a3b`).

En los grok 2, 4 y 5 `tag_on_failure => []`: que una pregunta no diga la etapa o la edad es
lo normal, no un error. En el del modelo sí se etiqueta (`_grok_modelo_fallo`).

Ejemplo: la pregunta *"Mi alumna [PERSONA] tiene 7 años y está en 2º de Primaria"* acaba con
`etapa: "Primaria"`, `edad: 7`, `dato_anonimizado: "PERSONA"` y la etiqueta `anonimizada`.

### Salida ([`20-output_consultas.conf.example`](consultas_chatbot/20-output_consultas.conf.example))

Data stream `neae-consultas-activo` con `action => "create"` (los data streams solo admiten
crear documentos, no sobrescribirlos). Plantilla:
[`../index_templates/plantilla-consultas-chatbot-g2.json`](../index_templates/plantilla-consultas-chatbot-g2.json).

---

## 3. `casos_neae`: casos de uso de Kafka

### Entrada ([`01-input_casos.conf`](casos_neae/01-input_casos.conf))

`http` en el puerto 8080 con `codec => json`. Los envía `casos_uso/consumer_casos.py` cuando
ha leído un caso de Kafka y lo ha validado.

### Filtro ([`10-filter_casos.conf`](casos_neae/10-filter_casos.conf))

1. **`drop`** si el caso no tiene `chunk_id` (no se podría enlazar con la guía de la que sale).
2. **`mutate copy`**: aplana los objetos anidados `problema` y `solucion` en campos de primer
   nivel (`problema_descripcion`, `solucion_medidas`...), que se filtran y agregan mejor en
   Kibana. Después **`remove_field`** quita los originales y los campos del input HTTP.
3. **`date`**: la fecha del caso pasa a `@timestamp` (zona Europe/Madrid).

Aquí no hace falta grok: el caso ya llega como JSON con sus campos.

### Salida ([`20-output_casos.conf.example`](casos_neae/20-output_casos.conf.example))

Índice `neae-casos-g2` con `document_id => "%{[chunk_id]}"`: si un caso se reenvía, se
actualiza en vez de duplicarse.

---

## Plugins usados

| Plugin | Pipeline | Para qué |
|---|---|---|
| `http` (input) | los tres | Recibir eventos por HTTP de los scripts de Python |
| `file` (input) | scraping_logs | Leer el log del scraping |
| `json` (codec) | casos, consultas | Convertir el cuerpo de la petición en campos |
| `grok` | scraping_logs, consultas_chatbot | Sacar campos de texto libre (log, URL, pregunta, modelo) |
| `date` | scraping_logs, casos_neae | Usar la fecha del dato como `@timestamp` |
| `mutate` | los tres | Convertir tipos, copiar, renombrar, quitar campos, mayúsculas |
| `translate` | consultas_chatbot | Normalizar sinónimos de la etapa educativa |
| `drop` | casos_neae | Descartar casos incompletos |
| `elasticsearch` (output) | los tres | Escribir en el clúster con API key e ILM |

## Cómo probar los filtros en local

Los filtros se pueden probar sin tocar el clúster con la imagen oficial
`docker.elastic.co/logstash/logstash:9.5.7`: los mismos `01-input` y `10-filter`, el host
cambiado a `0.0.0.0` y la salida a `stdout`, para ver cada evento por pantalla:

```bash
# 20-output.conf de prueba en cada carpeta:
output { stdout { codec => json_lines } }

docker run --rm -p 18081:8081 -p 18082:8082 \
  -v "$PWD/prueba:/usr/share/logstash/t" \
  -v "$PWD/prueba/pipelines.yml:/usr/share/logstash/config/pipelines.yml" \
  docker.elastic.co/logstash/logstash:9.5.7

curl -XPOST localhost:18082 -H 'Content-Type: text/plain' \
  --data-binary '[2026-12-14 08:30:01,002] INFO - URL: https://www.inklusiogunea.eus/altas-capacidades - Estado: 503 - reintento 2'
curl -XPOST localhost:18081 -H 'Content-Type: application/json' \
  -d '{"pregunta":"Mi alumna [PERSONA] tiene 7 años y está en 2º de Primaria","modelo":"qwen3.6:35b-a3b"}'
```

Con estas pruebas, las líneas de log con URL (200, 301, 404, 503) y sin URL se separan en sus
campos, una línea que no sigue el formato queda con `_grok_scraping_fallo`, y en las consultas
salen la etapa (también en euskera: "Lehen Hezkuntza" → Primaria, "DBH" → ESO), la edad
(`7 años`, `12 urte`), el marcador anonimizado y el modelo.

## Cómo llevar un cambio a la máquina de Logstash

1. Copiar los `10-filter_*.conf` a `~/stack-elk/logstash-9.5.7/config/<pipeline>/`.
2. Reiniciar Logstash (`logstash.yml` es el de fábrica, sin recarga automática).
3. Si el cambio añade campos, aplicar también las plantillas (`PUT _index_template/...`) para
   que tengan su tipo (por ejemplo `dominio`, `seccion`, `resultado`, `edad`,
   `dato_anonimizado`, `modelo_familia` y `modelo_variante`). Sin plantilla también funciona,
   porque el mapping es dinámico, pero los textos se indexan como `text` + `keyword`. Las
   plantillas solo afectan a los índices nuevos: el siguiente índice diario de scraping o el
   siguiente rollover del data stream.
