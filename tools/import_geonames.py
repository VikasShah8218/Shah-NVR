"""Import the GeoNames India place list for the map's place search (docs/MAP_M2D_PLAN.md §1.1).

Data: https://download.geonames.org/export/dump/ (CC BY 4.0, "Places © GeoNames" is shown on the map):
IN.zip (the places), admin1CodesASCII.txt (state names), admin2Codes.txt (district names).
Run from central_manager/ (it uses central's .env and database); a re-run replaces the list:

    cd central_manager
    py ../tools/import_geonames.py --download C:\\geonames          # fetch the 3 files there, then import
    py ../tools/import_geonames.py --dir C:\\geonames               # import files already downloaded
    py ../tools/import_geonames.py --dir C:\\geonames --dry-run     # count only

~600k places (~15 MB download), a few minutes. Needs migration 30 (aerich upgrade) first.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import os
import sys
import time
import zipfile
from pathlib import Path

sys.path.insert(0, os.getcwd())  # central_manager/

BASE_URL = "https://download.geonames.org/export/dump/"
FILES = ("IN.zip", "admin1CodesASCII.txt", "admin2Codes.txt")
KEEP_CLASSES = {"P", "A", "S", "T", "H", "L"}
KEEP_A = {"ADM1", "ADM2", "ADM3", "ADM4", "ADMD"}  # areas: only administrative ones
MAX_ALT = 12
BATCH = 5000


def normalize(text: str) -> str:
    from app.places.services import normalize as n

    return n(text)


def read_admin(path: Path, country: str = "IN") -> dict[str, str]:
    """'IN.12' / 'IN.12.620' -> name (ASCII column)."""
    out: dict[str, str] = {}
    with path.open(encoding="utf-8") as f:
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if len(parts) >= 3 and parts[0].startswith(country + "."):
                out[parts[0]] = parts[2] or parts[1]
    return out


def parse_row(line: str, admin1: dict[str, str], admin2: dict[str, str]) -> tuple[tuple, list[tuple]] | None:
    """One GeoNames row -> (place values, [(search, rank)]) or None when not kept."""
    c = line.rstrip("\n").split("\t")
    if len(c) < 15:
        return None
    gid, name, ascii_name, alts, lat, lon, cls, code, cc = c[0], c[1], c[2], c[3], c[4], c[5], c[6], c[7], c[8]
    if cls not in KEEP_CLASSES or (cls == "A" and code not in KEEP_A) or code.endswith("H"):  # H = historical
        return None
    try:
        place = (int(gid), name[:200], code[:10], cls, admin1.get(f"{cc}.{c[10]}", "")[:100],
                 admin2.get(f"{cc}.{c[10]}.{c[11]}", "")[:100], float(lat), float(lon), int(c[14] or 0))
    except ValueError:
        return None
    main = normalize(ascii_name or name)
    if not main:
        return None
    names: dict[str, int] = {main[:200]: 0}
    for alt in alts.split(",")[: MAX_ALT * 3]:
        a = normalize(alt)
        if a and not a.isdigit() and "http" not in alt and len(names) <= MAX_ALT and a not in names:
            names[a[:200]] = 1
    words = main.split(" ")
    for i in range(1, len(words)):  # "lal chowk" -> "chowk"; "pp sangam j1" -> "sangam j1"
        rest = " ".join(words[i:])
        if len(words[i]) >= 3 and rest not in names:
            names[rest[:200]] = 2
    return place, list(names.items())


def rows(zip_bytes: bytes, country: str = "IN"):
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z, z.open(f"{country}.txt") as f:
        for raw in io.TextIOWrapper(f, encoding="utf-8"):
            yield raw


async def download(folder: Path) -> None:
    import httpx

    folder.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(timeout=120, follow_redirects=True) as client:
        for name in FILES:
            print(f"downloading {name} ...", flush=True)
            r = await client.get(BASE_URL + name)
            r.raise_for_status()
            (folder / name).write_bytes(r.content)


async def run(folder: Path, dry_run: bool) -> int:
    for name in FILES:
        if not (folder / name).is_file():
            print(f"missing {folder / name} (use --download)")
            return 2
    admin1 = read_admin(folder / "admin1CodesASCII.txt")
    admin2 = read_admin(folder / "admin2Codes.txt")
    places, names = [], []
    for line in rows((folder / "IN.zip").read_bytes()):
        got = parse_row(line, admin1, admin2)
        if got:
            place, spellings = got
            places.append(place)
            names.extend((place[0], s, rank, place[8]) for s, rank in spellings)
    print(f"{len(places):,} places, {len(names):,} search names")
    if dry_run:
        return 0
    from tortoise import Tortoise

    from database.config import TORTOISE_ORM

    await Tortoise.init(config=TORTOISE_ORM)
    try:
        if Tortoise.get_connection("default").capabilities.dialect == "sqlite":
            await Tortoise.generate_schemas(safe=True)  # quick SQLite test setups have no migrations
        await import_rows(places, names)
    finally:
        await Tortoise.close_connections()
    return 0


async def import_rows(places: list[tuple], names: list[tuple]) -> None:
    """Replace the place list in one transaction (searches see the old list until the end)."""
    from tortoise import Tortoise
    from tortoise.transactions import in_transaction

    conn = Tortoise.get_connection("default")
    pg = conn.capabilities.dialect == "postgres"

    def marks(n: int) -> str:
        return ", ".join(f"${i}" if pg else "?" for i in range(1, n + 1))

    t0 = time.monotonic()
    async with in_transaction() as tx:
        await tx.execute_script('DELETE FROM "geo_place_names"; DELETE FROM "geo_places";')
        sql_p = ('INSERT INTO "geo_places" ("id","name","kind","kind_class","state","district","lat","lon","population") '
                 f"VALUES ({marks(9)})")
        sql_n = f'INSERT INTO "geo_place_names" ("place_id","search","rank","population") VALUES ({marks(4)})'
        for i in range(0, len(places), BATCH):
            await tx.execute_many(sql_p, [list(p) for p in places[i:i + BATCH]])
        for i in range(0, len(names), BATCH):
            await tx.execute_many(sql_n, [list(n) for n in names[i:i + BATCH]])
            if i and i % (BATCH * 40) == 0:
                print(f"  {i:,} names ...", flush=True)
    print(f"imported in {time.monotonic() - t0:.0f} s")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dir", type=Path, help="folder with IN.zip, admin1CodesASCII.txt, admin2Codes.txt")
    g.add_argument("--download", type=Path, help="download the 3 files into this folder, then import")
    ap.add_argument("--dry-run", action="store_true", help="parse and count only")
    a = ap.parse_args()
    if a.download:
        asyncio.run(download(a.download))
    return asyncio.run(run(a.download or a.dir, a.dry_run))


if __name__ == "__main__":
    sys.exit(main())
