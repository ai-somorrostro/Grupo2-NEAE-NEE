# Diseño de la base de datos PostgreSQL · Preparación de datos NEAE

Reto 1 · DataMind

## Objetivo

PostgreSQL guarda la copia estructurada de cada documento del corpus NEAE: su texto completo y limpio, sus etiquetas, su estado y la ejecución del pipeline que lo procesó. Hoy contiene 128 documentos activos.

Cada almacén del proyecto cumple un papel distinto:

| Almacén | Qué guarda | Para qué |
| --- | --- | --- |
| `data/clean/chunks_limpios.json` | Los chunks limpios (2.863) | Entrada de los embeddings; se versiona en Git |
| Elasticsearch (`neae-chunks`) | Cada chunk con su vector de 1024 dimensiones (`pplx-embed-context-v1-0.6b`) | Búsqueda semántica del chatbot (RAG) |
| PostgreSQL | Un registro por documento, con su texto completo | Trazabilidad, auditoría, consultas SQL y respaldo de búsqueda |

PostgreSQL responde preguntas que Elasticsearch no está pensado para responder: qué documentos entraron o se retiraron en cada ejecución, cuánto material hay de cada necesidad o qué documentos están marcados como sensibles.

## Modelo de datos

```mermaid
erDiagram
    fuente ||--o{ documento : "fuente_id"
    licencia |o--o{ documento : "licencia_id"
    documento ||--o{ documento_etapa : "documento_id"
    etapa_educativa ||--o{ documento_etapa : "etapa_id"
    documento ||--o{ documento_version : "documento_id"
    ejecucion |o--o{ documento_version : "ejecucion_id"
    ejecucion |o--o{ documento : "ejecucion_id"
    documento ||--o{ documento_dificultad : "documento_id"
    dificultad ||--o{ documento_dificultad : "dificultad_id"

    fuente {
        int id PK
        text nombre UK
        text tipo "web / drive / fichero"
        text url_base
    }
    licencia {
        int id PK
        text nombre
        text url
    }
    etapa_educativa {
        int id PK
        text nombre
    }
    dificultad {
        int id PK
        text codigo UK
        text nombre
    }
    ejecucion {
        int id PK
        text prefect_flow_run UK
        timestamptz inicio
        timestamptz fin
        text estado "ok / parcial / error"
        int docs_nuevos
        int docs_actualizados
        int docs_borrados
    }
    documento {
        int id PK
        char12 doc_id UK
        int fuente_id FK
        int ejecucion_id FK
        int licencia_id FK
        text titulo
        text url
        text texto
        char64 checksum
        text estado "pendiente / procesado / borrado"
        int n_chunks
        boolean sensible
    }
    documento_dificultad {
        int documento_id PK, FK
        int dificultad_id PK, FK
    }
    documento_etapa {
        int documento_id PK, FK
        int etapa_id PK, FK
    }
    documento_version {
        int id PK
        text ruta_origen UK
        int version UK
        int documento_id FK
        int ejecucion_id FK
        text titulo
        text texto
        timestamptz vigente_desde
        timestamptz vigente_hasta "NULL = vigente"
    }
```

Nueve tablas. `documento` es la central: guarda una fila por documento del corpus, identificada por `doc_id` (los 12 primeros caracteres del hash SHA-256 del archivo), con su texto limpio, título, URL y `checksum` para detectar cambios. Las tablas de catálogo (`fuente`, `licencia`, `etapa_educativa`, `dificultad`) evitan repetir texto y fijan los valores válidos. `ejecucion` registra cada pasada del flujo de Prefect, así se sabe qué ejecución creó o actualizó cada documento. Como un documento puede tratar varias necesidades (TDAH y altas capacidades, por ejemplo), la relación con `dificultad` es N:M y se resuelve con `documento_dificultad`, cuya clave primaria es el par de ids y que se borra en cascada con el documento. Con las etapas pasa lo mismo (`documento_etapa`). `documento_version` guarda la historia de cada documento.

## Decisiones de diseño

