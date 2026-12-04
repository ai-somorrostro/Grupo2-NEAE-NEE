Los archivos `.sql` de esta carpeta los ejecuta PostgreSQL **solo la primera vez** que crea la
base de datos (cuando el volumen `pgdata` está vacío), en orden alfabético.

Si cambias un `.sql` y quieres que se vuelva a aplicar: `docker compose down -v` y
`docker compose up -d` (esto borra los datos de PostgreSQL).
