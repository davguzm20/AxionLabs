-- KPB-MA-002: soporte de base de datos para la SC-KPB-009 (resumen mensual de gastos).
--
-- Solo agrega un indice y una vista; no modifica tablas ni datos. Se puede
-- ejecutar mas de una vez sin efectos adicionales.
--
-- CREATE INDEX CONCURRENTLY no puede ir dentro de una transaccion, por eso este
-- script NO usa BEGIN/COMMIT. Con psql cada sentencia se confirma por separado:
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/KPB-MA-002-reportes.sql
--
-- En el SQL Editor de Neon, ejecuta cada sentencia por separado.
-- Pruebalo primero en una rama de Neon creada desde main.

-- 1. Indice para las consultas analiticas del reporte.
--    Cubre los filtros fijos (gastos confirmados) y el rango de fechas por
--    usuario; INCLUDE permite Index Only Scan al sumar y agrupar por categoria
--    y moneda. Tambien sirve a budgets.repository.consumed_in_period.
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_tx_report_gastos
    ON transactions (user_id, transacted_at)
    INCLUDE (category_id, amount, currency)
    WHERE type = 'GASTO' AND status = 'CONFIRMADA';

-- Si un CONCURRENTLY falla, deja un indice INVALID. En ese caso:
--   DROP INDEX CONCURRENTLY IF EXISTS idx_tx_report_gastos;
-- y vuelve a ejecutar la sentencia anterior.

-- 2. Vista de gasto real vs. presupuesto planificado del periodo vigente.
--    Replica app/modules/budgets/periods.py (current_period / has_started):
--      SEMANAL       -> semana lunes-domingo
--      MENSUAL       -> mes calendario
--      PERSONALIZADO -> ciclos de period_days desde start_date; 0 si aun no empieza
--    Los limites se calculan en hora de America/Lima. Si cambia periods.py,
--    actualiza tambien esta vista.
CREATE OR REPLACE VIEW v_budget_progress AS
WITH hoy AS (
    SELECT (now() AT TIME ZONE 'America/Lima')::date AS d
),
periodos AS (
    SELECT
        b.budget_id,
        b.user_id,
        b.category_id,
        b.currency,
        b.amount AS planificado,
        (b.period_type <> 'PERSONALIZADO' OR hoy.d >= b.start_date) AS iniciado,
        CASE b.period_type
            WHEN 'SEMANAL' THEN date_trunc('week', hoy.d)::date
            WHEN 'MENSUAL' THEN date_trunc('month', hoy.d)::date
            ELSE CASE
                WHEN hoy.d >= b.start_date
                    THEN b.start_date + ((hoy.d - b.start_date) / b.period_days) * b.period_days
                ELSE b.start_date
            END
        END AS period_start,
        b.period_type,
        b.period_days
    FROM budgets b
    CROSS JOIN hoy
    WHERE b.status = 'ACTIVO'
),
limites AS (
    SELECT
        p.*,
        CASE p.period_type
            WHEN 'SEMANAL' THEN p.period_start + 7
            WHEN 'MENSUAL' THEN (p.period_start + INTERVAL '1 month')::date
            ELSE p.period_start + p.period_days
        END AS period_end_exclusive
    FROM periodos p
)
SELECT
    l.budget_id,
    l.user_id,
    l.category_id,
    l.currency,
    l.period_start,
    l.period_end_exclusive - 1                   AS period_end,
    l.planificado,
    COALESCE(SUM(t.amount), 0)                   AS gastado,
    l.planificado - COALESCE(SUM(t.amount), 0)   AS diferencia
FROM limites l
LEFT JOIN transactions t
       ON l.iniciado
      AND t.user_id     = l.user_id
      AND t.category_id = l.category_id
      AND t.currency    = l.currency
      AND t.type        = 'GASTO'
      AND t.status      = 'CONFIRMADA'
      AND t.transacted_at >= (l.period_start::timestamp         AT TIME ZONE 'America/Lima')
      AND t.transacted_at <  (l.period_end_exclusive::timestamp AT TIME ZONE 'America/Lima')
GROUP BY l.budget_id, l.user_id, l.category_id, l.currency,
         l.period_start, l.period_end_exclusive, l.planificado;

-- 3. Estadisticas actualizadas para que el planificador use el indice nuevo.
ANALYZE transactions;

-- Verificacion (reemplaza los valores): el plan debe mostrar
-- "Index Only Scan using idx_tx_report_gastos".
--
-- EXPLAIN ANALYZE
-- SELECT c.name AS categoria, t.currency, SUM(t.amount) AS total
-- FROM transactions t
-- JOIN categories c USING (category_id)
-- WHERE t.user_id = '00000000-0000-0000-0000-000000000000'
--   AND t.type = 'GASTO' AND t.status = 'CONFIRMADA'
--   AND t.transacted_at >= TIMESTAMP '2026-11-01' AT TIME ZONE 'America/Lima'
--   AND t.transacted_at <  TIMESTAMP '2026-12-01' AT TIME ZONE 'America/Lima'
-- GROUP BY c.name, t.currency;