| Decisión | Cómo se aplica | Por qué |
| --- | --- | --- |
| Dos identificadores por documento | `id` interno (IDENTITY) para las claves foráneas; `doc_id` único de 12 caracteres para hablar con el pipeline | `doc_id` es el hash del archivo: une PostgreSQL con los chunks, Elasticsearch y Kafka sin depender del orden de inserción |
| Integridad en la base, no solo en el código | Claves foráneas, `NOT NULL`, `UNIQUE` y `CHECK` en estados, tipos y contadores (`n_chunks >= 0`) | Un error del consumidor no puede dejar filas huérfanas ni estados inventados |
| Escritura idempotente | `INSERT … ON CONFLICT (doc_id) DO UPDATE … WHERE checksum IS DISTINCT FROM EXCLUDED.checksum` | Procesar dos veces el mismo evento no cambia nada; solo se reescribe un documento si su contenido ha cambiado |
| `checksum` SHA-256 | Calculado sobre todo lo que se guarda (texto, título, URL, ruta, etiquetas, etapas y licencia) con el mismo código en el productor y el consumidor (`kafka/documentos.py`) | Cualquier cambio llega a la base, también corregir una etiqueta o marcar un documento como sensible |
| Versiones unidas por la ruta | `documento_version`, con un índice único parcial sobre `ruta_origen` donde `vigente_hasta IS NULL` | El `doc_id` cambia con el archivo; la ruta no. La base garantiza una sola versión vigente aunque falle el código |
| Solo el contenido crea versión | Se comparan título, URL y texto con la versión vigente | Corregir una etiqueta no es una versión nueva del documento |
| Histórico solo en PostgreSQL | Elasticsearch contiene únicamente los chunks del dataset actual | El RAG no puede recuperar una versión obsoleta, porque no está en el índice |
| Varios consumidores sin esperas | Las filas compartidas (ejecución, fuente, licencia, dificultad) se leen y solo se crean o modifican si hace falta; los contadores de la ejecución se suman al final | Una fila que modifican todos queda bloqueada hasta el final de cada transacción y pone a los consumidores en fila. Con el cambio, tres consumidores guardan el corpus en la mitad de tiempo (`pruebas/resultados/consumidores_paralelo.md`) |
| Etapas N:M | `documento_etapa`, sin filas si no se ha determinado | Muchas guías sirven para varias etapas |
| Etapas y licencias revisadas por una persona | `config/catalogo_documentos.csv`, con `revisado_por` obligatorio | Que un texto nombre Primaria no significa que sea para Primaria, y una licencia no se puede suponer |
| Borrado lógico | Un documento retirado pasa a `estado = 'borrado'`; la fila se conserva | Se puede auditar qué se retiró y en qué ejecución |
| Relación N:M con las necesidades | Tabla `documento_dificultad` con clave compuesta y `ON DELETE CASCADE` | Un documento puede tratar varias necesidades y cada necesidad aparece en muchos documentos |
| Fechas con zona horaria | `timestamptz` en todas las marcas de tiempo | El clúster y los PC trabajan en zonas distintas; el orden de los eventos no se descuadra |
| Índices según las consultas | B-tree en `estado`, `fuente_id`, `checksum`, `ejecucion_id` y `dificultad_id`; GIN sobre `to_tsvector('spanish', texto)` | Cada índice sirve a una consulta de seguimiento; el GIN permite buscar por palabras en castellano si Elasticsearch no está disponible |

## Cómo se llena

Solo escribe en la base `kafka/consumidor_postgres.py`; el pipeline no toca PostgreSQL directamente. Así, si la base está caída, el pipeline termina igual y los cambios esperan en Kafka.

1. Al final de cada ejecución de Prefect, el productor compara el dataset limpio con la última publicación (`estado_kafka.json`) y publica en el topic `neae.eventos` un evento por documento: `nuevo`, `modificado` o `borrado`.
2. Cada evento lleva solo identificadores: `doc_id`, `checksum`, el nombre de la ejecución y la fecha. La clave del mensaje es el `doc_id`, de modo que los eventos de un mismo documento llegan en orden.
3. El consumidor (grupo `neae-postgres`) lee el evento, toma el documento de `chunks_limpios.json` y lo guarda en una sola transacción: fuente, licencia, documento, necesidades, etapas, versión y contadores de la ejecución.
4. Solo después confirma el mensaje a Kafka (commit manual del offset). Si el consumidor se cae a mitad, el evento se vuelve a leer, y la escritura idempotente evita duplicados.
5. Un evento que no se puede procesar (JSON inválido, documento que no está en el dataset o con otra versión, dato que PostgreSQL rechaza) va al topic `neae.errores` con el motivo, la ejecución pasa a estado `parcial` y el consumidor sigue con el siguiente. Corregida la causa, `kafka/reprocesar_errores.py` lo vuelve a publicar.

