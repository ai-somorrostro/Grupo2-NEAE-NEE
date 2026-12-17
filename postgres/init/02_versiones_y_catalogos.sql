-- =====================================================================
-- 02_versiones_y_catalogos.sql · Versiones de los documentos, etapas y licencias
-- ---------------------------------------------------------------------
-- Sirve para dos cosas:
--   - base nueva: PostgreSQL lo ejecuta solo, después de 01_esquema.sql
--   - base que ya existe (migración): hay que lanzarlo a mano, porque init/ solo se ejecuta con
--     el volumen vacío. Conserva los datos y se puede repetir sin estropear nada:
--       docker exec -i neae_postgres sh -c \
--         'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
--         < postgres/init/02_versiones_y_catalogos.sql
-- Va en una transacción: si algo falla, la base se queda como estaba.
-- =====================================================================
BEGIN;

-- ------------------------------------------------------------ versiones
-- doc_id cambia cuando cambia el archivo, así que no sirve para seguir un documento en el tiempo.
-- Lo que se mantiene es la ruta de origen: cada versión es un número dentro de su ruta.
CREATE TABLE IF NOT EXISTS documento_version (
    id             bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ruta_origen    text        NOT NULL,
    version        integer     NOT NULL CHECK (version >= 1),
    documento_id   bigint      NOT NULL REFERENCES documento (id),
    ejecucion_id   bigint      REFERENCES ejecucion (id),     -- ejecución que la creó
    titulo         text        NOT NULL,
    url            text,
    texto          text        NOT NULL,
    vigente_desde  timestamptz NOT NULL DEFAULT now(),
    vigente_hasta  timestamptz,                               -- NULL = es la versión vigente
    UNIQUE (ruta_origen, version),
    CHECK (vigente_hasta >= vigente_desde)
);
-- La base garantiza que un documento no tiene dos versiones vigentes a la vez
CREATE UNIQUE INDEX IF NOT EXISTS uq_version_vigente
    ON documento_version (ruta_origen) WHERE vigente_hasta IS NULL;
CREATE INDEX IF NOT EXISTS idx_version_documento ON documento_version (documento_id);

-- Los documentos que ya estaban son la versión 1 (los borrados, ya cerrada)
INSERT INTO documento_version (ruta_origen, version, documento_id, ejecucion_id, titulo, url, texto,
                               vigente_desde, vigente_hasta)
SELECT d.ruta_origen,
       row_number() OVER (PARTITION BY d.ruta_origen ORDER BY d.estado <> 'borrado', d.creado_en, d.id),
       d.id, d.ejecucion_id, d.titulo, d.url, d.texto, d.creado_en,
       CASE WHEN d.estado = 'borrado' THEN d.actualizado_en END
FROM documento d
WHERE NOT EXISTS (SELECT 1 FROM documento_version v
                  WHERE v.documento_id = d.id OR v.ruta_origen = d.ruta_origen);

-- ------------------------------------------------------------ etapas
-- Un documento puede servir para varias etapas: la relación pasa a ser N:M, como las dificultades.
-- Sin filas en esta tabla = etapa sin determinar.
CREATE TABLE IF NOT EXISTS documento_etapa (
    documento_id  bigint  NOT NULL REFERENCES documento (id) ON DELETE CASCADE,
    etapa_id      integer NOT NULL REFERENCES etapa_educativa (id),
    PRIMARY KEY (documento_id, etapa_id)
);
CREATE INDEX IF NOT EXISTS idx_doc_etapa_etapa ON documento_etapa (etapa_id);
-- La columna antigua nunca se llegó a rellenar
ALTER TABLE documento DROP COLUMN IF EXISTS etapa_id;

-- ------------------------------------------------------------ licencias
INSERT INTO licencia (nombre) VALUES ('Sin determinar') ON CONFLICT (nombre) DO NOTHING;
UPDATE documento SET licencia_id = (SELECT id FROM licencia WHERE nombre = 'Sin determinar')
WHERE licencia_id IS NULL;
CREATE INDEX IF NOT EXISTS idx_documento_licencia ON documento (licencia_id);

COMMIT;
