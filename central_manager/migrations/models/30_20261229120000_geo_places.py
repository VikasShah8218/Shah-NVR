from tortoise import BaseDBAsyncClient

RUN_IN_TRANSACTION = True

# Map place search (docs/MAP_M2D_PLAN.md §1): the offline GeoNames place list. Hand-written like 13-29, additive.
# varchar_pattern_ops: "search LIKE 'abc%'" uses the index whatever the database collation is.


async def upgrade(db: BaseDBAsyncClient) -> str:
    return """
        CREATE TABLE IF NOT EXISTS "geo_places" (
    "id" INT NOT NULL PRIMARY KEY,
    "name" VARCHAR(200) NOT NULL,
    "kind" VARCHAR(10) NOT NULL,
    "kind_class" VARCHAR(1) NOT NULL,
    "state" VARCHAR(100) NOT NULL DEFAULT '',
    "district" VARCHAR(100) NOT NULL DEFAULT '',
    "lat" DOUBLE PRECISION NOT NULL,
    "lon" DOUBLE PRECISION NOT NULL,
    "population" BIGINT NOT NULL DEFAULT 0
);
        CREATE TABLE IF NOT EXISTS "geo_place_names" (
    "id" SERIAL NOT NULL PRIMARY KEY,
    "place_id" INT NOT NULL,
    "search" VARCHAR(200) NOT NULL,
    "rank" SMALLINT NOT NULL,
    "population" BIGINT NOT NULL DEFAULT 0
);
        CREATE INDEX IF NOT EXISTS "idx_geo_place_names_search" ON "geo_place_names" ("search" varchar_pattern_ops);
        CREATE INDEX IF NOT EXISTS "idx_geo_place_names_place" ON "geo_place_names" ("place_id");"""


async def downgrade(db: BaseDBAsyncClient) -> str:
    return """
        DROP TABLE IF EXISTS "geo_place_names";
        DROP TABLE IF EXISTS "geo_places";"""


MODELS_STATE = ""
