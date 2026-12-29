"""Place search (docs/MAP_M2D_PLAN.md §1.2): offline GeoNames list, optional online lookup through central."""
from __future__ import annotations

import asyncio
import math
import re
import time
import unicodedata

import httpx

from app.places.models import GeoPlace, GeoPlaceName
from settings.settings import settings

KINDS = {  # GeoNames feature code -> a word people use; by class below when missing
    "ADM1": "State", "ADM2": "District", "ADM3": "Tehsil", "ADM4": "Block", "ADMD": "Area",
    "PPLC": "Capital", "PPLA": "State capital", "PPLA2": "District HQ", "PPLA3": "Town", "PPLA4": "Town",
    "PPL": "Village / town", "PPLX": "Locality", "PPLL": "Hamlet", "PPLF": "Farm village", "PPLQ": "Abandoned place",
    "PSTP": "Police post", "PSTB": "Border post", "MLTY": "Military area", "INSM": "Military post",
    "SCH": "School", "UNIV": "University", "HSP": "Hospital", "MSQE": "Mosque", "TMPL": "Temple", "SHRN": "Shrine",
    "CH": "Church", "GDR": "Gurdwara", "RSTN": "Railway station", "BUSTN": "Bus station", "AIRP": "Airport",
    "AIRF": "Airfield", "BDG": "Bridge", "DAM": "Dam", "TNL": "Tunnel", "HTL": "Hotel", "MKT": "Market",
    "BLDG": "Building", "GHSE": "Guest house", "RSRT": "Resort", "PRK": "Park", "GRDN": "Garden", "CMTY": "Cemetery",
    "MT": "Mountain", "PK": "Peak", "PASS": "Pass", "VAL": "Valley", "HLL": "Hill", "GLCR": "Glacier",
    "LK": "Lake", "STM": "Stream", "RSV": "Reservoir", "SPNG": "Spring", "AREA": "Area", "FRST": "Forest",
}
CLASS_KINDS = {"P": "Place", "A": "Area", "S": "Spot", "T": "Terrain", "H": "Water", "L": "Area", "R": "Road", "V": "Forest"}

_count_cache: tuple[float, int] = (0.0, 0)


def kind_label(code: str, cls: str) -> str:
    return KINDS.get(code) or CLASS_KINDS.get(cls, "Place")


def normalize(text: str) -> str:
    """Lower-case ASCII, single spaces: what the search column holds."""
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


async def count() -> int:
    """Places installed (cached a minute: the table is large and changes only on import)."""
    global _count_cache
    if time.monotonic() - _count_cache[0] > 60:
        _count_cache = (time.monotonic(), await GeoPlace.all().count())
    return _count_cache[1]


def _km(a_lat: float, a_lon: float, b_lat: float, b_lon: float) -> float:
    k = math.cos(math.radians((a_lat + b_lat) / 2))
    return math.hypot((a_lat - b_lat) * 111.2, (a_lon - b_lon) * 111.2 * k)


async def search(q: str, near: tuple[float, float] | None, limit: int) -> list[dict]:
    term = normalize(q)
    if len(term) < 2:
        return []
    rows = await GeoPlaceName.filter(search__startswith=term).order_by("rank", "-population").limit(400).values(
        "place_id", "search", "rank")
    best: dict[int, int] = {}  # place -> best match score (lower = better)
    for r in rows:
        exact = r["search"] == term
        s = r["rank"] * 2 + (0 if exact else 1)  # exact name 0, name prefix 1, exact alt 2, alt prefix 3, word 4-5
        if s < best.get(r["place_id"], 99):
            best[r["place_id"]] = s
    if not best:
        return []
    places = await GeoPlace.filter(id__in=list(best))
    w, s_, e, n = settings.MAP_DEFAULT_BOUNDS

    def order(p: GeoPlace) -> tuple:
        inside = w <= p.lon <= e and s_ <= p.lat <= n
        dist = _km(near[0], near[1], p.lat, p.lon) if near else 0.0
        return (best[p.id], 0 if inside else 1, -min(p.population, 10_000_000) // 1000, dist)

    places.sort(key=order)
    return [_out(p) for p in places[:limit]]


def _out(p: GeoPlace) -> dict:
    sub = ", ".join(x for x in (p.district if p.district != p.name else "", p.state if p.state != p.name else "") if x)
    return {"id": str(p.id), "name": p.name, "kind": p.kind, "kind_label": kind_label(p.kind, p.kind_class),
            "sub": sub, "lat": p.lat, "lon": p.lon, "source": "offline"}


# ---------------------------------------------------------------- optional online lookup (off by default)
_online_cache: dict[str, tuple[float, list[dict]]] = {}
_online_lock = asyncio.Lock()
_last_call = 0.0


async def search_online(q: str, limit: int) -> list[dict]:
    """Nominatim-compatible lookup through central (the browser never calls it): 1 request / s, 24 h cache."""
    global _last_call
    term = normalize(q)
    if len(term) < 2 or not settings.MAP_GEOCODER_ENABLED or not settings.MAP_GEOCODER_URL:
        return []
    hit = _online_cache.get(term)
    if hit and time.monotonic() - hit[0] < 86_400:
        return hit[1][:limit]
    async with _online_lock:
        wait = 1.0 - (time.monotonic() - _last_call)
        if wait > 0:
            await asyncio.sleep(wait)
        _last_call = time.monotonic()
        async with httpx.AsyncClient(timeout=8, headers={"User-Agent": "Shah-NVR map place search"}) as client:
            r = await client.get(settings.MAP_GEOCODER_URL, params={
                "q": q, "format": "jsonv2", "limit": 10, "countrycodes": "in", "accept-language": "en"})
            r.raise_for_status()
            data = r.json()
    items = []
    for d in data if isinstance(data, list) else []:
        try:
            name = (d.get("name") or d.get("display_name", "").split(",")[0]).strip()
            items.append({"id": f"osm:{d.get('osm_type', '')}{d.get('osm_id', '')}", "name": name,
                          "kind": d.get("type", ""), "kind_label": str(d.get("type", "place")).replace("_", " ").capitalize(),
                          "sub": ", ".join(d.get("display_name", "").split(", ")[1:4]),
                          "lat": float(d["lat"]), "lon": float(d["lon"]), "source": "online"})
        except (KeyError, TypeError, ValueError):
            continue
    if len(_online_cache) > 2000:
        _online_cache.clear()
    _online_cache[term] = (time.monotonic(), items)
    return items[:limit]
