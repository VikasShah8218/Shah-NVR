"""CI: the database the migrations build must equal the database the models describe.

    cd central_manager && DATABASE_URL=postgres://... python ../tools/ci/check_schema.py
    (normally through: py tools/ci/run.py migrations)

DATABASE_URL must already hold the migrated schema (`aerich upgrade`). This script builds a second database
(<name>_models) straight from the Tortoise models and compares every table and column (type, length, nullable).
A model change without a migration, or a migration that does something else than the model, shows up as a difference.
(aerich's own "no changes detected" is not enough: it trusts the model state it saved, which can already include the
change.)
"""

import asyncio
import os
import sys
from urllib.parse import urlsplit, urlunsplit

import asyncpg
from tortoise import Tortoise

sys.path.insert(0, os.getcwd())
from database.config import TORTOISE_ORM  # noqa: E402  (run from central_manager/)

QUERY = """
SELECT c.table_name, c.column_name, c.data_type, c.character_maximum_length, c.is_nullable
FROM information_schema.columns c
JOIN information_schema.tables t ON t.table_name = c.table_name AND t.table_schema = c.table_schema
WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE' AND c.table_name <> 'aerich'
"""


def with_db(url: str, name: str) -> str:
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path=f"/{name}"))


async def columns(url: str) -> dict[tuple[str, str], tuple]:
    conn = await asyncpg.connect(url.replace("postgres://", "postgresql://", 1))
    try:
        rows = await conn.fetch(QUERY)
    finally:
        await conn.close()
    return {(r["table_name"], r["column_name"]): (r["data_type"], r["character_maximum_length"], r["is_nullable"])
            for r in rows}


async def main() -> int:
    url = os.environ["DATABASE_URL"]
    migrated_db = urlsplit(url).path.lstrip("/")
    models_db = f"{migrated_db}_models"
    admin = await asyncpg.connect(url.replace("postgres://", "postgresql://", 1))
    try:
        await admin.execute(f'DROP DATABASE IF EXISTS "{models_db}"')
        await admin.execute(f'CREATE DATABASE "{models_db}"')
    finally:
        await admin.close()

    models_url = with_db(url, models_db)
    config = {**TORTOISE_ORM, "connections": {"default": models_url}}
    await Tortoise.init(config=config)
    try:
        await Tortoise.generate_schemas()
    finally:
        await Tortoise.close_connections()

    migrated, models = await columns(url), await columns(models_url)
    problems = []
    for key in sorted(set(migrated) | set(models)):
        table, column = key
        if key not in migrated:
            problems.append(f"{table}.{column}: in the models, missing from the migrations")
        elif key not in models:
            problems.append(f"{table}.{column}: created by the migrations, not in the models")
        elif migrated[key] != models[key]:
            problems.append(f"{table}.{column}: migrations give {migrated[key]}, models give {models[key]}")
    tables = len({t for t, _ in models})
    if problems:
        print("Migrations and models differ:\n  " + "\n  ".join(problems))
        print("Fix: cd central_manager && aerich migrate --name <x>, check the new file, commit it.")
        return 1
    print(f"migrated schema equals the models: {tables} tables, {len(models)} columns")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
