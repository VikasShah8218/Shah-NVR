"""Find (and optionally clean) stored text with a lone surrogate or NUL (docs/TEST_REPORT_FIX_PLAN.md A, test report
F-045). Since the fix such text is refused at the API; this checks for anything saved before it. Run once after
deploying, from central_manager/ (it uses central's .env and database):

    cd central_manager
    py ../tools/find_bad_text.py            # report only
    py ../tools/find_bad_text.py --fix      # remove the bad characters from the values found
    py ../tools/find_bad_text.py --all      # also the big log tables (audit, events stream, recording index)

Only the bad characters are removed; the rest of the value is kept.
"""

import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.getcwd())  # central_manager/

from tortoise import Tortoise, fields  # noqa: E402

from database.config import TORTOISE_ORM  # noqa: E402
from utilities.text_guard import bad_text  # noqa: E402

BIG = {"audit_log", "eventstream_log", "recording_segments"}
CHUNK = 2000


def clean(value):
    if isinstance(value, str):
        return "".join(c for c in value if c != "\x00" and not "\ud800" <= c <= "\udfff")
    if isinstance(value, list):
        return [clean(v) for v in value]
    if isinstance(value, dict):
        return {clean(k) if isinstance(k, str) else k: clean(v) for k, v in value.items()}
    return value


async def main(fix: bool, include_big: bool) -> int:
    await Tortoise.init(config=TORTOISE_ORM)
    found = 0
    try:
        for model in Tortoise.apps["models"].values():
            table = model._meta.db_table
            if table in BIG and not include_big:
                continue
            names = [n for n, f in model._meta.fields_map.items()
                     if isinstance(f, (fields.CharField, fields.TextField, fields.JSONField)) and not f.pk]
            if not names:
                continue
            pk = model._meta.pk_attr
            offset = 0
            while True:
                try:
                    rows = await model.all().order_by(pk).offset(offset).limit(CHUNK).values(pk, *names)
                except Exception as e:  # noqa: BLE001 - a row the driver can't even read is itself a finding
                    print(f"{table}: could not read rows {offset}..{offset + CHUNK}: {e}")
                    found += 1
                    break
                for row in rows:
                    bad = {n: row[n] for n in names if bad_text(row[n]) is not None}
                    if not bad:
                        continue
                    found += 1
                    print(f"{table} {pk}={row[pk]}: {', '.join(bad)}")
                    if fix:
                        await model.filter(**{pk: row[pk]}).update(**{n: clean(v) for n, v in bad.items()})
                if len(rows) < CHUNK:
                    break
                offset += CHUNK
    finally:
        await Tortoise.close_connections()
    print(f"{found} value(s) with bad text" + (" cleaned" if fix and found else "") + ".")
    return 1 if found and not fix else 0


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--fix", action="store_true", help="remove the bad characters")
    p.add_argument("--all", action="store_true", help="also scan the big log tables")
    a = p.parse_args()
    sys.exit(asyncio.run(main(a.fix, a.all)))
