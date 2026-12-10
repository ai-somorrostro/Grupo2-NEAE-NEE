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
| POST | `/buscar` | sí | Pregunta → fragmentos + `hay_respuesta` |
| GET | `/necesidades` | sí | Tipos de necesidad del índice y sus chunks |
| GET | `/docs` | no | Documentación interactiva |

La clave va en la cabecera `X-API-Key`.

```bash
curl -s -X POST http://192.168.136.227:8000/buscar \
  -H "X-API-Key: $API_CLAVE" -H "Content-Type: application/json" \
  -d '{"pregunta": "¿Qué adaptaciones hay para un alumno con TDAH?", "k": 5}'
```

`hay_respuesta` es `true` si el mejor fragmento supera el umbral del reranker (0.988, sacado
del benchmark). Si es `false`, el modelo de respuesta debe decir que no tiene esa información.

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

```bash
# Clúster (GPU por CDI)
docker compose -f api/docker-compose.yml up -d --build
# Portátil con Docker Desktop y GPU NVIDIA
docker compose -f api/docker-compose.yml -f api/docker-compose.local.yml up -d --build
```

## Arrancar sin Docker (en el clúster)

```bash
source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:crear_app --factory --app-dir api --host 0.0.0.0 --port 8000
```

Tarda unos segundos en cargar los modelos. Para dejarla en marcha, dentro de tmux.

## Pruebas

Sin GPU ni Elasticsearch (modelos y Elastic falsos):

```bash
pytest api/test_api.py -q
```