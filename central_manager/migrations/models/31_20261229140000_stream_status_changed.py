from tortoise import BaseDBAsyncClient

RUN_IN_TRANSACTION = True

# Map live status (docs/MAP_M2B_PLAN.md §2.1): when a stream's status last changed ("offline since").
# Hand-written like 13-30, additive.


async def upgrade(db: BaseDBAsyncClient) -> str:
    return """
        ALTER TABLE "camera_streams" ADD COLUMN IF NOT EXISTS "status_changed_at" TIMESTAMPTZ;
        UPDATE "camera_streams" SET "status_changed_at" = "last_status_at" WHERE "status_changed_at" IS NULL;"""


async def downgrade(db: BaseDBAsyncClient) -> str:
    return """
        ALTER TABLE "camera_streams" DROP COLUMN IF EXISTS "status_changed_at";"""


MODELS_STATE = ""
