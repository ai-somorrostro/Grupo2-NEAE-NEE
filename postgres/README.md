# PostgreSQL

PostgreSQL guarda una copia estructurada de cada documento del corpus: el texto completo, sus
etiquetas, su estado y las ejecuciones del pipeline que lo crearon o cambiaron. Los fragmentos
con sus vectores, que son los que se usan para buscar, están en Elasticsearch; PostgreSQL sirve
para la trazabilidad y para consultas SQL sobre el corpus.

Quien escribe en estas tablas es [`kafka/consumidor_postgres.py`](../kafka/consumidor_postgres.py),
a partir de los eventos del topic `neae.eventos` (ver [`kafka/README.md`](../kafka/README.md)).
El diseño completo y sus decisiones están en
[`docs/diseno_postgresql.md`](../docs/diseno_postgresql.md).

## Archivos

| Archivo | Qué es |
|---|---|
| [`init/01_esquema.sql`](init/01_esquema.sql) | Crea las tablas: `fuente`, `licencia`, `dificultad`, `etapa_educativa`, `ejecucion`, `documento` y `documento_dificultad` |
| [`init/02_versiones_y_catalogos.sql`](init/02_versiones_y_catalogos.sql) | Añade `documento_version` y `documento_etapa`, y deja sin determinar las licencias que falten. Sirve también para migrar una base que ya existe |
| [`consultas.sql`](consultas.sql) | Consultas de seguimiento: material por dificultad y por fuente, documentos sensibles, últimas ejecuciones, borrados, nuevos por semana, documentos más largos, búsqueda de texto completo, historia de versiones, etapas y licencias |

## Cómo se crea la base de datos

El servicio `postgres` del [`docker-compose.yml`](../docker-compose.yml) monta la carpeta
`init/` en `/docker-entrypoint-initdb.d`. PostgreSQL ejecuta esos `.sql`, en orden alfabético,
**solo la primera vez**, cuando el volumen `pgdata` está vacío. Después los datos se conservan
aunque se pare el contenedor con `docker compose down`.

### Actualizar una base que ya tiene datos

`init/` no se vuelve a ejecutar, así que los cambios de esquema se lanzan a mano. El `02` conserva
los datos, va en una transacción y se puede repetir. Primero, una copia de seguridad:

```bash
docker exec neae_postgres sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > ~/neae_antes.sql
docker exec -i neae_postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  < postgres/init/02_versiones_y_catalogos.sql
```

Para empezar de cero, `docker compose down -v` borra el volumen y, con él, **todos los datos de
PostgreSQL y de Kafka**.

## Cómo consultarla

- Con **Adminer** en `http://localhost:8081` (sistema PostgreSQL, servidor `postgres`, y el
  usuario, la contraseña y la base de datos del `.env`). Las consultas de `consultas.sql` se
  pegan en «Comando SQL».
- Con `psql` dentro del contenedor:

```bash
docker exec -it neae_postgres psql -U neae -d neae
```
