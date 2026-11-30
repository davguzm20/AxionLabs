-- KPB-IMP-001: esquema del CU09 (importacion de transacciones desde Excel/CSV).
--
-- Solo agrega objetos: el codigo anterior sigue funcionando con ella aplicada.
-- Se puede ejecutar mas de una vez sin efectos adicionales.
-- Usa la conexion DIRECTA de Neon (sin "-pooler") y el rol duenio de las tablas:
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/KPB-IMP-001-importacion.sql
--
-- Aplicala ANTES de desplegar el codigo: el ORM lee transactions.external_hash
-- en todas las consultas de transacciones.

-- Fuera de BEGIN: un valor nuevo de enum no se puede usar en la misma transaccion que lo agrega.
ALTER TYPE source_type_enum ADD VALUE IF NOT EXISTS 'IMPORTACION';

BEGIN;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'import_status_enum') THEN
        CREATE TYPE import_status_enum AS ENUM ('PENDING', 'PROCESSING', 'COMPLETED', 'PARTIAL', 'FAILED');
    END IF;
END $$;

-- Huella de idempotencia de cada fila importada (NULL en las transacciones manuales).
ALTER TABLE transactions ADD COLUMN IF NOT EXISTS external_hash VARCHAR(64);

CREATE UNIQUE INDEX IF NOT EXISTS uq_transactions_user_external_hash
    ON transactions (user_id, external_hash)
    WHERE external_hash IS NOT NULL;

CREATE TABLE IF NOT EXISTS import_batches (
    batch_id         UUID               PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id          UUID               NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    filename         VARCHAR(255)       NOT NULL,
    file_hash        VARCHAR(64)        NOT NULL,
    status           import_status_enum NOT NULL DEFAULT 'PENDING',
    total_rows       INTEGER            NOT NULL DEFAULT 0,
    processed_rows   INTEGER            NOT NULL DEFAULT 0,
    created_count    INTEGER            NOT NULL DEFAULT 0,
    duplicated_count INTEGER            NOT NULL DEFAULT 0,
    failed_count     INTEGER            NOT NULL DEFAULT 0,
    fallback_count   INTEGER            NOT NULL DEFAULT 0,
    errors           JSONB              NOT NULL DEFAULT '[]'::jsonb,
    created_at       TIMESTAMPTZ        NOT NULL DEFAULT now(),
    heartbeat_at     TIMESTAMPTZ        NOT NULL DEFAULT now(),
    finished_at      TIMESTAMPTZ
);

-- Una sola importacion activa por usuario.
CREATE UNIQUE INDEX IF NOT EXISTS uq_import_batches_active_user
    ON import_batches (user_id)
    WHERE status IN ('PENDING', 'PROCESSING');

CREATE INDEX IF NOT EXISTS idx_import_batches_user_created
    ON import_batches (user_id, created_at DESC);

-- La app se conecta con el rol kpb_app cuando existe.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kpb_app') THEN
        GRANT SELECT, INSERT, UPDATE ON import_batches TO kpb_app;
    END IF;
END $$;

COMMIT;

-- Reversion (el valor IMPORTACION del enum no se puede quitar):
--   DROP TABLE import_batches;
--   DROP INDEX uq_transactions_user_external_hash;
--   ALTER TABLE transactions DROP COLUMN external_hash;
--   DROP TYPE import_status_enum;
