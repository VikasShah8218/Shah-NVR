"""Live grid layouts (docs/CUSTOM_GRID_PLAN.md Phase 1): the ready-made list, checks for custom layouts, tile
rectangles, the "big tile" rule and the migration of the old 1 / 4 / 9 / 16 grids. Qt-free, unit-tested.

Same data and rules as the web client (nvr_client/src/features/live/layouts.ts); the built-in list must stay equal to
nvr_client/src/features/live/layouts.builtin.json (tests/test_live_layouts.py checks it).

A layout is {id, name, cols, rows, tiles: [[row, col, rowSpan, colSpan], ...]}, tiles in reading order (top-left
first). A saved view is {id, name, layoutId, tiles: [camera id | None, ...], scope, tour}.
"""

from __future__ import annotations

import secrets

from app.features.live.tour import clean_tour

MAX_TILES = 16
MAX_SIDE = 6  # columns / rows in the editor
MAX_CUSTOM_LAYOUTS = 50
MAX_VIEWS = 100
NAME_MAX = 40
DEFAULT_LAYOUT_ID = "2x2"
VIEW_FALLBACK_LAYOUT_ID = "4x4"  # a view whose layout was deleted opens on 16 tiles (holds any view)
LEGACY_LAYOUTS = {1: "1", 4: "2x2", 9: "3x3", 16: "4x4"}  # grids saved before custom layouts


def _square(n: int) -> list[list[int]]:
    return [[r, c, 1, 1] for r in range(n) for c in range(n)]


BUILTIN_LAYOUTS: list[dict] = [
    {"id": "1", "name": "1", "cols": 1, "rows": 1, "tiles": _square(1)},
    {"id": "2x2", "name": "2 × 2", "cols": 2, "rows": 2, "tiles": _square(2)},
    {"id": "3x3", "name": "3 × 3", "cols": 3, "rows": 3, "tiles": _square(3)},
    {"id": "4x4", "name": "4 × 4", "cols": 4, "rows": 4, "tiles": _square(4)},
    {"id": "1+5", "name": "1 + 5", "cols": 3, "rows": 3, "tiles": [
        [0, 0, 2, 2], [0, 2, 1, 1], [1, 2, 1, 1], [2, 0, 1, 1], [2, 1, 1, 1], [2, 2, 1, 1]]},
    {"id": "1+7", "name": "1 + 7", "cols": 4, "rows": 4, "tiles": [
        [0, 0, 3, 3], [0, 3, 1, 1], [1, 3, 1, 1], [2, 3, 1, 1], [3, 0, 1, 1], [3, 1, 1, 1], [3, 2, 1, 1], [3, 3, 1, 1]]},
    {"id": "2+8", "name": "2 + 8", "cols": 4, "rows": 4, "tiles": [
        [0, 0, 2, 2], [0, 2, 2, 2], [2, 0, 1, 1], [2, 1, 1, 1], [2, 2, 1, 1], [2, 3, 1, 1], [3, 0, 1, 1], [3, 1, 1, 1],
        [3, 2, 1, 1], [3, 3, 1, 1]]},
    {"id": "1+12", "name": "1 + 12", "cols": 4, "rows": 4, "tiles": [
        [0, 0, 1, 1], [0, 1, 1, 1], [0, 2, 1, 1], [0, 3, 1, 1], [1, 0, 1, 1], [1, 1, 2, 2], [1, 3, 1, 1], [2, 0, 1, 1],
        [2, 3, 1, 1], [3, 0, 1, 1], [3, 1, 1, 1], [3, 2, 1, 1], [3, 3, 1, 1]]},
    {"id": "3c", "name": "3 corridor", "cols": 3, "rows": 1, "tiles": [[0, 0, 1, 1], [0, 1, 1, 1], [0, 2, 1, 1]]},
    {"id": "2c+4", "name": "2 corridor + 4", "cols": 4, "rows": 2, "tiles": [
        [0, 0, 2, 1], [0, 1, 2, 1], [0, 2, 1, 1], [0, 3, 1, 1], [1, 2, 1, 1], [1, 3, 1, 1]]},
]
BUILTIN_IDS = frozenset(layout["id"] for layout in BUILTIN_LAYOUTS)


def new_id(prefix: str) -> str:
    """"c-1a2b3c4d" (custom layout) or "v-…" (saved view)."""
    return f"{prefix}-{secrets.token_hex(4)}"


