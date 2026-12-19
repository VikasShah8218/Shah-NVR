from tortoise import BaseDBAsyncClient

RUN_IN_TRANSACTION = True

# Evidence export packages (docs/EVIDENCE_EXPORT_PLAN.md E1). Hand-written like 13-27, additive.


async def upgrade(db: BaseDBAsyncClient) -> str:
    return """
        CREATE TABLE IF NOT EXISTS "export_packages" (
    "id" UUID NOT NULL PRIMARY KEY,
    "reference" VARCHAR(200),
    "created_by" VARCHAR(128) NOT NULL DEFAULT '',
    "created_by_id" VARCHAR(128) NOT NULL DEFAULT '',
    "camera_ids" JSONB NOT NULL DEFAULT '[]'::jsonb,
    "profile" VARCHAR(32) NOT NULL DEFAULT 'main',
    "start_time" TIMESTAMPTZ NOT NULL,
    "end_time" TIMESTAMPTZ NOT NULL,
    "mode" VARCHAR(16) NOT NULL,
    "options" JSONB NOT NULL DEFAULT '{}'::jsonb,
    "state" VARCHAR(16) NOT NULL DEFAULT 'QUEUED',
    "accept_partial" BOOL NOT NULL DEFAULT FALSE,
    "summary" JSONB NOT NULL DEFAULT '{}'::jsonb,
    "assembler_node_id" INT REFERENCES "media_nodes" ("id") ON DELETE SET NULL,
    "lease_expires_at" TIMESTAMPTZ,
    "attempt_count" INT NOT NULL DEFAULT 0,
    "progress_percent" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "zip_name" VARCHAR(200) NOT NULL DEFAULT '',
    "zip_size_bytes" BIGINT NOT NULL DEFAULT 0,
    "zip_sha256" VARCHAR(64),
    "error_message" VARCHAR(512),
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "finished_at" TIMESTAMPTZ,
    "expires_at" TIMESTAMPTZ,
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS "idx_export_pack_state_created" ON "export_packages" ("state", "created_at");
ALTER TABLE "export_jobs" ADD COLUMN IF NOT EXISTS "package_id" UUID REFERENCES "export_packages" ("id") ON DELETE CASCADE;
ALTER TABLE "export_jobs" ADD COLUMN IF NOT EXISTS "part_path" VARCHAR(256);
CREATE INDEX IF NOT EXISTS "idx_export_jobs_package" ON "export_jobs" ("package_id");"""


async def downgrade(db: BaseDBAsyncClient) -> str:
    return """
        DROP INDEX IF EXISTS "idx_export_jobs_package";
        ALTER TABLE "export_jobs" DROP COLUMN IF EXISTS "part_path";
        ALTER TABLE "export_jobs" DROP COLUMN IF EXISTS "package_id";
        DROP TABLE IF EXISTS "export_packages";"""


MODELS_STATE = ""
