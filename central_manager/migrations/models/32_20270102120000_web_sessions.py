from tortoise import BaseDBAsyncClient

RUN_IN_TRANSACTION = True

# Server-side web sign-in (docs/WEB_SERVER_LOGIN_PLAN.md, app/auth/web.py): encrypted browser sessions.
# Hand-written like 13-31, additive.


async def upgrade(db: BaseDBAsyncClient) -> str:
    return """
        CREATE TABLE IF NOT EXISTS "web_sessions" (
            "key" VARCHAR(80) NOT NULL PRIMARY KEY,
            "value" TEXT NOT NULL,
            "expires_at" TIMESTAMPTZ NOT NULL
        );
        CREATE INDEX IF NOT EXISTS "idx_web_session_expires_at" ON "web_sessions" ("expires_at");"""


async def downgrade(db: BaseDBAsyncClient) -> str:
    return """
        DROP TABLE IF EXISTS "web_sessions";"""


MODELS_STATE = ""
