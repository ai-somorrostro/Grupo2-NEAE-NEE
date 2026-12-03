# Kafka · Pipeline NEAE

```
flow de Prefect ──▶ productor_eventos.py ──▶ topic neae.eventos ──▶ consumidor ──▶ PostgreSQL
 (tras la limpieza)  (task "05 publicar")      (clave = doc_id)       (rama postgres)
```

El productor avisa de qué documentos del dataset limpio son **nuevos**, han sido
**modificados** o se han **borrado**. Los mensajes **no llevan contenido**, solo
identificadores: Kafka guarda los mensajes en disco varios días y así no se duplica el texto.
El consumidor lee el documento de `data/clean/chunks_limpios.json`.

| Archivo | Qué hace |
|---|---|
| `productor_eventos.py` | Calcula los cambios y publica un evento por documento. Lo llama el flow de Prefect y también se puede lanzar solo |
| `consumidor_prueba.py` | Lee el topic y muestra los eventos por pantalla. Solo para comprobar que llegan: **no guarda nada** |

## Cómo se ejecuta (en local, con Docker Desktop)

```bash
docker compose up -d                       # Kafka + topics + Kafka UI (http://localhost:8080)
python kafka/consumidor_prueba.py          # terminal 1: queda escuchando
python kafka/productor_eventos.py          # terminal 2: publica los cambios
python kafka/productor_eventos.py --todo   # publica todos los documentos como "nuevo"
```

Dentro del pipeline se publica solo, al final del flow:

```bash
python pipeline/flujo_prefect.py              # incluye la task "05 publicar en Kafka"
python pipeline/flujo_prefect.py --sin-kafka  # sin publicar (si Kafka no está arrancado)
```

Otro servidor de Kafka: `KAFKA_BOOTSTRAP=host:puerto` (en PowerShell: `$env:KAFKA_BOOTSTRAP="host:puerto"`).

Los topics los crea el servicio `kafka-init` del `docker-compose.yml`:

| Topic | Particiones | Se conservan | Para qué |
|---|---|---|---|
| `neae.eventos` | 3 | 7 días | Eventos de documentos |
| `neae.errores` | 1 | 30 días | Mensajes que el consumidor no ha podido procesar |

## Cómo decide cada evento

Compara cada documento del dataset limpio con lo último que se publicó correctamente
(`data/reports/estado_kafka.json`, que guarda `doc_id → checksum`):

| Evento | Cuándo |
|---|---|
| `nuevo` | El documento está en el dataset y no se había publicado |
| `modificado` | Ya se había publicado, pero su texto limpio ha cambiado (otro checksum) |
| `borrado` | Se había publicado y ya no está en el dataset |

Si no hay cambios, no se publica nada. Un archivo de `data/raw` que se sustituye por otra
versión cambia de `doc_id` (es el hash del archivo), así que aparece como un `borrado` del
antiguo y un `nuevo` del actual.

## Formato del mensaje

- **Topic:** `neae.eventos`
- **Clave:** `doc_id`. Los eventos de un mismo documento van siempre a la misma partición y en
  orden (por ejemplo, un `nuevo` y después un `modificado`).
- **Valor** (JSON):

```json
{"version": 1, "evento": "nuevo", "doc_id": "e232c43f79db",
 "checksum": "57a7716fe159b49e834f0dfe80b72b21f5eb08b4a4899b146acea3a570351234",
 "ejecucion": "impossible-eel", "fecha": "2026-12-03T02:00:12"}
```

| Campo | Qué es |
|---|---|
| `version` | Versión del formato (ahora `1`) |
| `evento` | `nuevo`, `modificado` o `borrado` |
| `doc_id` | Identificador del documento (12 primeros caracteres del SHA-256 del archivo original) |
| `checksum` | SHA-256 del texto limpio del documento; `null` en los `borrado` |
| `ejecucion` | Nombre de la ejecución del flow de Prefect que lo publicó (`manual` si se lanza solo) |
| `fecha` | Fecha de publicación (ISO 8601) |

## Gestión de errores

| Situación | Qué pasa |
|---|---|
| Kafka apagado o inaccesible | La task falla con un error claro, Prefect la reintenta 3 veces (cada 30 s) y el flow queda en `Failed`. El dataset de `data/clean` ya está guardado y no se toca |
| Kafka no confirma algún mensaje | `acks=all`: un mensaje cuenta como enviado cuando Kafka lo ha guardado. Si falta alguna confirmación, la task falla y se reintenta |
| Un reintento envía un mensaje dos veces | `enable.idempotence=True`: Kafka descarta el duplicado |
| La publicación falló | `estado_kafka.json` no se actualiza: la siguiente ejecución del flow, aunque no haya cambios en los datos, ve que hay eventos pendientes y los publica |
