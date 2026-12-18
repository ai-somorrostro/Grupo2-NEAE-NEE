# Kafka · Pipeline NEAE

```
flow de Prefect ──▶ productor_eventos.py ──▶ topic neae.eventos ──▶ consumidor_postgres.py ──▶ PostgreSQL
 (tras la limpieza)  (task "05 publicar")      (clave = doc_id)       (procesa con Polars)
```

El productor avisa de qué documentos del dataset limpio son **nuevos**, han sido
**modificados** o se han **borrado**. Los mensajes **no llevan contenido**, solo
identificadores: Kafka guarda los mensajes en disco varios días y así no se duplica el texto.
El consumidor lee el documento de `data/clean/chunks_limpios.json`.

| Archivo | Qué hace |
|---|---|
| `productor_eventos.py` | Calcula los cambios y publica un evento por documento. Lo llama el flow de Prefect y también se puede lanzar solo |
| `consumidor_postgres.py` | **El consumidor real**: lee cada evento, procesa el documento con Polars y lo guarda en PostgreSQL |
| `documentos.py` | Monta cada documento (texto, etiquetas, etapas y licencia) y calcula su `checksum`. Lo usan el productor y el consumidor |
| `verificar_postgres.py` | Compara el dataset con PostgreSQL y, si se le pide, publica lo que falta |
| `reprocesar_errores.py` | Vuelve a intentar los eventos que acabaron en `neae.errores`, cuando ya se ha corregido la causa |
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

## El consumidor de PostgreSQL

```bash
python kafka/consumidor_postgres.py                 # se queda escuchando (Ctrl+C para salir)
python kafka/consumidor_postgres.py --hasta-vaciar  # procesa lo pendiente y termina
```

Usa la configuración del `.env` (PostgreSQL y Kafka). Por cada evento:

1. Valida el mensaje.
2. `nuevo` / `modificado`: busca el documento en `data/clean/chunks_limpios.json` y lo procesa
   con Polars: texto completo en orden, nº de chunks, palabras, páginas y etiquetas. Las etapas
   y la licencia salen de `config/catalogo_documentos.csv`.
3. Lo guarda en PostgreSQL en **una sola transacción** (o todo o nada): `documento` (upsert por
   `doc_id`, estado `procesado`), `fuente`, `licencia`, dificultades, etapas y los contadores de
   su `ejecucion`. Si cambia el contenido, cierra la versión vigente y abre otra en
   `documento_version`. Un `borrado` es **lógico**: `estado = 'borrado'`.
4. **Solo después** confirma el mensaje a Kafka (commit del offset, grupo `neae-postgres`).

| Situación | Qué pasa |
|---|---|
| Mensaje mal formado, evento desconocido o documento que no está en `data/clean` | Se manda a `neae.errores` con el motivo, se cuenta en `ejecucion.errores` y se sigue con el siguiente |
| El dataset tiene otra versión del documento (su `checksum` no es el del evento) | Igual: a `neae.errores`. No se guarda una versión que no es la anunciada |
| PostgreSQL rechaza el contenido (por ejemplo, un carácter nulo en el texto) | Igual: a `neae.errores`. No bloquea la cola |
| Kafka no confirma que el error se ha guardado en `neae.errores` | El programa termina **sin** confirmar el mensaje original, para no perderlo |
| Falta `data/clean/chunks_limpios.json` o no existen las tablas | El programa termina **sin** confirmar: el problema es de la instalación, no del mensaje. Docker lo reinicia hasta que se corrija |
| PostgreSQL caído | El mensaje **no** se confirma: el consumidor espera, se reconecta cuando vuelve y lo procesa. Los mensajes esperan en Kafka |
| El mismo mensaje llega dos veces | El upsert lo detecta (`sin_cambios`): no se duplica nada |
| El consumidor se cae a mitad | Al volver, Kafka le entrega desde el último mensaje confirmado |

### Reprocesar los errores

Cuando se ha corregido la causa (por ejemplo, se ha arreglado un documento y se ha vuelto a
generar el dataset):

```bash
docker compose exec consumidor-postgres python kafka/reprocesar_errores.py --ver   # qué haría
docker compose exec consumidor-postgres python kafka/reprocesar_errores.py         # lo hace
```

Publica un evento por documento con la versión que hay **ahora** en el dataset, no con la que
falló. Cada error se atiende una vez (grupo `neae-reproceso`); si el documento vuelve a fallar,
vuelve a `neae.errores`. Queda registrado en la tabla `ejecucion` como `reproceso-<fecha>`.

### Comprobar que no falta nada

