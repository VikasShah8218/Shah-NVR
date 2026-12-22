"""Camera tour ("auto jump", docs/CUSTOM_GRID_PLAN.md Phase 2): the grid shows the next cameras every N seconds and
loops forever. Qt-free, a 1:1 port of nvr_client/src/features/live/tour.ts; both are checked against
nvr_client/tests/fixtures/tour_cases.json (tests/test_live_tour.py).

Settings are a plain dict with the web's camelCase keys: source ("all" | "group" | "location" | "list"), groupId,
locationId, ids (the user's order), name (label only), seconds, skipOffline, pauseOnUse.
The clock is a dict too: seconds, secondsLeft, paused ("" | "manual" | "use"), resumeIn, pauseOnUse.
"""

from __future__ import annotations

import math

TOUR_MIN_SECONDS = 10
TOUR_MAX_SECONDS = 600
TOUR_MAX_LIST = 200
TOUR_PRESETS = (10, 30, 60, 120, 300)
SOURCES = ("all", "group", "location", "list")

DEFAULT_TOUR = {"source": "all", "seconds": 60, "skipOffline": True, "pauseOnUse": True}


def _is_int(value) -> bool:
    """JS Number.isInteger: 3 and 3.0 yes, 3.5 / True / "3" no."""
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (isinstance(value, float) and value.is_integer())


def validate_tour(t) -> str | None:
    """Why the settings can't run, or None."""
    if not isinstance(t, dict):
        return "No tour settings."
    seconds = t.get("seconds")
    if not _is_int(seconds) or not TOUR_MIN_SECONDS <= seconds <= TOUR_MAX_SECONDS:
        return f"Time per page must be {TOUR_MIN_SECONDS} seconds to {TOUR_MAX_SECONDS // 60} minutes."
    if not isinstance(t.get("skipOffline"), bool) or not isinstance(t.get("pauseOnUse"), bool):
        return "Broken tour settings."
    source = t.get("source")
    if source == "all":
        return None
    if source == "group":
        return None if _is_int(t.get("groupId")) else "Pick a group."
    if source == "location":
        return None if _is_int(t.get("locationId")) else "Pick a location."
    if source == "list":
        ids = t.get("ids")
        if not isinstance(ids, list) or not ids:
            return "Pick at least one camera."
        if len(ids) > TOUR_MAX_LIST:
            return f"A camera list can have at most {TOUR_MAX_LIST} cameras."
        if not all(_is_int(i) for i in ids):
            return "Broken camera list."
        if len({int(i) for i in ids}) != len(ids):
            return "A camera is in the list twice."
        return None
    return "Pick which cameras the tour shows."


def clean_tour(t) -> dict | None:
    """A clean copy with only the fields of its source (None when not valid)."""
    if validate_tour(t) is not None:
        return None
    out = {"source": t["source"], "seconds": int(t["seconds"]), "skipOffline": t["skipOffline"],
           "pauseOnUse": t["pauseOnUse"]}
    if t["source"] == "group":
        out["groupId"] = int(t["groupId"])
    if t["source"] == "location":
        out["locationId"] = int(t["locationId"])
    if t["source"] == "list":
        out["ids"] = [int(i) for i in t["ids"]]
    if isinstance(t.get("name"), str) and t["name"]:
        out["name"] = t["name"][:80]
    return out


def page_count(total: int, tiles: int) -> int:
    """Pages needed for `total` cameras at `tiles` per page (0 cameras = 0 pages)."""
    return math.ceil(total / tiles) if total > 0 and tiles > 0 else 0


def next_page(page: int, pages: int) -> int:
    """The page after `page`; after the last page back to 1 (0 pages = 0)."""
    if pages <= 0:
        return 0
    return 1 if page >= pages or page < 1 else page + 1


def list_page(ids: list[int], online: list[int] | None, page: int, tiles: int) -> list[int]:
    """Cameras of a hand-picked list on one page, in the user's order (offline ones left out when `online` is given)."""
    on = set(online) if online is not None else None
    shown = [i for i in ids if i in on] if on is not None else list(ids)
    return shown[(page - 1) * tiles: page * tiles]


def list_total(ids: list[int], online: list[int] | None) -> int:
    """Cameras a hand-picked list shows in one loop (for its page count)."""
    return sum(1 for i in ids if i in set(online)) if online is not None else len(ids)


def prefetch_at(seconds: int) -> int:
    """Seconds left on the countdown when the next page is loaded ahead: 10 s, or half the interval under 20 s."""
    return 10 if seconds >= 20 else seconds // 2


def start_clock(seconds: int, pause_on_use: bool) -> dict:
    return {"seconds": seconds, "secondsLeft": seconds, "paused": "", "resumeIn": 0, "pauseOnUse": pause_on_use}


def tick(c: dict) -> tuple[dict, str]:
    """One second passes. Returns (clock, due): "prefetch" = load the next page ahead, "switch" = show it."""
    if c["paused"] == "manual":
        return c, ""
    if c["paused"] == "use":
        resume_in = c["resumeIn"] - 1
        return (dict(c, paused="", resumeIn=0) if resume_in <= 0 else dict(c, resumeIn=resume_in)), ""
    left = c["secondsLeft"] - 1
    if left <= 0:
        return dict(c, secondsLeft=c["seconds"]), "switch"
    return dict(c, secondsLeft=left), "prefetch" if left == prefetch_at(c["seconds"]) else ""


def touch(c: dict) -> dict:
    """The operator used the grid: pause until one full interval passes without use (if the setting is on)."""
    if not c["pauseOnUse"] or c["paused"] == "manual":
        return c
    return dict(c, paused="use", resumeIn=c["seconds"])


def pause(c: dict) -> dict:
    return dict(c, paused="manual", resumeIn=0)


def resume(c: dict) -> dict:
    return dict(c, paused="", resumeIn=0)


def restart(c: dict) -> dict:
    """⏭ or ‹ › while touring: the countdown starts again."""
    return dict(c, secondsLeft=c["seconds"])


def format_left(s: int) -> str:
    """"1:05" / "42 s" for the toolbar."""
    return f"{s // 60}:{s % 60:02d}" if s >= 60 else f"{s} s"


SOURCE_LABEL = {"all": "All cameras", "group": "A group", "location": "A location", "list": "Camera list"}


def tour_label(s: dict | None) -> str:
    """Short name of what a tour shows ("All cameras", the group / location name, "7 cameras")."""
    if not s:
        return ""
    if s.get("source") == "all":
        return "All cameras"
    if s.get("source") == "list":
        return f"{len(s.get('ids') or [])} cameras"
    return s.get("name") or SOURCE_LABEL.get(s.get("source"), "")
