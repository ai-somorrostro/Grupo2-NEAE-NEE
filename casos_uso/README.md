# Casos de uso NEAE: Kafka + Prefect

Esta carpeta genera casos de aula (problema, solución aplicada y resultado) para cada
necesidad NEAE y los hace llegar a Kibana en tiempo real. Sigue el mismo esquema
productor → Kafka → consumidor que los ejercicios de SBD:

```text
producer_casos.py → Kafka (casos_uso) → consumer_casos.py → data/casos/casos_simulados.json
       ↑
flujo_prefect.py (lanza el producer, ahora o una vez a la semana)
```

Los casos los inventa **qwen**, que está en el servidor GPU, basándose en los documentos
limpios. Cada caso lleva el `chunk_id` del fragmento de la guía del que sale.

En el servidor todo esto se levanta solo con el `docker-compose.yml` de la raíz (servicios
`producer-casos` y `consumer-casos`, ver el [README principal](../README.md)). Los pasos de
abajo son para lanzarlo a mano en un PC.

## Archivos

| Archivo | Para qué sirve |
|---|---|
| `docker-compose.yml` | Un Kafka mínimo para probar en un PC (el de los ejercicios de SBD) |
| `producer_casos.py` | Pide casos a qwen y los envía a Kafka |
| `producer_continuo.py` | Igual, pero sin parar: un caso detrás de otro (tiempo real) |
| `consumer_casos.py` | Lee de Kafka, comprueba cada caso, lo guarda en el JSON y lo manda a Logstash |
| `flujo_prefect.py` | Flow de Prefect que lanza el producer, con reintentos |
| `reenviar_casos_logstash.py` | Manda a Logstash los casos ya guardados en el JSON (si se recrea el índice). Con `--traspasos`, los traspasos del agente |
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

El dashboard `NEAE · Casos` de Kibana usa el índice `neae-casos-g2`. Los casos se separan por
el campo `simulado`:

| Filtro en Kibana | Qué casos salen |
|---|---|
| `simulado : true` | Los casos simulados que genera qwen |
| `simulado : false` | Los casos reales que mandan los docentes desde la página del chatbot |
| `simulado : *` | Todos los casos válidos (deja fuera los documentos de prueba que no tienen ese campo) |

Los casos que recoge el agente del frontend llevan además `origen: agente`, `caso_id` y `destino`.
El panel **Casos de docentes por destino** del dashboard los reparte por `destino`. Cada envío deja
también un documento `traspaso-<caso_id>` (`tipo_documento : traspaso_caso`) con el resultado y los
pasos del agente; no tiene `simulado` ni `etapa`, así que no suma en los paneles de casos. Ver
[`docs/agente_casos.md`](../docs/agente_casos.md).

Logstash usa el `chunk_id` del caso como identificador del documento, así que si un caso se
reenvía corregido sustituye al anterior en vez de duplicarse.

El repo incluye `Dashboards_ELK/neae-casos-consultas.ndjson`, una exportación real de Kibana con las data views `neae-casos-g2` y `neae-consultas-activo`, las búsquedas guardadas `Casos simulados` / `Casos reales` y los dashboards `NEAE · Casos` y `NEAE - Consultas`. Para importarlos en otra instalación de Kibana:

1. Ve a **Stack Management → Saved Objects → Import**.
2. Selecciona `Dashboards_ELK/neae-casos-consultas.ndjson` y marca **Automatically overwrite conflicts** solo si quieres reemplazar una versión anterior.
3. Abre **Dashboards → NEAE · Casos** o **NEAE - Consultas** y ajusta el rango de fechas si tus datos no están entre el 1 y el 31 de diciembre de 2026.

Si se modifica un dashboard en Kibana, se vuelve a exportar con **Share → Export** o
**Stack Management → Saved Objects → Export** y se sustituye el NDJSON del repo.

## 7. Tiempo real: casos sintéticos sin parar

Las webs de las que salen las guías apenas cambian, así que la fuente de datos en tiempo
real son los casos: `producer_continuo.py` pide a qwen casos de uno en uno, sin parar, y
cada caso entra al pipeline en cuanto está hecho.

```text
producer_continuo.py → Kafka (casos_uso) → consumer_casos.py → JSON + Logstash → neae-casos-g2 → Kibana
```

Con Kafka, el túnel a qwen y el consumer abiertos (pasos 2, 3 y 4):

```bash
python producer_continuo.py --minutos 10       # unos 2 casos por minuto durante 10 minutos
python producer_continuo.py --max 5            # para a los 5 casos
python flujo_prefect.py continuo 10            # lo mismo, como flow de Prefect
```

Elige más a menudo las necesidades que tienen menos casos, y la etapa al azar.

Cada caso se guarda con `fecha_hora`, la hora exacta en que llega (el campo `fecha` solo
tiene el día). Así en Kibana cada caso aparece en su minuto y no todos a las 00:00. El filtro
de Logstash ([`elastic/logstash/casos_neae/10-filter_casos.conf`](../elastic/logstash/casos_neae/10-filter_casos.conf))
usa `fecha_hora` como `@timestamp` cuando viene, y el dashboard de abajo la usa como campo
de tiempo.

### Dashboard «NEAE · Casos en tiempo real» en Kibana

Está en `Dashboards_ELK/neae-casos-tiempo-real.ndjson`. Se importa igual que el otro
(**Stack Management → Saved Objects → Import**). Trae:

- la data view `NEAE casos (tiempo real)` sobre `neae-casos-g2`, con `fecha_hora` como tiempo
  (solo salen los casos que han llegado con hora exacta, es decir, los de tiempo real);
- el dashboard, con los últimos 30 minutos y refresco automático cada 10 segundos:
  casos recibidos, necesidades distintas, último caso, casos por minuto, por necesidad,
  por etapa y tabla con los últimos casos.

### Demo completa

1. `docker compose up -d` (Kafka) y el túnel a qwen (paso 3).
2. Terminal 1: `python consumer_casos.py`.
3. Abrir el dashboard de Kibana.
4. Terminal 2: `python producer_continuo.py --minutos 10` y ver cómo van entrando los casos.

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
