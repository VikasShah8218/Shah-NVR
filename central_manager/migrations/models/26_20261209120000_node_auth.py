from tortoise import BaseDBAsyncClient

RUN_IN_TRANSACTION = True


async def upgrade(db: BaseDBAsyncClient) -> str:
    return """
        ALTER TABLE "media_nodes" ADD "key_version" INT NOT NULL DEFAULT 1;
        ALTER TABLE "media_nodes" ADD "key_revoked" BOOL NOT NULL DEFAULT FALSE;
        ALTER TABLE "media_nodes" ADD "approved" BOOL NOT NULL DEFAULT TRUE;"""


async def downgrade(db: BaseDBAsyncClient) -> str:
    return """
        ALTER TABLE "media_nodes" DROP COLUMN "approved";
        ALTER TABLE "media_nodes" DROP COLUMN "key_revoked";
        ALTER TABLE "media_nodes" DROP COLUMN "key_version";"""


MODELS_STATE = ""