Si PostgreSQL no responde, el consumidor reintenta la conexión con espera exponencial antes de rendirse, sin perder mensajes.

Kafka guarda los mensajes en un volumen, así que sobreviven a un reinicio. Si aun así se perdiera un evento ya publicado, `kafka/verificar_postgres.py` compara el dataset con la base y publica lo que falte.

### Versiones

| Qué cambia | Qué pasa en `documento` | Qué pasa en `documento_version` |
| --- | --- | --- |
| El archivo (otro `doc_id`, misma ruta) | La fila antigua queda `borrado` y entra una nueva | Se cierra la versión vigente y se abre la siguiente |
| Solo el texto limpio, el título o la URL | Se actualiza la fila | Igual: se conserva el texto anterior |
| Etiquetas, etapas o licencia | Se actualiza la fila | Nada |
| Se retira el documento | `estado = 'borrado'` | Se cierra la versión vigente |

El borrado del archivo antiguo y la llegada del nuevo son dos eventos de particiones distintas y pueden llegar en cualquier orden; el resultado es el mismo.

Limitación: si se cambia el nombre o la carpeta de un archivo, su historia empieza de nuevo en la ruta nueva.

## Consultas de seguimiento

El archivo `postgres/consultas.sql` reúne once consultas; estas son las que justifican el diseño.

| Pregunta | Tablas e índice que usa |
| --- | --- |
| Cuánto material activo hay de cada necesidad | `documento` + `documento_dificultad` + `dificultad`; índice por `dificultad_id` |
| Qué cambió en las últimas ejecuciones | `ejecucion`, ordenada por `inicio DESC` |
| Qué documentos se retiraron y cuándo | `documento` con `estado = 'borrado'` + `ejecucion` |
| Qué documentos sensibles se muestran al profesorado | `documento.sensible` + necesidad |
| Dónde se concentra el contenido (corpus desbalanceado) | `n_chunks` con una función de ventana sobre el total |
| Cómo ha cambiado un documento | `documento_version` por `ruta_origen` |
| Qué etapas están cubiertas y qué licencias faltan por revisar | `documento_etapa` y `licencia` |
| Buscar por palabras si Elasticsearch no responde | Índice GIN `to_tsvector('spanish', texto)` |

Ejemplo, documentos retirados con la ejecución que los retiró:

```sql
SELECT doc.titulo, doc.actualizado_en AS borrado_en, e.prefect_flow_run
FROM documento doc
LEFT JOIN ejecucion e ON e.id = doc.ejecucion_id
WHERE doc.estado = 'borrado'
ORDER BY doc.actualizado_en DESC;
```

## Despliegue, seguridad y operación

- **Despliegue:** PostgreSQL 16 en Docker, en el mismo `docker-compose.yml` que Kafka. Adminer (puerto 8081) sirve para consultar la base desde el navegador.
- **Inicialización:** los `.sql` de `postgres/init/` se montan en `/docker-entrypoint-initdb.d` y crean las tablas, los índices y los datos iniciales (5 etapas educativas y la licencia «Sin determinar»). Solo se ejecutan cuando el volumen está vacío; una base existente se migra lanzando a mano `02_versiones_y_catalogos.sql`, que conserva los datos (ver `postgres/README.md`).
- **Persistencia:** los datos viven en el volumen `pgdata`, y los mensajes de Kafka en el suyo; `docker compose down` los conserva y solo `down -v` los borra.
- **Credenciales:** usuario, contraseña y base de datos se leen del `.env`, que no se sube al repositorio. El `.env.example` versionado lleva la contraseña vacía.
- **Datos personales:** la base guarda documentos públicos de orientación, no datos de alumnos. El campo `sensible` marca los temas delicados (suicidio, autolesiones) para revisar qué se le muestra al profesorado.

Queda abierto decidir si el documento de TDAH en FP, que describe casos reales con edad, familia y medicación, se marca como sensible o se excluyen esos fragmentos.
