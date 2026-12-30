"""Where a link inside the embedded map goes in the desktop app (docs/DESKTOP_MAP_PLAN.md §3.2, D4).

The map is the web map code: its buttons open web paths (/cameras/12, /playback?camera=…, /live?cameras=1,2).
Here each one becomes a desktop page, or a Live action plus the Live page. Pure: tests/test_map_links.py.
"""

from __future__ import annotations

from datetime import datetime
from urllib.parse import parse_qs, urlsplit

LIVE_MAX = 16


def _int(value: str | None) -> int:
    try:
        return int(value or "")
    except ValueError:
        return 0


def _epoch_ms(iso: str | None) -> int:
    """`t=` of a playback link (ISO, often with Z) → epoch ms; 0 = not given / not readable (playback picks)."""
    if not iso:
        return 0
    try:
        return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return 0


def map_path(camera_id: int = 0) -> str:
    """The page's start path: one camera's card, or the map as it was."""
    return f"/map?camera={camera_id}" if camera_id > 0 else "/map"


def desktop_target(path: str) -> dict | None:
    """{page, id, params} for Router.go, plus `live` = {cameras: [...]} | {location, name} to play first.
    None = nothing the desktop has (the map stays as it is)."""
    parts = urlsplit(path)
    route = parts.path.rstrip("/") or "/"
    query = {k: v[0] for k, v in parse_qs(parts.query).items()}
    segs = [s for s in route.split("/") if s]
    if len(segs) == 2 and segs[0] == "cameras" and _int(segs[1]) > 0:
        return {"page": "camera", "id": _int(segs[1]), "params": {}}
    if route == "/cameras":
        return {"page": "cameras", "id": 0, "params": {}}
    if route == "/playback" and _int(query.get("camera")) > 0:
        params: dict = {"camera": _int(query["camera"])}
        if t := _epoch_ms(query.get("t")):
            params["t"] = t
        return {"page": "playback", "id": 0, "params": params}
    if route == "/live":
        if _int(query.get("location")) > 0:
            return {"page": "live", "id": 0, "params": {},
                    "live": {"location": _int(query["location"]), "name": query.get("name") or "Location"}}
        ids = [_int(s) for s in (query.get("cameras") or "").split(",")]
        ids = [i for i in ids if i > 0][:LIVE_MAX]
        return {"page": "live", "id": 0, "params": {}, **({"live": {"cameras": ids}} if ids else {})}
    if route == "/locations":
        return {"page": "locations", "id": 0, "params": {}}
    if route == "/settings":
        return {"page": "settings", "id": 0, "params": {"tab": query["tab"]} if query.get("tab") else {}}
    return None