def clean_name(name) -> tuple[str, str]:
    """(name, error): names are 1–40 characters after trimming."""
    text = str(name or "").strip()
    if not text:
        return "", "Enter a name."
    if len(text) > NAME_MAX:
        return "", f"The name can have at most {NAME_MAX} characters."
    return text, ""


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_layout(layout) -> tuple[dict | None, str]:
    """(normalised layout, "") or (None, error). Tiles are sorted into reading order; every cell must be covered by
    exactly one tile (no gaps, no overlaps); 1–16 tiles; 1–6 columns and rows; a name of 1–40 characters."""
    if not isinstance(layout, dict):
        return None, "Not a layout."
    name, error = clean_name(layout.get("name"))
    if error:
        return None, error
    cols, rows = layout.get("cols"), layout.get("rows")
    if not (_is_int(cols) and _is_int(rows) and 1 <= cols <= MAX_SIDE and 1 <= rows <= MAX_SIDE):
        return None, f"Columns and rows must be 1 to {MAX_SIDE}."
    raw = layout.get("tiles")
    if not isinstance(raw, list) or not raw:
        return None, "The layout has no tiles."
    if len(raw) > MAX_TILES:
        return None, f"A layout can have at most {MAX_TILES} tiles (this one has {len(raw)})."
    tiles: list[list[int]] = []
    covered = [[False] * cols for _ in range(rows)]
    for tile in raw:
        if not (isinstance(tile, (list, tuple)) and len(tile) == 4 and all(_is_int(v) for v in tile)):
            return None, "A tile is broken."
        r, c, rs, cs = tile
        if rs < 1 or cs < 1 or r < 0 or c < 0 or r + rs > rows or c + cs > cols:
            return None, "A tile is outside the grid."
        for rr in range(r, r + rs):
            for cc in range(c, c + cs):
                if covered[rr][cc]:
                    return None, "Two tiles overlap."
                covered[rr][cc] = True
        tiles.append([r, c, rs, cs])
    if not all(all(row) for row in covered):
        return None, "Some cells are not part of any tile."
    tiles.sort(key=lambda t: (t[0], t[1]))
    return {"id": str(layout.get("id") or ""), "name": name, "cols": cols, "rows": rows, "tiles": tiles}, ""


def tile_count(layout: dict) -> int:
    return len(layout["tiles"])


def tile_rects(layout: dict) -> list[dict]:
    """Each tile as fractions of the grid area: {x, y, w, h} in 0..1."""
    cols, rows = layout["cols"], layout["rows"]
    return [{"x": c / cols, "y": r / rows, "w": cs / cols, "h": rs / rows} for r, c, rs, cs in layout["tiles"]]


def big_tiles(layout: dict) -> list[bool]:
    """A tile larger than a quarter of the grid plays the main stream (so "1" is main, 2×2 tiles are sub, the big
    tile of 1+5 and the 3 corridor tiles are main)."""
    cells = layout["cols"] * layout["rows"]
    return [rs * cs * 4 > cells for _r, _c, rs, cs in layout["tiles"]]


def find_layout(layouts: list[dict], layout_id: str) -> dict | None:
    return next((layout for layout in layouts if layout["id"] == layout_id), None)


def migrate_layout_id(value, known_ids) -> str:
    """A stored grid layout -> a layout id: old ints 1/4/9/16 (also as text, QSettings may return "4") map to the
    square layouts; an unknown or deleted id falls back to 2×2."""
    text = str(value).strip() if value is not None else ""
    if text.isdigit() and int(text) in LEGACY_LAYOUTS:
        return LEGACY_LAYOUTS[int(text)]
    return text if text in known_ids else DEFAULT_LAYOUT_ID


def clean_custom_layouts(raw) -> list[dict]:
    """Stored custom layouts: keep the valid ones with a "c-" id (unique), at most 50."""
    out: list[dict] = []
    seen: set[str] = set()
    for item in raw if isinstance(raw, list) else []:
        layout, error = validate_layout(item)
        if error or not layout["id"].startswith("c-") or layout["id"] in seen:
            continue
        seen.add(layout["id"])
        out.append(layout)
        if len(out) >= MAX_CUSTOM_LAYOUTS:
            break
    return out


def clean_scope(scope) -> dict | None:
    """A played group / location ({"groupId" | "locationId", "name"}) or None."""
    if isinstance(scope, dict):
        for key in ("groupId", "locationId"):
            if _is_int(scope.get(key)) and scope[key] > 0:
                return {key: scope[key], "name": str(scope.get("name") or "")}
    return None


def clean_tiles(raw, size: int = MAX_TILES) -> list[int | None]:
    tiles = [t if _is_int(t) and t > 0 else None for t in (raw if isinstance(raw, list) else [])][:size]
    return tiles + [None] * (size - len(tiles))


def clean_views(raw) -> list[dict]:
    """Stored saved views: drop broken ones, at most 100."""
    out: list[dict] = []
    seen: set[str] = set()
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        view_id = str(item.get("id") or "")
        name, error = clean_name(item.get("name"))
        if error or not view_id.startswith("v-") or view_id in seen:
            continue
        tiles = item.get("tiles") if isinstance(item.get("tiles"), list) else []
        seen.add(view_id)
        out.append({"id": view_id, "name": name, "layoutId": str(item.get("layoutId") or DEFAULT_LAYOUT_ID),
                    "tiles": clean_tiles(tiles, min(len(tiles), MAX_TILES)), "scope": clean_scope(item.get("scope")),
                    "tour": clean_tour(item.get("tour"))})
        if len(out) >= MAX_VIEWS:
            break
    return out


def layout_for_count(n: int, per_page: int, current: str) -> str:
    """The layout for a list of `n` cameras: the current one when it holds them all, else 2×2 / 3×3 / 4×4."""
    n = min(n, 16)
    if n <= per_page:
        return current
    return "2x2" if n <= 4 else "3x3" if n <= 9 else "4x4"

