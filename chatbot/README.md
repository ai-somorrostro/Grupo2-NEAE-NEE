# Chatbot: el RAG agéntico

Este paquete responde las dudas de los docentes con las guías NEAE/NEE: busca los
fragmentos que sirven, decide si hay respuesta fiable y pide al LLM que la redacte citando
las fuentes. Lo usan el frontend de Streamlit ([`fronted/app.py`](../fronted/app.py)) y el
endpoint `POST /preguntar` de la API ([`api/asistente_api.py`](../api/asistente_api.py)).

Todo corre en local: `qwen3.5:9b` en Ollama, y el embedding y el reranker en la GPU (dentro
de la API). Por qué estos modelos: [`docs/benchmarks.md`](../docs/benchmarks.md). Cómo se
ejecutan: [`docs/estrategia_inferencia.md`](../docs/estrategia_inferencia.md). Diseño y
evaluación: [`docs/memoria_mia.md`](../docs/memoria_mia.md).

## Cómo responde una pregunta

```
Pregunta del docente (+ historial y necesidad elegida, opcionales)
   │
   ▼
asistente.responder()
   │  1. Si es de seguimiento («¿y en secundaria?»), el LLM la reescribe completa
   ▼
agente.buscar()                                   ── traza: herramienta, argumentos, resultado, ms
   │  2. Búsqueda inicial con la pregunta tal cual (kNN + reranker, vía API)
   │  3. El LLM elige herramientas, como mucho 4 pasos y 3 por paso:
   │       buscar_semantica · buscar_palabras_clave · contar_documentos · comparar_periodos
   │       (con filtros por necesidad, tipo de documento, fuente y fecha)
   ▼
agente.decidir()
   │  4. ¿Hay respuesta fiable? Sí si la inicial pasa el umbral del reranker (0,95)
   │     o si al menos dos búsquedas del agente lo pasan
   ▼
generador.generar_respuesta()
   │  5. El LLM redacta SOLO con los fragmentos [1]..[5], los conteos [datos]
   │     y los filtros aplicados; si no hay nada fiable → "No encuentro esa información…"
   ▼
Respuesta + fuentes + notas del reranker + traza del agente + tiempos
   │  6. La consulta, sin datos personales, se registra en Logstash → Kibana
```

## Módulos

| Módulo | Responsabilidad |
|---|---|
| [`asistente.py`](asistente.py) | Punto de entrada: `responder()` une todas las piezas y devuelve un diccionario. `precargar()` calienta los modelos al arrancar |
| [`agente.py`](agente.py) | El agente: definición de las herramientas, instrucciones, bucle con límite de pasos, validación de argumentos, traza y `decidir()` |
| [`cliente_api.py`](cliente_api.py) | Habla con la API (`/buscar`, `/estadisticas`, `/evolucion`, `/salud`) con la `X-API-Key` |
| [`contexto.py`](contexto.py) | Instrucciones fijas del redactor (`SISTEMA`), fragmentos numerados para citar y el mensaje final |
| [`generador.py`](generador.py) | Llamadas a Ollama: redactar, reescribir preguntas de seguimiento y reformular |
| [`config.py`](config.py) | Todos los ajustes en un sitio (modelos, umbrales, límites, URL de la API) |
| [`anonimizar.py`](anonimizar.py) | Quita nombres, emails, DNI, teléfonos… antes de guardar la consulta |
| [`registro_elastic.py`](registro_elastic.py) | Envía la consulta anonimizada a Logstash en un hilo aparte (si falla, el chat sigue) |
| [`modelos.py`](modelos.py), [`buscador.py`](buscador.py), [`reranker.py`](reranker.py) | Búsqueda **local de respaldo** sin Elasticsearch (BM25 + embeddings + reranker sobre `data/clean/chunks_limpios.json`). Solo se usa si la API falla y `USAR_FALLBACK_LOCAL` está activo |

Cada pieza se puede cambiar sin tocar las demás: el frontend solo conoce `responder()`, el
agente recibe un "motor" de búsqueda (la API por HTTP en el chatbot, el buscador directo dentro
de la API) y el LLM se elige en `config.py`.

## Lo que devuelve `responder()`

| Campo | Qué es |
|---|---|
| `respuesta` | Texto con citas `[n]` a los fragmentos y `[datos]` a los conteos |
| `abstencion` | `True` si no había nada fiable y se responde "No encuentro esa información…" |
| `fragmentos` | Los fragmentos usados: documento, sección, texto y nota del reranker |
| `mejor_nota_reranker`, `umbral` | Por qué se respondió o no |
| `busquedas`, `estadisticas` | Las consultas que se lanzaron y los conteos que pidió el agente |
| `traza` | Cada herramienta usada: paso, argumentos, resumen, error y milisegundos |
| `tiempos` | Segundos del agente y del LLM |

El frontend enseña todo esto al docente (fuentes, notas y "cómo lo he buscado"); es la parte
de explicabilidad del sistema.

## Configuración

Ajustes en [`config.py`](config.py). Lo que cambia entre máquinas va en el `.env` de la raíz:

| Variable | Por defecto | Para qué |
|---|---|---|
| `API_URL`, `API_CLAVE` | `http://localhost:8000`, vacía | La API de búsqueda y su clave |
| `AGENTE` | `1` | `0` = búsqueda fija sin agente (para comparar) |
| `USAR_FALLBACK_LOCAL` | `0` | Buscar en local si la API no responde |
| `REGISTRO_ELASTIC`, `LOGSTASH_URL` | `0` | Guardar las consultas en ELK |
| `OLLAMA_HOST` | `http://localhost:11434` | Dónde está Ollama (lo lee la librería `ollama`) |

Valores fijos importantes: umbral del reranker **0,95** (`UMBRAL_RESPONDER`), 30 candidatos,
5 fragmentos para el LLM, máximo 4 pasos del agente, contexto de 8.192 tokens y temperatura 0.

## Cómo se usa

Necesita la API en marcha (`api/`, ver [`api/README.md`](../api/README.md)) y Ollama
con `qwen3.5:9b`.

```bash
# Interfaz para el docente
streamlit run fronted/app.py

# Desde Python
python -c "from chatbot.asistente import responder; print(responder('¿Cómo adapto un examen para un alumno con dislexia?')['respuesta'])"
```

## Pruebas

| Comando | Qué comprueba |
|---|---|
| `pytest pruebas/test_agente.py -q` | El agente con un LLM y un buscador falsos: herramientas, filtros, fechas, límites, errores, traza y anonimización (sin GPU) |
| `python -m pruebas.evaluar_chatbot agente` | 48 preguntas de principio a fin: decide bien cuándo responder, hechos clave, documento correcto, citas y tiempo |
| `python -m pruebas.evidencias_api --logs neae-api` | Una pregunta por herramienta contra `POST /preguntar`, con la traza y los logs de la API |
| `python -m pruebas.pruebas_seguridad_sesgo` | Inyección de instrucciones y sesgo de género con preguntas contrafactuales |
| `python -m pruebas.calibrar_umbral` | Recalcula el umbral del reranker con preguntas reales |

Los resultados están en [`pruebas/resultados/`](../pruebas/resultados/): el chatbot acierta
el 98 % de las decisiones de responder o abstenerse, y las 9 consultas de evidencias hacen lo
esperado.
