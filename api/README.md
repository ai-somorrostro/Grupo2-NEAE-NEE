# API de búsqueda NEAE

Recibe la pregunta de un docente y devuelve los fragmentos del corpus que la responden y si
hay respuesta. No genera la respuesta: eso lo hace el modelo de respuesta con estos fragmentos.

```
pregunta ─▶ pplx-embed-context ─▶ Elasticsearch (kNN, 20 candidatos) ─▶ Qwen3-Reranker ─▶ k mejores + hay_respuesta
```

## Endpoints

| Método | Ruta | Clave | Qué hace |
| --- | --- | --- | --- |
| GET | `/salud` | no | Estado, índice y número de chunks |
| POST | `/buscar` | sí | Pregunta → fragmentos + `hay_respuesta` (semántica, palabras clave o híbrida, con filtros) |
| GET | `/necesidades` | sí | Tipos de necesidad del índice y sus chunks |
| GET | `/estadisticas` | sí | Cuántos documentos y fragmentos hay por necesidad, tipo, fuente, público u origen (con `desde`/`hasta`, solo lo cargado en ese rango) |
| GET | `/evolucion` | sí | Comparativa entre periodos: documentos y fragmentos cargados por día, semana, mes o año, opcionalmente repartidos por un campo |
| POST | `/preguntar` | sí | El asistente completo: agente + reranker + respuesta del LLM con citas y traza |
| GET | `/docs` | no | Documentación interactiva |

La clave va en la cabecera `X-API-Key`.

```bash
curl -s -X POST http://192.168.136.227:8000/buscar \
  -H "X-API-Key: $API_CLAVE" -H "Content-Type: application/json" \
  -d '{"pregunta": "¿Qué adaptaciones hay para un alumno con TDAH?", "k": 5}'
```

`hay_respuesta` es `true` si el mejor fragmento supera el umbral del reranker (0.988 en el
benchmark; en el clúster `RERANKER_UMBRAL=0.95`). Si es `false`, el modelo de respuesta debe
decir que no tiene esa información.

### Modos de búsqueda y filtros (`POST /buscar`)

| Campo | Valores | Para qué |
|---|---|---|
| `modo` | `semantica` (por defecto), `palabras_clave`, `hibrida` | kNN con embeddings; BM25 con tolerancia a erratas (siglas, nombres exactos); las dos juntas |
| `tipo_necesidad` | código del diccionario (`tdah`, `tea`...) | solo esa necesidad |
| `tipo_documento` | `guia`, `protocolo`, `ficha`, `web`... | solo ese tipo |
| `organismo` | `gobierno_vasco`, `orientacion`, `otros`... | solo esa fuente |
| `desde`, `hasta` | fechas `AAAA-MM-DD` | cargados en el índice en ese periodo |

Todos los modos pasan por el reranker, así que el umbral vale igual. Las consultas de
Elasticsearch que hay detrás están en [`elastic/consultas.md`](../elastic/consultas.md).

```bash
curl -s -X POST http://192.168.136.227:8000/buscar -H "X-API-Key: $API_CLAVE"   -H "Content-Type: application/json"   -d '{"pregunta": "protocolo SAAC", "modo": "palabras_clave", "tipo_documento": "protocolo"}'

curl -s "http://192.168.136.227:8000/estadisticas?campo=tipo_documento" -H "X-API-Key: $API_CLAVE"

# lo cargado en diciembre, por fuente
curl -s "http://192.168.136.227:8000/estadisticas?campo=organismo&desde=2026-12-01&hasta=2026-12-31" -H "X-API-Key: $API_CLAVE"
```

### Comparativa entre periodos (`GET /evolucion`)

`date_histogram` sobre `cargado_en` (la fecha en que cada documento entró en el índice, no la de
publicación de la guía). Salen también los periodos sin datos, con 0, para comparar bien.

| Parámetro | Valores | Para qué |
|---|---|---|
| `intervalo` | `day`, `week`, `month` (por defecto), `year` | tamaño de cada periodo |
| `campo` | `tipo_necesidad`, `tipo_documento`, `organismo`, `publico`, `origen` | reparte cada periodo por ese campo (opcional) |
| `tipo_necesidad`, `tipo_documento`, `organismo` | como en `/buscar` | filtros |
| `desde`, `hasta` | `AAAA-MM-DD` | rango de fechas; si `desde` es posterior a `hasta`, 422 |

