"""LocationTreeStore: the lazy location tree (docs/ESSI-Service-doc/21_HIERARCHY_DESKTOP_PLAN.md; port of nvr_client
LocationTree.tsx). Built like GroupTreeStore (app/features/groups/tree_store.py): a FLAT list model (one row per
visible location / camera / "more" / "loading" line, `depth` for the indent), updated with `sync_items`.

Lists are cached per list key: `n:<parent>` (children of a location, `n:root` = top level) and `c:<node>` (cameras on
that location itself, `location_direct=true`; cameras further down show under their own location). Each expanded
location loads its own lists, 50 at a time; polling reloads only what is on screen and only while `setActive(true)`.
Search: locations by name or code, optionally on one level (`setSearchLevel`).
"""

from __future__ import annotations

import json

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from app.core.api.errors import ApiError
from app.core.context import AppContext
from app.core.list_model import DictListModel
from app.core.poller import Poller
from app.core.store import BaseStore
from app.features.groups.tree import add_keys, parse_expanded, path_ids, toggle_key

ROOT = "root"
PAGE = 50
MAX_RELOAD = 200
SEARCH_DEBOUNCE_MS = 300

TREE_ROLES = [
    "key", "kind", "id", "depth", "name", "code", "levelName", "expanded", "expandable", "childNodes", "camerasDirect",
    "camerasTotal", "status", "enabled", "pathLabel", "path", "listKey", "busy", "parentId", "isLeafLevel",
]
SEARCH_ROLES = ["id", "name", "code", "pathLabel", "path", "levelName", "camerasTotal"]


def _row(key: str, kind: str, depth: int, **values) -> dict:
    row = {"key": key, "kind": kind, "id": 0, "depth": depth, "name": "", "code": "", "levelName": "",
           "expanded": False, "expandable": False, "childNodes": 0, "camerasDirect": 0, "camerasTotal": 0,
           "status": "", "enabled": True, "pathLabel": "", "path": "", "listKey": "", "busy": False, "parentId": 0,
           "isLeafLevel": False}
    row.update(values)
    return row


def reveal_location_keys(path: str, include_self: bool = False) -> list[str]:
    """Keys to expand so the location at `path` is visible (its ancestors, and itself with include_self)."""
    ids = path_ids(path)
    return [f"loc-{i}" for i in (ids if include_self else ids[:-1])]


