# PostgreSQL con volumen (18/12/2026 11:52)

PostgreSQL 16.15 · Windows · 12 núcleos. Mediana de 5 ejecuciones de `EXPLAIN (ANALYZE, BUFFERS)`, en milisegundos. «Sin índices» quita los secundarios (`idx_*`); las claves primarias y únicas se quedan porque son restricciones. Datos sintéticos con la distribución de los 128 documentos reales y el texto recortado a 1500 caracteres (ver `pruebas/medir_postgres_volumen.py`).

## Guardar un documento (lo que hace el consumidor por cada evento)

| Documentos | Con índices | Sin índices | Tamaño de las tablas |
|---|---|---|---|
| 1.000 | 0.99 ms | 0.73 ms | 7352 kB |
| 10.000 | 1.03 ms | 0.76 ms | 46 MB |
| 100.000 | 1.06 ms | 0.81 ms | 419 MB |

## 1.000 documentos

| Consulta | Sin índices | Con índices | Mejora | Índices que usa |
|---|---|---|---|---|
| 1. Cuánto material activo hay de cada dificultad | 0.68 | 0.67 | 1.0× | — |
| 2. Documentos activos por fuente (organismo) y tipo de documento | 0.47 | 0.82 | 0.6× | — |
| 3. Documentos sensibles (para revisar qué se le muestra al profesorado) | 0.32 | 0.40 | 0.8× | — |
| 4. Últimas ejecuciones del pipeline y qué cambiaron | 0.02 | 0.02 | 0.7× | — |
| 5. Documentos borrados (borrado lógico: se conservan para la trazabilidad) | 0.20 | 0.07 | 2.9× | `idx_documento_estado` |
| 6. Documentos nuevos por semana | 0.45 | 0.52 | 0.9× | — |
| 7. Los documentos más largos (dónde se concentra el contenido: ¿corpus desbalanceado?) | 1.22 | 1.22 | 1.0× | — |
| 8. Búsqueda de texto completo en español (respaldo de Elasticsearch) | 150.35 | 5.16 | 29.1× | `dificultad_pkey`, `idx_documento_texto_fts` |
| 9. Historia de los documentos que han cambiado: qué versión está vigente y desde cuándo | 0.67 | 0.57 | 1.2× | `documento_version_ruta_origen_version_key` |
| 10. Documentos activos por etapa educativa (uno puede contar en varias) | 0.78 | 0.74 | 1.1× | — |
| 11. Documentos activos por licencia (cuántos quedan por revisar) | 0.38 | 0.36 | 1.0× | — |
| C1. Versión vigente de un documento (cada evento) | 0.13 | 0.02 | 6.3× | `idx_version_documento`, `uq_version_vigente` |
| C2. Documento con un checksum (¿ya está?) | 0.16 | 0.02 | 9.6× | `documento_pkey`, `idx_documento_checksum` |
| C3. Documentos que tocó una ejecución | 0.11 | 0.01 | 7.5× | `idx_documento_ejecucion` |
| C4. Documentos de una dificultad | 0.04 | 0.01 | 4.1× | `idx_doc_dificultad_dificultad` |

## 10.000 documentos

