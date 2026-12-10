from tortoise import BaseDBAsyncClient

RUN_IN_TRANSACTION = True

# External on-demand stream API (docs/ESSI-Service-doc/40_EXTERNAL_STREAM_API_PLAN.md). Hand-written like 13-21.
# API clients + their camera scope, two columns on export_jobs (clips asked for by a client, idempotent per its own
# reference), and a case-insensitive camera name index for lookups by ESSI name. The index expression is exactly
# what Tortoise's name__iexact produces (UPPER(CAST(name AS VARCHAR))), otherwise PostgreSQL would not use it.


async def upgrade(db: BaseDBAsyncClient) -> str:
    return """
        CREATE TABLE IF NOT EXISTS "api_clients" (
    "id" SERIAL NOT NULL PRIMARY KEY,
    "name" VARCHAR(64) NOT NULL UNIQUE,
    "description" TEXT,
    "key_prefix" VARCHAR(16) NOT NULL UNIQUE,
    "key_hash" VARCHAR(64) NOT NULL,
    "enabled" BOOL NOT NULL DEFAULT True,
    "expires_at" TIMESTAMPTZ,
    "all_cameras" BOOL NOT NULL DEFAULT False,
    "protocols" JSONB NOT NULL,
    "allowed_ips" JSONB NOT NULL,
    "link_ttl_seconds" INT NOT NULL DEFAULT 7200,
    "access" VARCHAR(8) NOT NULL DEFAULT 'lan',
    "max_streams" INT,
    "links_not_before" TIMESTAMPTZ,
    "last_used_at" TIMESTAMPTZ,
    "last_ip" VARCHAR(64),
    "request_count" BIGINT NOT NULL DEFAULT 0,
    "deleted_at" TIMESTAMPTZ,
    "created_by" VARCHAR(128),
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
COMMENT ON TABLE "api_clients" IS 'Outside applications that may use the external stream API.';
CREATE TABLE IF NOT EXISTS "api_client_scopes" (
    "id" SERIAL NOT NULL PRIMARY KEY,
    "kind" VARCHAR(8) NOT NULL,
    "ref_id" INT NOT NULL,
    "client_id" INT NOT NULL REFERENCES "api_clients" ("id") ON DELETE CASCADE,
    CONSTRAINT "uid_api_client__client__kind_ref" UNIQUE ("client_id", "kind", "ref_id")
);
COMMENT ON TABLE "api_client_scopes" IS 'One allowed group, location or camera of an API client.';
ALTER TABLE "export_jobs" ADD COLUMN IF NOT EXISTS "api_client_id" INT REFERENCES "api_clients" ("id") ON DELETE SET NULL;
ALTER TABLE "export_jobs" ADD COLUMN IF NOT EXISTS "external_ref" VARCHAR(128);
CREATE UNIQUE INDEX IF NOT EXISTS "uid_export_jobs_api_client_ref" ON "export_jobs" ("api_client_id", "external_ref");
CREATE INDEX IF NOT EXISTS "idx_cameras_name_upper" ON "cameras" (UPPER(CAST("name" AS VARCHAR)));"""


async def downgrade(db: BaseDBAsyncClient) -> str:
    return """
        DROP INDEX IF EXISTS "idx_cameras_name_upper";
        DROP INDEX IF EXISTS "uid_export_jobs_api_client_ref";
        ALTER TABLE "export_jobs" DROP COLUMN IF EXISTS "external_ref";
        ALTER TABLE "export_jobs" DROP COLUMN IF EXISTS "api_client_id";
        DROP TABLE IF EXISTS "api_client_scopes";
        DROP TABLE IF EXISTS "api_clients";"""


MODELS_STATE = ""