class LocationTreeStore(BaseStore):
    changed = Signal()
    searchChanged = Signal()

    def __init__(self, ctx: AppContext, *, show_cameras: bool, persist_key: str | None, search_limit: int = 20,
                 parent=None):
        super().__init__(ctx, parent)
        self._show_cameras, self._persist_key, self._search_limit = show_cameras, persist_key, search_limit
        self.model = DictListModel(TREE_ROLES, key="key", parent=self)
        self.search_model = DictListModel(SEARCH_ROLES, parent=self)
        self._lists: dict[str, list[dict]] = {}
        self._totals: dict[str, int] = {}
        self._errors: dict[str, str] = {}
        self._seq: dict[str, int] = {}
        self._pending: set[str] = set()
        self._more_busy: set[str] = set()
        self._generation = 0
        self._visible_lists: list[str] = []
        self._expanded: list[str] = self._read_expanded()
        self._active = False
        self._search = ""
        self._query = ""
        self._level = ""
        self._search_total = 0
        self._search_seq = 0
        self._debounce = QTimer(self, singleShot=True, interval=SEARCH_DEBOUNCE_MS)
        self._debounce.timeout.connect(self._apply_search)
        self._poller = Poller(self.refresh, ctx.prefs.pollSeconds, self)
        ctx.prefs.pollSecondsChanged.connect(lambda: self._poller.set_interval(ctx.prefs.pollSeconds))
        ctx.centralChanged.connect(self._central_changed)

    # ------------------------------------------------------------------ expanded keys (remembered)
    def _read_expanded(self) -> list[str]:
        return parse_expanded(self.ctx.prefs.group_tree_expanded(self._persist_key)) if self._persist_key else []

    def _save_expanded(self) -> None:
        if self._persist_key:
            self.ctx.prefs.save_group_tree_expanded(self._persist_key, json.dumps(self._expanded))

    # ------------------------------------------------------------------ loading
    def _request(self, list_key: str, limit: int, offset: int):
        kind, parent = list_key.split(":", 1)
        if kind == "n":
            rows, total = self.api.locations(parent_id=None if parent == ROOT else int(parent), limit=limit,
                                             offset=offset)
        else:
            rows, total = self.api.camera_options(limit=limit, offset=offset, location_node_id=int(parent),
                                                  location_direct=True)
        return [r.to_qml() for r in rows], total

    def _load(self, list_key: str) -> None:
        if list_key in self._pending:
            return
        self._pending.add(list_key)
        seq = self._seq[list_key] = self._seq.get(list_key, 0) + 1
        generation = self._generation
        limit = min(MAX_RELOAD, max(PAGE, len(self._lists.get(list_key, []))))

        def current() -> bool:
            return generation == self._generation and seq == self._seq.get(list_key)

        def ok(result):
            if not current():
                return
            self._pending.discard(list_key)
            self._lists[list_key], self._totals[list_key] = result
            self._errors.pop(list_key, None)
            self._rebuild()

        def err(exc: Exception):
            if not current():
                return
            self._pending.discard(list_key)
            self._failed(list_key, exc)

        self.fetch(f"{list_key}#{generation}.{seq}", lambda: self._request(list_key, limit, 0), ok,
                   track_error=list_key == f"n:{ROOT}", on_err=err)

    def _failed(self, list_key: str, exc: Exception) -> None:
        parent = list_key.split(":", 1)[1]
        if isinstance(exc, ApiError) and exc.status == 404 and parent != ROOT:
            # the location was deleted elsewhere: forget it
            self._expanded = [k for k in self._expanded if k != f"loc-{parent}"]
            self._save_expanded()
            for key in (f"n:{parent}", f"c:{parent}"):
                self._lists.pop(key, None)
                self._totals.pop(key, None)
        elif list_key not in self._lists:
            self._errors[list_key] = str(exc)
        self._rebuild()

    @Slot(str)
    def loadMore(self, list_key: str) -> None:
        shown = self._lists.get(list_key, [])
        if list_key in self._more_busy or len(shown) >= self._totals.get(list_key, 0):
            return
        self._more_busy.add(list_key)
        seq, generation, offset = self._seq.get(list_key, 0), self._generation, len(shown)
        self._rebuild()

        def ok(result):
            self._more_busy.discard(list_key)
            if generation == self._generation and seq == self._seq.get(list_key):
                rows, total = result
                known = {r["id"] for r in self._lists.get(list_key, [])}
                self._lists[list_key] = self._lists.get(list_key, []) + [r for r in rows if r["id"] not in known]
                self._totals[list_key] = total
            self._rebuild()

        def err(exc: Exception):
            self._more_busy.discard(list_key)
            self.ctx.toasts.error(str(exc))
            self._rebuild()

        self.fetch(f"more-{list_key}-{offset}", lambda: self._request(list_key, PAGE, offset), ok,
                   track_error=False, on_err=err)

    @Slot()
    def refresh(self) -> None:
        if not self._visible_lists:
            self._rebuild()
            return
        for list_key in self._visible_lists:
            self._load(list_key)

    @Slot()
    def invalidate(self) -> None:
        """Something changed (location added / moved / deleted, cameras placed): forget hidden lists, reload shown."""
        for key in list(self._lists):
            if key not in self._visible_lists:
                self._lists.pop(key)
                self._totals.pop(key, None)
        self._errors.clear()
        self.refresh()

    def _central_changed(self) -> None:
        self._generation += 1
        for d in (self._lists, self._totals, self._errors):
            d.clear()
        self._pending.clear()
        self._more_busy.clear()
        self._visible_lists = []
        self._rebuild()
        if self._query or self._level:
            self._run_search()

    # ------------------------------------------------------------------ the flat rows
    def _rebuild(self) -> None:
        rows: list[dict] = []
        need: list[str] = []
        self._walk_nodes(ROOT, 0, rows, need)
        self._visible_lists = need
        self.model.sync_items(rows)
        self.changed.emit()
        for list_key in need:
            if list_key not in self._lists and list_key not in self._errors:
                self._load(list_key)

    def _placeholder(self, list_key: str, depth: int, rows: list[dict]) -> None:
        if list_key in self._errors:
            rows.append(_row(f"err:{list_key}", "error", depth, name=self._errors[list_key], listKey=list_key))
        else:
            rows.append(_row(f"loading:{list_key}", "loading", depth, name="Loading…", listKey=list_key))

    def _more(self, list_key: str, depth: int, what: str, rows: list[dict]) -> None:
        shown, total = len(self._lists[list_key]), self._totals.get(list_key, 0)
        if shown < total:
            busy = list_key in self._more_busy
            rows.append(_row(f"more:{list_key}", "more", depth, listKey=list_key, busy=busy,
                             name="Loading…" if busy else f"More {what} ({shown} of {total})"))

    def _walk_nodes(self, parent: str, depth: int, rows: list[dict], need: list[str]) -> None:
        list_key = f"n:{parent}"
        need.append(list_key)
        if list_key not in self._lists:
            self._placeholder(list_key, depth, rows)
            return
        for n in self._lists[list_key]:
            key = f"loc-{n['id']}"
            has_cameras = self._show_cameras and n["cameras_direct"] > 0
            expandable = n["child_nodes"] > 0 or has_cameras
            is_open = expandable and key in self._expanded
            rows.append(_row(
                f"n:{n['id']}", "location", depth, id=n["id"], name=n["name"], code=n.get("code") or "",
                levelName=n.get("level_name") or "", expanded=is_open, expandable=expandable,
                childNodes=n["child_nodes"], camerasDirect=n["cameras_direct"], camerasTotal=n["cameras_total"],
                pathLabel=n.get("path_label") or "", path=n.get("path") or "", parentId=n.get("parent_id") or 0,
                isLeafLevel=bool(n.get("is_leaf_level")),
            ))
            if is_open:
                if n["child_nodes"] > 0:
                    self._walk_nodes(str(n["id"]), depth + 1, rows, need)
                if has_cameras:
                    self._walk_cameras(str(n["id"]), depth + 1, rows, need)
        if parent == ROOT and not self._lists[list_key]:
            rows.append(_row("empty:root", "empty", depth, name="No locations yet", listKey=list_key))
        self._more(list_key, depth, "locations", rows)

    def _walk_cameras(self, parent: str, depth: int, rows: list[dict], need: list[str]) -> None:
        list_key = f"c:{parent}"
        need.append(list_key)
        if list_key not in self._lists:
            self._placeholder(list_key, depth, rows)
            return
        for c in self._lists[list_key]:
            rows.append(_row(f"c:{parent}:{c['id']}", "camera", depth, id=c["id"], name=c["name"],
                             status=c.get("status", "UNKNOWN"), enabled=c.get("enabled", True),
                             pathLabel=c.get("location_path") or ""))
        self._more(list_key, depth, "cameras", rows)

    # ------------------------------------------------------------------ expand / collapse
    @Slot(str)
    def toggle(self, key: str) -> None:
        """Expand / collapse a location (key = "loc-<id>")."""
        opening = key not in self._expanded
        self._expanded = toggle_key(self._expanded, key)
        self._save_expanded()
        self._rebuild()
        if opening and key.startswith("loc-"):
            node = key[4:]
            for list_key in (f"n:{node}", f"c:{node}"):
                if list_key in self._lists:
                    self._load(list_key)

    @Slot(str)
    @Slot(str, bool)
    def reveal(self, path: str, include_self: bool = False) -> None:
        self._expanded = add_keys(self._expanded, reveal_location_keys(path, include_self))
        self._save_expanded()
        self._rebuild()

    @Slot()
    def collapseAll(self) -> None:
        self._expanded = []
        self._save_expanded()
        self._rebuild()

    @Slot(bool)
    def setActive(self, active: bool) -> None:
        if active == self._active:
            return
        self._active = active
        if active:
            self._poller.start()
        else:
            self._poller.stop()

    # ------------------------------------------------------------------ search (name or code, any level / one level)
    @Slot(str)
    def setSearch(self, text: str) -> None:
        if text != self._search:
            self._search = text
            self.searchChanged.emit()
            self._debounce.start()

    @Slot(str)
    def setSearchLevel(self, level_key: str) -> None:
        if level_key != self._level:
            self._level = level_key
            self.searchChanged.emit()
            self._run_search()

    @Slot()
    def resetSearch(self) -> None:
        self._debounce.stop()
        self._search = self._query = self._level = ""
        self._run_search()

    def _apply_search(self) -> None:
        query = self._search.strip()
        if query != self._query:
            self._query = query
            self.searchChanged.emit()
            self._run_search()

    def _run_search(self) -> None:
        self._search_seq += 1
        seq, query, level = self._search_seq, self._query, self._level
        if not query and not level:
            self._search_total = 0
            self.search_model.set_items([])
            self.searchChanged.emit()
            return

        def load():
            rows, total = self.api.location_search(query, level or None, limit=self._search_limit)
            return [{"id": n.id, "name": n.name, "code": n.code or "", "pathLabel": n.path_label, "path": n.path,
                     "levelName": n.level_name, "camerasTotal": n.cameras_total} for n in rows], total

        def ok(result):
            if seq == self._search_seq:
                rows, self._search_total = result
                self.search_model.set_items(rows)
                self.searchChanged.emit()

        self.fetch(f"search-{seq}", load, ok, track_error=False, on_err=lambda exc: self.ctx.toasts.error(str(exc)))

    # ------------------------------------------------------------------ properties
    listModel = Property(QObject, lambda self: self.model, constant=True)
    searchModel = Property(QObject, lambda self: self.search_model, constant=True)
    searchTotal = Property(int, lambda self: self._search_total, notify=searchChanged)
    search = Property(str, lambda self: self._search, notify=searchChanged)
    query = Property(str, lambda self: self._query, notify=searchChanged)
    searchLevel = Property(str, lambda self: self._level, notify=searchChanged)
    searching = Property(bool, lambda self: bool(self._query or self._level), notify=searchChanged)
    empty = Property(bool, lambda self: f"n:{ROOT}" in self._lists and not self._lists[f"n:{ROOT}"], notify=changed)


# One QML singleton per use (each keeps its own expanded state).
class LiveLocationsStore(LocationTreeStore):
    """Live View sidebar: locations and the cameras on them."""

    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(ctx, show_cameras=True, persist_key="loc-live", search_limit=8, parent=parent)


class ManageLocationsStore(LocationTreeStore):
    """Locations page tree: locations only."""

    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(ctx, show_cameras=False, persist_key="loc-manage", search_limit=30, parent=parent)


class PickerLocationsStore(LocationTreeStore):
    """LocationPicker popups (one open at a time): locations only, nothing remembered."""

    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(ctx, show_cameras=False, persist_key=None, parent=parent)
