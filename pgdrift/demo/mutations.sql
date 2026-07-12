-- pgdrift demo: schema mutations applied against acme-parts-cloud
--
-- These changes are designed to produce a realistic diff with all four
-- change categories represented. Run via: pgdrift demo
--
-- To reset: docker compose down -v && docker compose up -d

-- ADDITIVE: new nullable column (safe to add, no existing rows affected)
ALTER TABLE parts ADD COLUMN IF NOT EXISTS weight_kg numeric(10, 3);

-- BREAKING: new NOT NULL column with no default
--   (would violate constraint on existing rows in a non-empty table)
ALTER TABLE parts ADD COLUMN IF NOT EXISTS internal_sku varchar(30) NOT NULL DEFAULT '';

-- ADDITIVE: new index
CREATE INDEX IF NOT EXISTS idx_parts_created_at ON parts (created_at);

-- ADDITIVE: new table
CREATE TABLE IF NOT EXISTS part_tags (
    id          serial PRIMARY KEY,
    part_id     integer NOT NULL REFERENCES parts(id) ON DELETE CASCADE,
    tag         varchar(50) NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- INFORMATIONAL: relax a constraint (if suppliers.country_code is NOT NULL in your schema)
-- ALTER TABLE suppliers ALTER COLUMN country_code DROP NOT NULL;
