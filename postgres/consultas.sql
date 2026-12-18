-- =====================================================================
-- consultas.sql · Consultas útiles sobre la base de datos NEAE
-- Ejecutarlas en Adminer (http://localhost:8081 → "Comando SQL") o con psql.
-- Para ver que usan los índices: anteponer EXPLAIN ANALYZE.
-- =====================================================================

-- 1. Cuánto material activo hay de cada dificultad
SELECT d.nombre AS dificultad, count(*) AS documentos, sum(doc.n_chunks) AS chunks
FROM documento doc
JOIN documento_dificultad dd ON dd.documento_id = doc.id
JOIN dificultad d            ON d.id = dd.dificultad_id
WHERE doc.estado = 'procesado'
GROUP BY d.nombre
ORDER BY documentos DESC;

-- 2. Documentos activos por fuente (organismo) y tipo de documento
SELECT f.nombre AS fuente, doc.tipo_documento, count(*) AS documentos
FROM documento doc
JOIN fuente f ON f.id = doc.fuente_id
WHERE doc.estado = 'procesado'
GROUP BY f.nombre, doc.tipo_documento
ORDER BY f.nombre, documentos DESC;

-- 3. Documentos sensibles (para revisar qué se le muestra al profesorado)
SELECT doc.titulo, d.nombre AS dificultad, doc.n_chunks
FROM documento doc
JOIN documento_dificultad dd ON dd.documento_id = doc.id
JOIN dificultad d            ON d.id = dd.dificultad_id
WHERE doc.sensible AND doc.estado = 'procesado'
ORDER BY d.nombre, doc.titulo;

-- 4. Últimas ejecuciones del pipeline y qué cambiaron
SELECT prefect_flow_run, inicio, fin - inicio AS duracion, estado,
       docs_nuevos, docs_actualizados, docs_borrados, errores
FROM ejecucion
ORDER BY inicio DESC
LIMIT 10;

-- 5. Documentos borrados (borrado lógico: se conservan para la trazabilidad)
SELECT doc.titulo, doc.ruta_origen, doc.actualizado_en AS borrado_en, e.prefect_flow_run
FROM documento doc
LEFT JOIN ejecucion e ON e.id = doc.ejecucion_id
WHERE doc.estado = 'borrado'
ORDER BY doc.actualizado_en DESC;

-- 6. Documentos nuevos por semana
SELECT date_trunc('week', creado_en) AS semana, count(*) AS documentos
FROM documento
GROUP BY 1
ORDER BY 1;

-- 7. Los documentos más largos (dónde se concentra el contenido: ¿corpus desbalanceado?)
SELECT doc.titulo, d.nombre AS dificultad, doc.n_chunks, doc.n_palabras,
       round(100.0 * doc.n_chunks / sum(doc.n_chunks) OVER (), 1) AS pct_chunks
FROM documento doc
JOIN documento_dificultad dd ON dd.documento_id = doc.id
JOIN dificultad d            ON d.id = dd.dificultad_id
WHERE doc.estado = 'procesado'
ORDER BY doc.n_chunks DESC
LIMIT 10;

-- 8. Búsqueda de texto completo en español (respaldo de Elasticsearch)
SELECT doc.titulo, d.nombre AS dificultad,
       ts_rank(to_tsvector('spanish', doc.texto), q) AS relevancia
FROM documento doc
JOIN documento_dificultad dd ON dd.documento_id = doc.id
JOIN dificultad d            ON d.id = dd.dificultad_id,
     plainto_tsquery('spanish', 'adaptación de exámenes') AS q
WHERE doc.estado = 'procesado'
  AND to_tsvector('spanish', doc.texto) @@ q
ORDER BY relevancia DESC
LIMIT 10;

-- 9. Historia de los documentos que han cambiado: qué versión está vigente y desde cuándo
SELECT ruta_origen, version, vigente_desde, vigente_hasta, length(texto) AS caracteres
FROM documento_version
WHERE ruta_origen IN (SELECT ruta_origen FROM documento_version WHERE version > 1)
ORDER BY ruta_origen, version;

-- 10. Documentos activos por etapa educativa (uno puede contar en varias)
SELECT COALESCE(e.nombre, 'Sin determinar') AS etapa, count(*) AS documentos
FROM documento doc
LEFT JOIN documento_etapa de ON de.documento_id = doc.id
LEFT JOIN etapa_educativa e  ON e.id = de.etapa_id
WHERE doc.estado = 'procesado'
GROUP BY e.nombre
ORDER BY documentos DESC;

-- 11. Documentos activos por licencia (cuántos quedan por revisar)
SELECT l.nombre AS licencia, l.url, count(*) AS documentos
FROM documento doc
JOIN licencia l ON l.id = doc.licencia_id
WHERE doc.estado = 'procesado'
GROUP BY l.nombre, l.url
ORDER BY documentos DESC;
