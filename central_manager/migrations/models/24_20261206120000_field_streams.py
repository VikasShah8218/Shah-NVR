from tortoise import BaseDBAsyncClient

RUN_IN_TRANSACTION = True

# Field Streams + Satark adapter (docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md §3). Hand-written like 13-23, additive:
# cameras get kind / field_state (temporary mobile cameras), api_clients get capabilities / field_options, and five
# new tables (broadcasts, sessions, reports, uploads, GIS / VA jobs).


async def upgrade(db: BaseDBAsyncClient) -> str:
    return """
        ALTER TABLE "cameras" ADD COLUMN IF NOT EXISTS "kind" VARCHAR(16) NOT NULL DEFAULT 'fixed';
ALTER TABLE "cameras" ADD COLUMN IF NOT EXISTS "field_state" VARCHAR(16);
CREATE INDEX IF NOT EXISTS "idx_cameras_kind" ON "cameras" ("kind");
ALTER TABLE "api_clients" ADD COLUMN IF NOT EXISTS "capabilities" JSONB NOT NULL DEFAULT '["view"]'::jsonb;
ALTER TABLE "api_clients" ADD COLUMN IF NOT EXISTS "field_options" JSONB NOT NULL DEFAULT '{}'::jsonb;
CREATE TABLE IF NOT EXISTS "field_broadcasts" (
    "id" BIGSERIAL NOT NULL PRIMARY KEY,
    "public_id" VARCHAR(32) NOT NULL UNIQUE,
    "client_id" INT REFERENCES "api_clients" ("id") ON DELETE SET NULL,
    "label" VARCHAR(128),
    "device_id" VARCHAR(128),
    "device_name" VARCHAR(128),
    "state" VARCHAR(16) NOT NULL DEFAULT 'waiting',
    "camera_id" INT REFERENCES "cameras" ("id") ON DELETE SET NULL,
    "node_id" INT REFERENCES "media_nodes" ("id") ON DELETE SET NULL,
    "camera_name" VARCHAR(128),
    "user_ref" VARCHAR(64),
    "username" VARCHAR(128),
    "was_online" BOOL NOT NULL DEFAULT TRUE,
    "drops" INT NOT NULL DEFAULT 0,
    "live_seconds" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "started_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "first_live_at" TIMESTAMPTZ,
    "last_live_at" TIMESTAMPTZ,
    "state_changed_at" TIMESTAMPTZ,
    "ended_at" TIMESTAMPTZ,
    "closed_at" TIMESTAMPTZ,
    "released" BOOL NOT NULL DEFAULT FALSE,
    "collection_id" BIGINT REFERENCES "extvideo_collections" ("id") ON DELETE SET NULL,
    "metadata" JSONB NOT NULL,
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
COMMENT ON TABLE "field_broadcasts" IS 'Field Streams: one live broadcast from a phone / outside app (many sessions).';
COMMENT ON COLUMN "field_broadcasts"."state" IS 'WAITING: waiting\\nLIVE: live\\nRECONNECTING: reconnecting\\nENDED: ended\\nCLOSED: closed';
CREATE INDEX IF NOT EXISTS "idx_field_broa_state_client" ON "field_broadcasts" ("state", "client_id");
CREATE INDEX IF NOT EXISTS "idx_field_broa_started" ON "field_broadcasts" ("started_at");
CREATE INDEX IF NOT EXISTS "idx_field_broa_camname" ON "field_broadcasts" ("camera_name");
CREATE TABLE IF NOT EXISTS "field_sessions" (
    "id" VARCHAR(32) NOT NULL PRIMARY KEY,
    "broadcast_id" BIGINT NOT NULL REFERENCES "field_broadcasts" ("id") ON DELETE CASCADE,
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "last_heartbeat_at" TIMESTAMPTZ,
    "released_at" TIMESTAMPTZ,
    "release_reason" VARCHAR(16)
);
COMMENT ON TABLE "field_sessions" IS 'Field Streams: one create-session call (the app makes a new one per reconnect).';
CREATE INDEX IF NOT EXISTS "idx_field_sess_broadcast" ON "field_sessions" ("broadcast_id", "created_at");
CREATE TABLE IF NOT EXISTS "field_reports" (
    "id" BIGSERIAL NOT NULL PRIMARY KEY,
    "broadcast_id" BIGINT NOT NULL UNIQUE REFERENCES "field_broadcasts" ("id") ON DELETE CASCADE,
    "purpose" VARCHAR(255),
    "require_analytics" BOOL NOT NULL DEFAULT FALSE,
    "latitude" DOUBLE PRECISION,
    "longitude" DOUBLE PRECISION,
    "location_text" VARCHAR(512),
    "district" VARCHAR(64),
    "district_name" VARCHAR(128),
    "landmark" VARCHAR(255),
    "analytics_types" JSONB NOT NULL,
    "notes" TEXT,
    "start_time" DOUBLE PRECISION,
    "body" JSONB NOT NULL,
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
COMMENT ON TABLE "field_reports" IS 'Field Streams: the report filed after a broadcast (GPS, purpose, analytics wish).';
CREATE TABLE IF NOT EXISTS "field_uploads" (
    "id" VARCHAR(32) NOT NULL PRIMARY KEY,
    "broadcast_id" BIGINT REFERENCES "field_broadcasts" ("id") ON DELETE CASCADE,
    "item_id" VARCHAR(30) REFERENCES "extvideo_items" ("id") ON DELETE SET NULL,
    "node_id" INT REFERENCES "media_nodes" ("id") ON DELETE SET NULL,
    "filename" VARCHAR(255) NOT NULL,
    "total_bytes" BIGINT NOT NULL DEFAULT 0,
    "received_bytes" BIGINT NOT NULL DEFAULT 0,
    "mode" VARCHAR(8) NOT NULL DEFAULT 'node',
    "state" VARCHAR(16) NOT NULL DEFAULT 'open',
    "last_chunk_key" VARCHAR(128),
    "error" VARCHAR(255),
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "expires_at" TIMESTAMPTZ
);
COMMENT ON TABLE "field_uploads" IS 'Field Streams: one clip upload (bytes go to the node, never stored on central).';
COMMENT ON COLUMN "field_uploads"."state" IS 'OPEN: open\\nPROCESSING: processing\\nCOMPLETE: complete\\nFAILED: failed\\nEXPIRED: expired';
CREATE INDEX IF NOT EXISTS "idx_field_uplo_state_exp" ON "field_uploads" ("state", "expires_at");
CREATE TABLE IF NOT EXISTS "field_hook_jobs" (
    "id" BIGSERIAL NOT NULL PRIMARY KEY,
    "kind" VARCHAR(8) NOT NULL,
    "broadcast_id" BIGINT REFERENCES "field_broadcasts" ("id") ON DELETE CASCADE,
    "item_id" VARCHAR(30) REFERENCES "extvideo_items" ("id") ON DELETE CASCADE,
    "process_id" VARCHAR(140),
    "trigger" VARCHAR(16),
    "modes" JSONB NOT NULL,
    "payload" JSONB NOT NULL,
    "status" VARCHAR(16) NOT NULL DEFAULT 'pending',
    "attempts" INT NOT NULL DEFAULT 0,
    "next_try_at" TIMESTAMPTZ,
    "lease_until" TIMESTAMPTZ,
    "last_error" VARCHAR(255),
    "remote_id" VARCHAR(128),
    "remote_status" JSONB,
    "detections" INT,
    "created_by" VARCHAR(128),
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "finished_at" TIMESTAMPTZ
);
COMMENT ON TABLE "field_hook_jobs" IS 'Field Streams: outbound GIS / Video Analytics work with retry.';
COMMENT ON COLUMN "field_hook_jobs"."status" IS 'PENDING: pending\\nSENDING: sending\\nRUNNING: running\\nDONE: done\\nFAILED: failed\\nCANCELLED: cancelled';
CREATE INDEX IF NOT EXISTS "idx_field_hook_queue" ON "field_hook_jobs" ("status", "next_try_at");
CREATE INDEX IF NOT EXISTS "idx_field_hook_process" ON "field_hook_jobs" ("kind", "process_id");"""


async def downgrade(db: BaseDBAsyncClient) -> str:
    return """
        DROP TABLE IF EXISTS "field_hook_jobs";
        DROP TABLE IF EXISTS "field_uploads";
        DROP TABLE IF EXISTS "field_reports";
        DROP TABLE IF EXISTS "field_sessions";
        DROP TABLE IF EXISTS "field_broadcasts";
        ALTER TABLE "api_clients" DROP COLUMN IF EXISTS "field_options";
        ALTER TABLE "api_clients" DROP COLUMN IF EXISTS "capabilities";
        DROP INDEX IF EXISTS "idx_cameras_kind";
        ALTER TABLE "cameras" DROP COLUMN IF EXISTS "field_state";
        ALTER TABLE "cameras" DROP COLUMN IF EXISTS "kind";"""


MODELS_STATE = ""
