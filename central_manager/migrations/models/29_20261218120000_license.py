from tortoise import BaseDBAsyncClient

RUN_IN_TRANSACTION = True

# Licensing (docs/LICENSING_PLAN.md L1): the one license row of this install. Hand-written like 13-28, additive.


async def upgrade(db: BaseDBAsyncClient) -> str:
    return """
        CREATE TABLE IF NOT EXISTS "license" (
    "id" SERIAL NOT NULL PRIMARY KEY,
    "key" TEXT,
    "installed_at" TIMESTAMPTZ,
    "installed_by" VARCHAR(128),
    "trial_started" TIMESTAMPTZ NOT NULL,
    "last_seen" TIMESTAMPTZ NOT NULL,
    "legacy_until" TIMESTAMPTZ,
    "legacy_cameras" INT,
    "legacy_nodes" INT
);"""


async def downgrade(db: BaseDBAsyncClient) -> str:
    return """
        DROP TABLE IF EXISTS "license";"""


MODELS_STATE = ""
