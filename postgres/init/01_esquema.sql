-- =====================================================================
-- 01_esquema.sql · Base de datos PostgreSQL del pipeline NEAE
-- ---------------------------------------------------------------------
-- Copia estructurada y trazabilidad de los documentos (sección 9 del
-- documento del proyecto). El texto para buscar y los fragmentos con sus
-- vectores viven en Elasticsearch; aquí se guarda el texto COMPLETO de cada
-- documento (copia de seguridad y consultas SQL), sus etiquetas, su estado
-- y las ejecuciones del pipeline.
--
-- Lo ejecuta PostgreSQL automáticamente la primera vez que se crea la base
-- de datos (carpeta postgres/init montada en /docker-entrypoint-initdb.d).
-- Quien escribe en estas tablas: kafka/consumidor_postgres.py
-- =====================================================================

-- ---------------------------------------------------------------- catálogos

-- Quién publica el documento (organismo) y cómo se obtiene
CREATE TABLE fuente (
    id                  integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    nombre              text    NOT NULL UNIQUE,              -- gobierno_vasco, terceros_redes...
    tipo                text    NOT NULL DEFAULT 'fichero'
                                CHECK (tipo IN ('web', 'drive', 'fichero')),
    url_base            text,
    robots_revisado_en  date,                                 -- última revisión de robots.txt (webs)
    activa              boolean NOT NULL DEFAULT true
);

-- Licencia de uso del documento (para citar la fuente correctamente)
CREATE TABLE licencia (
    id      integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    nombre  text NOT NULL UNIQUE,
    url     text
);

-- Necesidad educativa de la que trata (dislexia, TDAH, TEA...)
CREATE TABLE dificultad (
    id      integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    codigo  text NOT NULL UNIQUE,                             -- tipo_necesidad del inventario: tdah
    nombre  text NOT NULL                                     -- nombre completo: Trastorno por déficit...
);

CREATE TABLE etapa_educativa (
    id      integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    nombre  text NOT NULL UNIQUE
);

-- ---------------------------------------------------------------- ejecuciones

-- Una fila por ejecución del flow de Prefect que ha publicado eventos
CREATE TABLE ejecucion (
    id                 bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    prefect_flow_run   text        NOT NULL UNIQUE,           -- nombre del run (o 'manual')
    inicio             timestamptz NOT NULL,                  -- primer evento procesado
    fin                timestamptz,                           -- último evento procesado
    estado             text        NOT NULL DEFAULT 'ok'
                                   CHECK (estado IN ('ok', 'parcial', 'error')),
    docs_nuevos        integer     NOT NULL DEFAULT 0,
    docs_actualizados  integer     NOT NULL DEFAULT 0,
    docs_borrados      integer     NOT NULL DEFAULT 0,
    errores            integer     NOT NULL DEFAULT 0,
    detalle_error      text                                    -- mensaje del primer error
);

-- ---------------------------------------------------------------- documentos

CREATE TABLE documento (
    id              bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    doc_id          char(12)    NOT NULL UNIQUE,              -- identificador del pipeline (hash del archivo)
    fuente_id       integer     NOT NULL REFERENCES fuente (id),
    ejecucion_id    bigint      REFERENCES ejecucion (id),    -- última ejecución que lo tocó
    licencia_id     integer     REFERENCES licencia (id),
    etapa_id        integer     REFERENCES etapa_educativa (id),
    ruta_origen     text        NOT NULL,                     -- ruta del archivo en data/raw
    url             text,                                     -- enlace para citar, si es una web
    titulo          text        NOT NULL,
    tipo_documento  text,                                     -- guia, protocolo, infografia...
    publico         text,                                     -- docente, centro, familias...
    sensible        boolean     NOT NULL DEFAULT false,       -- temas delicados (suicidio, autolesiones...)
    idioma          char(2)     NOT NULL DEFAULT 'es',
    texto           text        NOT NULL,                     -- texto completo, limpio
    n_chunks        integer     NOT NULL CHECK (n_chunks >= 0),
    n_palabras      integer     NOT NULL CHECK (n_palabras >= 0),
    pagina_max      integer,                                  -- nº de páginas que abarca el texto
    checksum        char(64)    NOT NULL,                     -- SHA-256 del texto limpio (detecta cambios)
    estado          text        NOT NULL DEFAULT 'pendiente'
                                CHECK (estado IN ('pendiente', 'procesado', 'borrado')),
    procesado_en    timestamptz,                              -- último procesado completo
    creado_en       timestamptz NOT NULL DEFAULT now(),
    actualizado_en  timestamptz NOT NULL DEFAULT now()
);

-- Un documento puede tratar varias dificultades y una dificultad aparece en muchos documentos
CREATE TABLE documento_dificultad (
    documento_id   bigint  NOT NULL REFERENCES documento (id) ON DELETE CASCADE,
    dificultad_id  integer NOT NULL REFERENCES dificultad (id),
    PRIMARY KEY (documento_id, dificultad_id)
);

-- ---------------------------------------------------------------- índices

CREATE INDEX idx_documento_fuente_estado   ON documento (fuente_id, estado);   -- documentos de una fuente / pendientes
CREATE INDEX idx_documento_estado          ON documento (estado);              -- activos vs borrados
CREATE INDEX idx_documento_checksum        ON documento (checksum);            -- duplicados y cambios
CREATE INDEX idx_documento_ejecucion       ON documento (ejecucion_id);        -- qué tocó cada ejecución
CREATE INDEX idx_doc_dificultad_dificultad ON documento_dificultad (dificultad_id);  -- documentos de una dificultad
CREATE INDEX idx_ejecucion_inicio          ON ejecucion (inicio DESC);         -- últimas ejecuciones
-- Búsqueda de texto completo en español: respaldo si Elasticsearch no está disponible
CREATE INDEX idx_documento_texto_fts       ON documento USING gin (to_tsvector('spanish', texto));

-- ---------------------------------------------------------------- datos iniciales

INSERT INTO etapa_educativa (nombre) VALUES
    ('Infantil'), ('Primaria'), ('Secundaria'), ('Bachillerato'), ('Formación Profesional');

INSERT INTO licencia (nombre) VALUES ('Sin determinar');