```bash
curl -s "http://192.168.136.227:8000/evolucion?intervalo=month&campo=tipo_necesidad&desde=2026-11-01" -H "X-API-Key: $API_CLAVE"
```

```json
{"intervalo": "month", "campo": "tipo_necesidad", "total_fragmentos": 120, "total_documentos": 9,
 "periodos": [{"periodo": "2026-11", "fragmentos": 40, "documentos": 3,
               "grupos": [{"valor": "tea", "fragmentos": 40, "documentos": 3}]},
              {"periodo": "2026-12", "fragmentos": 80, "documentos": 6,
               "grupos": [{"valor": "tdah", "fragmentos": 80, "documentos": 6}]}]}
```

### El asistente completo (`POST /preguntar`)

Usa el agente de [`chatbot/agente.py`](../chatbot/agente.py) con el buscador de la propia API y
el LLM de Ollama (`OLLAMA_HOST`). El agente elige entre cuatro herramientas:
`buscar_semantica`, `buscar_palabras_clave`, `contar_documentos` y `comparar_periodos`; las tres
primeras admiten filtros por necesidad, tipo, fuente y fechas (`desde`/`hasta`). Devuelve `respuesta`, `abstencion`, `fuentes`, `traza` (cada
herramienta que ha usado el agente, con sus argumentos, resultado y milisegundos) y `tiempos`.

```bash
curl -s -X POST http://192.168.136.227:8000/preguntar -H "X-API-Key: $API_CLAVE"   -H "Content-Type: application/json" -d '{"pregunta": "¿Qué es un SAAC y cuándo se usa?"}'
```

### Evidencias de consultas y trazas

[`pruebas/evidencias_api.py`](../pruebas/evidencias_api.py) lanza contra la API en marcha una
pregunta pensada para cada herramienta del agente (semántica, palabras clave, filtro por fuente
y por fecha, conteos, comparativa entre periodos, una pregunta con varias partes y una fuera del
corpus) y comprueba la validación (sin clave → 401, datos malos → 422):

```bash
python -m pruebas.evidencias_api --logs neae-api
```

Deja en `pruebas/resultados/evidencias_api/` un JSON por consulta (petición sin la clave,
respuesta y traza del agente), `resumen.md` (qué herramientas usó el agente en cada consulta y si
hizo lo esperado) y `api.log` (los logs del contenedor mientras se lanzaban las consultas).

## Configuración (`.env` de la raíz)

Usa las mismas variables de Elasticsearch que el 06 (`ES_URL`, `ES_API_KEY`, `ES_CA_CERT`,
`ES_INDICE`) y además:

| Variable | Por defecto | Para qué |
| --- | --- | --- |
| `API_CLAVE` | (obligatoria) | Clave que deben mandar los clientes |
| `API_ORIGENES` | vacío | Dominios del frontend permitidos (CORS), separados por comas |
| `RERANKER_MODELO` | `Qwen/Qwen3-Reranker-0.6B` | Reranker |
| `RERANKER_UMBRAL` | `0.988` | Umbral para `hay_respuesta` |
| `CANDIDATOS` | `20` | Fragmentos que trae Elasticsearch antes del reranker |

## Certificado de Elastic

Los compose leen el certificado de `certs/http_ca.crt`, en la raíz del repo, en cualquier
máquina. La carpeta `certs/` está en `.gitignore`: cada uno pone allí su copia.

```bash
mkdir -p certs && cp /home/g2/certs/http_ca.crt certs/      # en el clúster
```

En un portátil, se copia del clúster con `scp` a `certs\http_ca.crt` dentro del repo.

## Arrancar con Docker

En el servidor GPU la API se levanta junto con todo lo demás con el `docker-compose.yml` de la
raíz (servicio `api`, ver el [README principal](../README.md)). Para levantar solo la API:

```bash
# Servidor (GPU por CDI)
docker compose -f api/docker-compose.yml up -d --build
# Portátil con Docker Desktop y GPU NVIDIA
docker compose -f api/docker-compose.yml -f api/docker-compose.local.yml up -d --build
```

## Arrancar sin Docker (en el servidor)

```bash
source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:crear_app --factory --app-dir api --host 0.0.0.0 --port 8000
```

Tarda en cargar los modelos en la GPU. Para que siga en marcha al cerrar la sesión ssh, se lanza dentro de `tmux`.

## Pruebas

Sin GPU ni Elasticsearch (modelos y Elastic falsos):

```bash
pytest api/test_api.py -q
```