-- pgdrift demo: schema mutations applied against acme-parts-cloud
--
-- These changes are designed to produce a realistic diff with all four
-- change categories represented. Run via: pgdrift demo
--
-- To reset: docker compose down -v && docker compose up -d

-- ADDITIVE: new nullable column (safe to add, no existing rows affected)
ALTER TABLE parts ADD COLUMN IF NOT EXISTS weight_kg numeric(10, 3);

-- BREAKING: add a populated NOT NULL column, then remove its default so
-- future inserts must supply a value.
ALTER TABLE parts ADD COLUMN IF NOT EXISTS internal_sku varchar(30) NOT NULL DEFAULT '';
ALTER TABLE parts ALTER COLUMN internal_sku DROP DEFAULT;

-- ADDITIVE: new index
CREATE INDEX IF NOT EXISTS idx_parts_created_at ON parts (created_at);

-- INFORMATIONAL: remove a non-unique index.
DROP INDEX IF EXISTS ix_parts_id;

-- ADDITIVE: new table
CREATE TABLE IF NOT EXISTS part_tags (
    id          serial PRIMARY KEY,
    part_id     integer NOT NULL REFERENCES parts(id) ON DELETE CASCADE,
    tag         varchar(50) NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- SCHEMA-LEVEL: introduce an enum type without using it in a table yet.
DO $$
BEGIN
    CREATE TYPE demo_part_state AS ENUM ('draft', 'released', 'retired');
EXCEPTION
    WHEN duplicate_object THEN NULL;
END
$$;
