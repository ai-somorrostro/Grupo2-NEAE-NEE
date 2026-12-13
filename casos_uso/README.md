# Casos de uso NEAE: Kafka + Prefect

## Objetivo

Generar casos de uso de aula (problema, solución aplicada y resultado) para cada necesidad
NEAE, con el mismo esquema que los ejercicios de SBD:

```text
producer_casos.py → Kafka (casos_uso) → consumer_casos.py → data/casos/casos_simulados.json
       ↑
flujo_prefect.py (lanza el producer, ahora o una vez a la semana)
```

Los casos los inventa **qwen**, que está en el servidor GPU, basándose en los documentos limpios.

## Archivos

| Archivo | Para qué sirve |
|---|---|
| `docker-compose.yml` | Kafka (el mismo que en el Notebook 13) |
| `producer_casos.py` | Pide casos a qwen y los envía a Kafka |
| `consumer_casos.py` | Lee de Kafka, comprueba cada caso y lo guarda en el JSON |
| `flujo_prefect.py` | Flow de Prefect que lanza el producer, con reintentos |
| `../scripts/05_generar_casos.py` | Lo que habla con qwen y comprueba los casos |

Todos los comandos se lanzan **desde esta carpeta** (`casos_uso`) y con el venv del repo activado:
```bash
..\venv\Scripts\activate
```

## 1. Instalar dependencias (solo la primera vez)

```bash
python -m pip install -r ../requirements.txt
```

## 2. Arrancar Kafka

Con Docker Desktop abierto:

```bash
docker compose up -d
```

## 3. Conectar con qwen del servidor

Hay que estar en la red de clase o con WireGuard. Abre una terminal que se queda abierta
(no muestra nada):

```bash
ssh -p 2202 -N -L 11435:localhost:11434 g2@192.168.136.227
```

## 4. Abrir dos terminales

Terminal 1

```bash
python consumer_casos.py
```

Terminal 2

```bash
python producer_casos.py tdah 2
```

El producer le pide a qwen 2 casos de TDAH (unos 30 segundos cada uno) y los envía a Kafka.
El consumer los recibe y los guarda en `data/casos/casos_simulados.json`.
Sin argumentos (`python producer_casos.py`) hace todas las necesidades: unos 150 casos, ~80 min.

## 5. Con Prefect

En lugar del paso 4 (Terminal 2), con el consumer abierto:

```bash
prefect server start
```

y en otra terminal:

```bash
python flujo_prefect.py tdah 2   # una ejecución
python flujo_prefect.py serve    # automático, una vez a la semana
```

Las ejecuciones se ven en http://127.0.0.1:4200.

## 6. Dashboard y datos de prueba en ELK

El dashboard `NEAE · Casos` de Kibana usa el índice `neae-casos-g2`. Los casos se separan por el campo `simulado`:

- `simulado : true` → casos simulados generados con qwen (12).
- `simulado : false` → casos reales enviados desde el formulario (3: dislexia, TEL y altas capacidades).
- `simulado : *` → casos válidos, sin el documento de prueba antiguo (15).

Datos de prueba que hay que tener en cuenta:

- `caso-real-tel-0001` se creó manualmente para probar el flujo formulario → Kafka → consumer → Logstash. Se conserva con `simulado: false` para no reindexar, pero es un caso de demostración y no debe contarse como caso real de aula en las métricas finales.
- El documento `XEf9QKIB1JCJHK4VbYRA` (etapa "2 FP") es una prueba antigua sin campo `simulado`; se excluye con `simulado : *` y no debe borrarse sin avisar.
- El caso de altas capacidades se reenvió corregido después de detectar que mezclaba texto de otro caso. Logstash usa `chunk_id` como `document_id`, así que el documento nuevo sobrescribió al anterior.

Para exportar el dashboard y compartirlo con el resto del equipo:

1. En Kibana, abre **Dashboards → NEAE · Casos**.
2. Usa **Share → Export** o **Stack Management → Saved Objects → Export**.
3. Guarda el NDJSON en `Dashboards_ELK/` (por ejemplo, `Dashboards_ELK/neae-casos-dashboard.ndjson`) y añádelo al repo.

## Problemas habituales

- **`Failed to reach API at http://127.0.0.1:4200`:** falta `prefect server start`.
- **El producer da `Connection refused` o `ConnectError`:** el túnel del paso 3 no está abierto, o no estás en la red de clase ni con WireGuard.
- **`Necesidades que no están en el diccionario`:** el nombre va como en `config/diccionario_necesidades.csv` (`tdah`, `tea`, `discalculia`...).
- **El consumer dice `Unknown topic or partition` al arrancar:** con el `docker-compose.yml` de la raíz, `kafka-init` crea el topic `casos_uso` al hacer `docker compose up -d`. Con el compose de esta carpeta, el topic se crea automáticamente con el primer mensaje del producer.
- **`Caso descartado: demasiado parecido a otro caso`:** es normal. El consumer no guarda casos repetidos.

## Detener todo

```bash
docker compose down
```

`Ctrl+C` en las terminales del consumer, del túnel y de Prefect.