| Consulta | Sin índices | Con índices | Mejora | Índices que usa |
|---|---|---|---|---|
| 1. Cuánto material activo hay de cada dificultad | 8.20 | 7.42 | 1.1× | — |
| 2. Documentos activos por fuente (organismo) y tipo de documento | 5.00 | 5.69 | 0.9× | — |
| 3. Documentos sensibles (para revisar qué se le muestra al profesorado) | 4.83 | 4.51 | 1.1× | — |
| 4. Últimas ejecuciones del pipeline y qué cambiaron | 0.06 | 0.01 | 4.6× | `idx_ejecucion_inicio` |
| 5. Documentos borrados (borrado lógico: se conservan para la trazabilidad) | 2.88 | 0.33 | 8.7× | `idx_documento_estado` |
| 6. Documentos nuevos por semana | 5.31 | 4.71 | 1.1× | — |
| 7. Los documentos más largos (dónde se concentra el contenido: ¿corpus desbalanceado?) | 13.31 | 13.38 | 1.0× | — |
| 8. Búsqueda de texto completo en español (respaldo de Elasticsearch) | 818.93 | 45.88 | 17.8× | `dificultad_pkey`, `idx_documento_texto_fts` |
| 9. Historia de los documentos que han cambiado: qué versión está vigente y desde cuándo | 7.91 | 7.15 | 1.1× | `documento_version_ruta_origen_version_key` |
| 10. Documentos activos por etapa educativa (uno puede contar en varias) | 8.55 | 9.08 | 0.9× | — |
| 11. Documentos activos por licencia (cuántos quedan por revisar) | 7.86 | 4.93 | 1.6× | — |
| C1. Versión vigente de un documento (cada evento) | 2.71 | 0.03 | 108.6× | `idx_version_documento`, `uq_version_vigente` |
| C2. Documento con un checksum (¿ya está?) | 2.62 | 0.02 | 124.6× | `documento_pkey`, `idx_documento_checksum` |
| C3. Documentos que tocó una ejecución | 1.06 | 0.02 | 58.7× | `idx_documento_ejecucion` |
| C4. Documentos de una dificultad | 0.34 | 0.02 | 16.2× | `idx_doc_dificultad_dificultad` |

## 100.000 documentos

| Consulta | Sin índices | Con índices | Mejora | Índices que usa |
|---|---|---|---|---|
| 1. Cuánto material activo hay de cada dificultad | 108.76 | 87.61 | 1.2× | `documento_dificultad_pkey` |
| 2. Documentos activos por fuente (organismo) y tipo de documento | 62.66 | 68.38 | 0.9× | — |
| 3. Documentos sensibles (para revisar qué se le muestra al profesorado) | 76.14 | 89.24 | 0.9× | — |
| 4. Últimas ejecuciones del pipeline y qué cambiaron | 0.52 | 0.02 | 32.4× | `idx_ejecucion_inicio` |
| 5. Documentos borrados (borrado lógico: se conservan para la trazabilidad) | 54.02 | 4.96 | 10.9× | `idx_documento_estado` |
| 6. Documentos nuevos por semana | 75.16 | 84.94 | 0.9× | — |
| 7. Los documentos más largos (dónde se concentra el contenido: ¿corpus desbalanceado?) | 237.76 | 237.34 | 1.0× | `dificultad_pkey`, `documento_dificultad_pkey` |
| 8. Búsqueda de texto completo en español (respaldo de Elasticsearch) | 5936.21 | 456.39 | 13.0× | `dificultad_pkey`, `idx_documento_texto_fts` |
| 9. Historia de los documentos que han cambiado: qué versión está vigente y desde cuándo | 164.96 | 160.95 | 1.0× | `documento_version_ruta_origen_version_key` |
| 10. Documentos activos por etapa educativa (uno puede contar en varias) | 121.56 | 123.22 | 1.0× | — |
| 11. Documentos activos por licencia (cuántos quedan por revisar) | 62.26 | 61.97 | 1.0× | — |
| C1. Versión vigente de un documento (cada evento) | 95.33 | 0.03 | 3813.2× | `idx_version_documento`, `uq_version_vigente` |
| C2. Documento con un checksum (¿ya está?) | 50.66 | 0.02 | 2532.8× | `documento_pkey`, `idx_documento_checksum` |
| C3. Documentos que tocó una ejecución | 41.30 | 0.02 | 2429.1× | `idx_documento_ejecucion` |
| C4. Documentos de una dificultad | 3.39 | 0.07 | 45.9× | `idx_doc_dificultad_dificultad` |

## Índices que no usa ninguna consulta

- `idx_doc_etapa_etapa`
- `idx_documento_fuente_estado`
- `idx_documento_licencia`

Generado con `pruebas/medir_postgres_volumen.py`.
