from tortoise import BaseDBAsyncClient

RUN_IN_TRANSACTION = True

# Runtime settings from the UI (docs/ESSI-Service-doc/60_RUNTIME_SETTINGS_PLAN.md §5). Hand-written like 13-24,
# additive: one table with the UI part of the integration settings (.env stays the base).


async def upgrade(db: BaseDBAsyncClient) -> str:
    return """
        CREATE TABLE IF NOT EXISTS "runtime_settings" (
    "key" VARCHAR(64) NOT NULL PRIMARY KEY,
    "value" JSONB NOT NULL,
    "version" INT NOT NULL DEFAULT 1,
    "updated_by" VARCHAR(128),
    "updated_ip" VARCHAR(64),
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);"""


async def downgrade(db: BaseDBAsyncClient) -> str:
    return """
        DROP TABLE IF EXISTS "runtime_settings";"""


MODELS_STATE = ""
