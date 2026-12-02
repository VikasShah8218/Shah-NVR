from tortoise import BaseDBAsyncClient

RUN_IN_TRANSACTION = True

# Camera location hierarchy (docs/ESSI-Service-doc/20_HIERARCHY_PLAN.md). Hand-written like 13-20. Additive: new
# tables only, nothing on "cameras". The path index uses varchar_pattern_ops like migration 15 (subtree = LIKE '/3/%').


async def upgrade(db: BaseDBAsyncClient) -> str:
    return """
        CREATE TABLE IF NOT EXISTS "hierarchy_levels" (
    "id" SERIAL NOT NULL PRIMARY KEY,
    "hierarchy" VARCHAR(32) NOT NULL DEFAULT 'location',
    "key" VARCHAR(48) NOT NULL,
    "name" VARCHAR(64) NOT NULL,
    "depth" INT NOT NULL,
    "has_geo" BOOL NOT NULL DEFAULT False,
    "field_defs" JSONB,
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT "uid_hierarchy_l_hierarc_key" UNIQUE ("hierarchy", "key"),
    CONSTRAINT "uid_hierarchy_l_hierarc_depth" UNIQUE ("hierarchy", "depth")
);
COMMENT ON TABLE "hierarchy_levels" IS 'Levels of the location hierarchy, defined per deployment.';
CREATE TABLE IF NOT EXISTS "hierarchy_nodes" (
    "id" SERIAL NOT NULL PRIMARY KEY,
    "code" VARCHAR(64),
    "name" VARCHAR(128) NOT NULL,
    "name_lc" VARCHAR(128) NOT NULL,
    "path" VARCHAR(255) NOT NULL DEFAULT '',
    "depth" INT NOT NULL DEFAULT 0,
    "lat" DOUBLE PRECISION,
    "lon" DOUBLE PRECISION,
    "attrs" JSONB,
    "sort_order" INT NOT NULL DEFAULT 0,
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "level_id" INT NOT NULL REFERENCES "hierarchy_levels" ("id") ON DELETE RESTRICT,
    "parent_id" INT REFERENCES "hierarchy_nodes" ("id") ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS "idx_hierarchy_nodes_parent_name" ON "hierarchy_nodes" ("parent_id", "name_lc");
CREATE INDEX IF NOT EXISTS "idx_hierarchy_nodes_level_name" ON "hierarchy_nodes" ("level_id", "name_lc" varchar_pattern_ops);
CREATE INDEX IF NOT EXISTS "idx_hierarchy_nodes_name_prefix" ON "hierarchy_nodes" ("name_lc" varchar_pattern_ops);
CREATE INDEX IF NOT EXISTS "idx_hierarchy_nodes_path" ON "hierarchy_nodes" ("path" varchar_pattern_ops);
CREATE INDEX IF NOT EXISTS "idx_hierarchy_nodes_code_upper" ON "hierarchy_nodes" (UPPER("code"));
DO $$
BEGIN
    -- Name search is "contains" (LIKE '%x%'): a trigram index makes it an index lookup. pg_trgm ships with
    -- PostgreSQL but creating it needs rights the NVR user may lack; then search still works, only slower.
    CREATE EXTENSION IF NOT EXISTS pg_trgm;
    CREATE INDEX IF NOT EXISTS "idx_hierarchy_nodes_name_trgm" ON "hierarchy_nodes" USING gin ("name_lc" gin_trgm_ops);
EXCEPTION WHEN OTHERS THEN
    RAISE NOTICE 'pg_trgm not available (%): location search without trigram index', SQLERRM;
END $$;
COMMENT ON TABLE "hierarchy_nodes" IS 'Location tree: a node at depth d belongs to the level of depth d.';
CREATE TABLE IF NOT EXISTS "camera_placements" (
    "id" SERIAL NOT NULL PRIMARY KEY,
    "lat" DOUBLE PRECISION,
    "lon" DOUBLE PRECISION,
    "heading" DOUBLE PRECISION,
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "camera_id" INT NOT NULL UNIQUE REFERENCES "cameras" ("id") ON DELETE CASCADE,
    "node_id" INT REFERENCES "hierarchy_nodes" ("id") ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS "idx_camera_placements_node" ON "camera_placements" ("node_id");
COMMENT ON TABLE "camera_placements" IS 'Where a camera is; the camera never depends on it.';
CREATE TABLE IF NOT EXISTS "camera_node_index" (
    "id" SERIAL NOT NULL PRIMARY KEY,
    "camera_id" INT NOT NULL REFERENCES "cameras" ("id") ON DELETE CASCADE,
    "level_id" INT NOT NULL REFERENCES "hierarchy_levels" ("id") ON DELETE CASCADE,
    "node_id" INT NOT NULL REFERENCES "hierarchy_nodes" ("id") ON DELETE CASCADE,
    CONSTRAINT "uid_camera_node_camera__level" UNIQUE ("camera_id", "level_id")
);
CREATE INDEX IF NOT EXISTS "idx_camera_node_index_node_camera" ON "camera_node_index" ("node_id", "camera_id");
COMMENT ON TABLE "camera_node_index" IS 'A camera''s location and all its ancestors, one row per level.';"""


async def downgrade(db: BaseDBAsyncClient) -> str:
    return """
        DROP TABLE IF EXISTS "camera_node_index";
        DROP TABLE IF EXISTS "camera_placements";
        DROP TABLE IF EXISTS "hierarchy_nodes";
        DROP TABLE IF EXISTS "hierarchy_levels";"""


MODELS_STATE = ""
