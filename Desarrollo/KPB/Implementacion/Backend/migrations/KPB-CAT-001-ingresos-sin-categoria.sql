-- KPB-CAT-001: permitir que los ingresos no tengan categoria.
--
-- La aplicacion conserva todas las categorias historicas. La restriccion CHECK
-- se instala NOT VALID para no bloquear la migracion por filas antiguas; sigue
-- aplicandose a las filas nuevas y modificadas.

BEGIN;

ALTER TABLE transactions ALTER COLUMN category_id DROP NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'chk_transactions_income_category'
          AND conrelid = 'transactions'::regclass
    ) THEN
        ALTER TABLE transactions
            ADD CONSTRAINT chk_transactions_income_category
            CHECK (type = 'INGRESO' OR category_id IS NOT NULL) NOT VALID;
    END IF;
END $$;

CREATE OR REPLACE FUNCTION check_category_owner()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.category_id IS NULL THEN
        IF TG_TABLE_NAME = 'transactions' THEN
            IF NEW.type = 'INGRESO' THEN
                RETURN NEW;
            END IF;
        END IF;
        RAISE EXCEPTION 'La categoria es obligatoria para %', TG_TABLE_NAME;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM categories
        WHERE category_id = NEW.category_id
          AND (user_id IS NULL OR user_id = NEW.user_id)
    ) THEN
        RAISE EXCEPTION 'La categoria % no pertenece al usuario %', NEW.category_id, NEW.user_id;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

COMMIT;

-- Reversion (no cambia datos historicos):
--   BEGIN;
--   ALTER TABLE transactions DROP CONSTRAINT IF EXISTS chk_transactions_income_category;
--   ALTER TABLE transactions ALTER COLUMN category_id SET NOT NULL;
--   CREATE OR REPLACE FUNCTION check_category_owner() RETURNS TRIGGER AS $$
--   BEGIN
--       IF NOT EXISTS (
--           SELECT 1 FROM categories
--           WHERE category_id = NEW.category_id
--             AND (user_id IS NULL OR user_id = NEW.user_id)
--       ) THEN
--           RAISE EXCEPTION 'La categoria % no pertenece al usuario %', NEW.category_id, NEW.user_id;
--       END IF;
--       RETURN NEW;
--   END;
--   $$ LANGUAGE plpgsql;
--   COMMIT;
-- Antes de revertir, asigna categorias a los ingresos creados desde esta migracion;
-- SET NOT NULL no es compatible con category_id NULL.
