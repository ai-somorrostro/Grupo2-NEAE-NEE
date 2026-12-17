# Agente que recoge los casos de aula

El botón «Compartir un caso de aula» abre un chat. El docente cuenta el caso, el agente pregunta lo
que falta y, cuando el docente lo confirma, el caso se envía por el mismo camino que el formulario.

## Flujo

```mermaid
flowchart TD
    M[Mensaje del docente] --> L1[Quitar datos personales: reglas]
    L1 --> X["Extracción (LLM)<br/>datos, valores permitidos, nombres que ve"]
    X --> V{"¿Falta algo?<br/>(Pydantic)"}
    V -->|"sí, menos de 8 preguntas"| P["Pregunta (LLM)<br/>hasta 3 datos relacionados"]
    P --> M
    V -->|sí, ya van 8| C[Corregir a mano, con los huecos marcados]
    C --> V2{¿Completo?}
    V2 -->|no| C
    V -->|no| A
    V2 -->|sí| A[Anonimizado: reglas y nombres detectados]
    A --> R["Resumen y casilla<br/>«Confirmo que el caso es anónimo»"]
    R -->|Corregir| C
    R -->|Enviar| D[Destino: tabla en código]
    D --> E["Envío a Kafka (casos_uso)<br/>2 intentos, mismo caso_id"]
    E -->|falla| F[Error claro y «Reintentar»]
    F --> E
    E --> K[consumer_casos.py → Logstash]
    E -->|bien o mal| T["Registro: traspaso-caso_id<br/>JSONL y Logstash"]
    K --> I[(neae-casos-g2)]
    T --> I
```

## Quién hace qué

| El LLM (`qwen3.5:9b`, temperatura 0) | El código |
|---|---|
| Extrae los datos del mensaje, en un JSON con esquema fijo | Valida con Pydantic y decide qué falta |
| Traduce del euskera y pasa los sinónimos al valor permitido | Comprueba ese valor; si no vale, lo pregunta |
| Redacta la siguiente pregunta | Elige por qué datos se pregunta; si la pregunta no sirve, usa una fija |
| Señala los nombres de personas que ve | Los quita, elige el destino, envía y registra |

No se ponen diagnósticos: la necesidad solo se recoge si el docente la nombra. «Tics» no basta para
guardar Tourette, aunque en el diccionario sean sinónimos para buscar guías: se pregunta.

El esquema que recibe el LLM sale de `Caso`, pero con todo opcional: con los campos obligatorios se
vería forzado a inventar lo que el docente no ha dicho.

## Archivos

| Archivo | Qué tiene |
|---|---|
| `chatbot/caso.py` | `Caso`: los campos y los valores permitidos. También monta el JSON que se envía |
| `chatbot/agente_casos.py` | La conversación: extraer, preguntar, resumen, enviar y traza |
| `chatbot/destinos.py` | La tabla de destinos y las palabras de riesgo |
| `chatbot/envio_casos.py` | Envío a Kafka y registro del traspaso |
| `chatbot/anonimizar.py` | Quita los datos personales |
| `fronted/dialogo_casos.py` | La ventana |

## Destinos

Son etiquetas para filtrar en Kibana: todos los casos van al mismo topic y **nadie recibe un aviso**.

| `destino` | Cuándo |
|---|---|
| `revision_prioritaria` | Hay alguna palabra de riesgo (autolesión, suicidio, maltrato, abuso, acoso, violencia, TCA…), sea cual sea la necesidad |
| `bienestar_y_conducta` | Salud mental, regulación emocional, conducta, enfermedad crónica |
| `sensorial_y_motora` | Discapacidad auditiva, visual o motora, sordoceguera |
| `aprendizaje_y_lenguaje` | Dislexia, discalculia, disortografía, DEA, DGA, CIL, TEL, dispraxia |
| `neurodesarrollo` | TDAH, TEA, Tourette, discapacidad intelectual |
| `general` | Altas capacidades, PAS, general |

Ante la duda el caso es prioritario: «no hay autolesiones» también salta. En esos casos la ventana
avisa de que no es un canal de urgencias y de que hay que seguir el protocolo del centro.

## Qué se guarda

**El caso** es el JSON del formulario con tres diferencias: `origen` vale `agente`, y se añaden
`caso_id` (uno por caso, no cambia al reintentar) y `destino`.

**El traspaso** es otro documento del mismo índice, con `_id` `traspaso-<caso_id>`. Va directo a
Logstash, sin Kafka, para que también consten los envíos fallidos. Lleva `fecha_traspaso`, `destino`,
`envio_estado` (`enviado` o `error`), `envio_error`, `envio_intentos`, `preguntas`, `caso` (los datos
anonimizados) y `traza` (los pasos del agente). `enviado` significa que Kafka lo ha recibido; el
consumidor aún puede descartarlo, por ejemplo si se parece demasiado a otro.

En Kibana: `tipo_documento : traspaso_caso`, y `envio_estado : error` para los fallidos. Hay una copia
en `data/casos/traspasos.jsonl` (fuera de git). Si Logstash no respondía, se reenvían con
`python casos_uso/reenviar_casos_logstash.py --traspasos`.

## Límites de la anonimización

Los nombres se buscan con reglas, con una lista de nombres frecuentes y con los que señala el LLM.
Se puede escapar un nombre poco común escrito sin pista («Zuhaitz se bloquea») si el LLM no lo ve o
si se escribe directamente en «Corregir», donde no interviene el LLM. Tampoco se detectan las
referencias indirectas. Por eso el resumen se enseña ya anonimizado y hay que confirmarlo.

## Pruebas

```bash
pytest pruebas/test_agente_casos.py -q        # con un LLM falso: sin Ollama, Kafka ni Logstash
python -m pruebas.probar_agente_casos         # 10 mensajes de ejemplo con el modelo de verdad
```
