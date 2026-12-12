from tortoise import BaseDBAsyncClient

RUN_IN_TRANSACTION = True

# Real-time events for API clients over SSE (docs/ESSI-Service-doc/42_EXTERNAL_EVENTS_SSE_PLAN.md §4, §6).
# Hand-written like 13-26, additive: api_clients.event_options and the event log table.


async def upgrade(db: BaseDBAsyncClient) -> str:
    return """
        ALTER TABLE "api_clients" ADD COLUMN IF NOT EXISTS "event_options" JSONB NOT NULL DEFAULT '{}'::jsonb;
CREATE TABLE IF NOT EXISTS "eventstream_log" (
    "id" BIGSERIAL NOT NULL PRIMARY KEY,
    "group" VARCHAR(16) NOT NULL,
    "type" VARCHAR(48) NOT NULL,
    "camera_id" INT,
    "time" TIMESTAMPTZ NOT NULL,
    "payload" JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS "idx_eventstream_group_id" ON "eventstream_log" ("group", "id");
CREATE INDEX IF NOT EXISTS "idx_eventstream_camera_time" ON "eventstream_log" ("camera_id", "time");
CREATE INDEX IF NOT EXISTS "idx_eventstream_time" ON "eventstream_log" ("time");"""


async def downgrade(db: BaseDBAsyncClient) -> str:
    return """
        DROP TABLE IF EXISTS "eventstream_log";
        ALTER TABLE "api_clients" DROP COLUMN IF EXISTS "event_options";"""


MODELS_STATE = ""
