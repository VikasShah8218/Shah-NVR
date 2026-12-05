from tortoise import BaseDBAsyncClient

RUN_IN_TRANSACTION = True

# External Video Store (docs/ESSI-Service-doc/30_EXTERNAL_VIDEO_STORE_PLAN.md §4). Hand-written like 13-22, additive:
# its own three tables, nothing else changes. Collections = ENS meetings, items = their files (ev_<24 hex> ids that
# ENS stores), receipts = the replay guard of the ENS HMAC handoff.


async def upgrade(db: BaseDBAsyncClient) -> str:
    return """
        CREATE TABLE IF NOT EXISTS "extvideo_collections" (
    "id" BIGSERIAL NOT NULL PRIMARY KEY,
    "source" VARCHAR(16) NOT NULL,
    "external_ref" VARCHAR(128) NOT NULL,
    "source_system" VARCHAR(32),
    "title" VARCHAR(255),
    "description" TEXT,
    "status" VARCHAR(32),
    "reason" VARCHAR(64),
    "handoff_type" VARCHAR(64),
    "started_at" TIMESTAMPTZ,
    "ended_at" TIMESTAMPTZ,
    "source_created_at" TIMESTAMPTZ,
    "participants" JSONB NOT NULL,
    "alert" JSONB NOT NULL,
    "created_by" JSONB NOT NULL,
    "target_user_ids" JSONB NOT NULL,
    "metadata" JSONB NOT NULL,
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT "uid_extvideo_co_source_ref" UNIQUE ("source", "external_ref")
);
COMMENT ON TABLE "extvideo_collections" IS 'External Video Store: one source event (an ENS meeting).';
CREATE INDEX IF NOT EXISTS "idx_extvideo_co_created" ON "extvideo_collections" ("created_at" DESC);
CREATE INDEX IF NOT EXISTS "idx_extvideo_co_system" ON "extvideo_collections" ("source_system");
CREATE TABLE IF NOT EXISTS "extvideo_items" (
    "id" VARCHAR(30) NOT NULL PRIMARY KEY,
    "collection_id" BIGINT NOT NULL REFERENCES "extvideo_collections" ("id") ON DELETE CASCADE,
    "original_filename" VARCHAR(255) NOT NULL,
    "scope" VARCHAR(32),
    "participant" JSONB,
    "content_type" VARCHAR(64) NOT NULL DEFAULT 'video/mp4',
    "size_expected" BIGINT NOT NULL DEFAULT 0,
    "size_bytes" BIGINT NOT NULL DEFAULT 0,
    "sha256" VARCHAR(64),
    "duration_seconds" DOUBLE PRECISION,
    "source_url" VARCHAR(4096),
    "link_expires_at" TIMESTAMPTZ,
    "status" VARCHAR(16) NOT NULL DEFAULT 'pending',
    "attempts" INT NOT NULL DEFAULT 0,
    "next_try_at" TIMESTAMPTZ,
    "lease_expires_at" TIMESTAMPTZ,
    "last_error" VARCHAR(255),
    "node_id" INT REFERENCES "media_nodes" ("id") ON DELETE SET NULL,
    "relpath" VARCHAR(512),
    "received_bytes" BIGINT NOT NULL DEFAULT 0,
    "metadata" JSONB NOT NULL,
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "completed_at" TIMESTAMPTZ,
    "expires_at" TIMESTAMPTZ,
    "deleted_at" TIMESTAMPTZ,
    CONSTRAINT "uid_extvideo_it_coll_file" UNIQUE ("collection_id", "original_filename")
);
COMMENT ON TABLE "extvideo_items" IS 'External Video Store: one file; stored on node_id.';
COMMENT ON COLUMN "extvideo_items"."status" IS 'PENDING: pending\nDOWNLOADING: downloading\nCOMPLETED: completed\nERROR: error\nDELETING: deleting\nDELETED: deleted';
CREATE INDEX IF NOT EXISTS "idx_extvideo_it_queue" ON "extvideo_items" ("status", "next_try_at");
CREATE INDEX IF NOT EXISTS "idx_extvideo_it_node" ON "extvideo_items" ("node_id", "status");
CREATE INDEX IF NOT EXISTS "idx_extvideo_it_expires" ON "extvideo_items" ("expires_at");
CREATE TABLE IF NOT EXISTS "extvideo_handoff_receipts" (
    "request_id" VARCHAR(64) NOT NULL PRIMARY KEY,
    "expires_at" BIGINT NOT NULL
);
COMMENT ON TABLE "extvideo_handoff_receipts" IS 'A verified ENS delivery, kept until it is too old to be accepted again (replay guard).';
CREATE INDEX IF NOT EXISTS "idx_extvideo_ha_expires" ON "extvideo_handoff_receipts" ("expires_at");"""


async def downgrade(db: BaseDBAsyncClient) -> str:
    return """
        DROP TABLE IF EXISTS "extvideo_handoff_receipts";
        DROP TABLE IF EXISTS "extvideo_items";
        DROP TABLE IF EXISTS "extvideo_collections";"""


MODELS_STATE = ""