El productor da un evento por publicado cuando Kafka lo confirma. Los mensajes se guardan en los
volúmenes `kafka_data`, `zookeeper_data` y `zookeeper_log`, y sobreviven a `docker compose down`.
Si aun así se pierden (`down -v`, un disco estropeado), esto lo detecta y lo arregla:

```bash
docker compose exec consumidor-postgres python kafka/verificar_postgres.py             # compara
docker compose exec consumidor-postgres python kafka/verificar_postgres.py --reparar   # publica lo que falta
```

## Varios consumidores en paralelo

Los consumidores del grupo `neae-postgres` se reparten las particiones de `neae.eventos`:

```bash
docker compose up -d --scale consumidor-postgres=3
docker compose logs consumidor-postgres | grep "Particiones"
```

- **Una partición la lee un solo consumidor del grupo**, así que con 3 particiones trabajan
  como mucho 3. Un cuarto se queda de reserva y entra si se cae otro.
- **Si se cae uno, sus particiones pasan a los demás** (rebalanceo). Continúan desde el último
  mensaje confirmado: no se pierde ni se repite nada, y si se repitiera, el upsert lo detecta.
- **El orden se mantiene por documento**, porque la clave del mensaje es el `doc_id` y todos
  los eventos de un documento van a la misma partición. Entre documentos distintos no hay orden,
  y no hace falta: cada uno se guarda por separado. El único caso que relaciona dos `doc_id` (un
  archivo sustituido por otro) da el mismo resultado llegue antes uno u otro.
- **Para más paralelismo hay que añadir particiones**, y solo se pueden añadir, no quitar. Al
  añadirlas cambia la partición de cada `doc_id`, así que conviene hacerlo con la cola vacía.
  Cuántas hacen falta: eventos por segundo que llegan entre eventos por segundo que guarda un
  consumidor.
- **`casos_uso` tiene una sola partición a propósito**: su consumidor escribe en un único archivo
  JSON y dos a la vez lo estropearían.
- Con un solo broker y réplica 1, las particiones dan paralelismo, no tolerancia a fallos.

Para que de verdad vayan en paralelo, el consumidor no bloquea filas que comparten todos (la
ejecución, la fuente `gobierno_vasco`, que tienen 81 documentos): las lee, las crea solo si
faltan y suma los contadores al final de la transacción. Antes, tres consumidores tardaban más
que uno. Medición con los 128 documentos (`pruebas/medir_consumidores.py`):

| Consumidores | Antes | Ahora |
|---|---|---|
| 1 | 0,82 s | 0,85 s |
| 2 | 0,89 s | 0,54 s |
| 3 | 0,93 s | 0,43 s |

Detalle en [`pruebas/resultados/consumidores_paralelo.md`](../pruebas/resultados/consumidores_paralelo.md).

## Cómo decide cada evento

Compara cada documento del dataset limpio con lo último que se publicó correctamente
(`data/reports/estado_kafka.json`, que guarda `doc_id → checksum`):

| Evento | Cuándo |
|---|---|
| `nuevo` | El documento está en el dataset y no se había publicado |
| `modificado` | Ya se había publicado, pero ha cambiado su texto, título, ruta, etiquetas, etapas o licencia (otro checksum) |
| `borrado` | Se había publicado y ya no está en el dataset |

Si no hay cambios, no se publica nada. Un archivo de `data/raw` que se sustituye por otra
versión cambia de `doc_id` (es el hash del archivo), así que aparece como un `borrado` del
antiguo y un `nuevo` del actual. Los une la ruta: en `documento_version` son dos versiones del
mismo documento, aunque los dos eventos lleguen en distinto orden.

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
| `checksum` | SHA-256 de todo lo que se guarda del documento; `null` en los `borrado` |
| `ejecucion` | Nombre de la ejecución del flow de Prefect que lo publicó (`manual` si se lanza solo) |
| `fecha` | Fecha de publicación (ISO 8601) |

## Gestión de errores

| Situación | Qué pasa |
|---|---|
| Kafka apagado o inaccesible | La task falla con un error claro, Prefect la reintenta 3 veces (cada 30 s) y el flow queda en `Failed`. El dataset de `data/clean` ya está guardado y no se toca |
| Kafka no confirma algún mensaje | `acks=all`: un mensaje cuenta como enviado cuando Kafka lo ha guardado. Si falta alguna confirmación, la task falla y se reintenta |
| Un reintento envía un mensaje dos veces | `enable.idempotence=True`: Kafka descarta el duplicado |
| La publicación falló | `estado_kafka.json` no se actualiza: la siguiente ejecución del flow, aunque no haya cambios en los datos, ve que hay eventos pendientes y los publica |