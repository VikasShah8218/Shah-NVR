"""LiveStore: the Live View grid (layout + which camera is in which tile, remembered between runs)
and the live stream URLs for each camera on view (refreshed every 15 s so a camera that moves to
another media node reconnects to the new node). URL choice per protocol: features/live/sources.py.

Grid pages (docs/PAGINATION_PLAN.md): ‹ › fill the grid with the next 4 / 9 / 16 enabled cameras (by name).
Only the cameras on view are loaded in full (CamerasStore.track), never the whole camera list.

Play group (docs/GROUPING_PLAN.md): `playGroup(id, name)` sets a scope; ‹ › then page through that group's
cameras (its whole subtree). The scope is remembered; a deleted group clears it.

Custom grids (docs/CUSTOM_GRID_PLAN.md Phase 1): the grid has a layout id (ready-made or the user's own, see
features/live/layouts.py); `tileRects` place the 16 fixed QML tiles, `bigTiles` pick the main stream. Saved views =
layout + the camera in each tile + the played group / location; opening one never changes it ("Update view" does).
Custom layouts and views are kept per signed-in user (Preferences).

Camera tour (Phase 2): startTour(settings) pages through all cameras / a group / a location / a hand-picked list
every N seconds, forever (features/live/tour.py). A manual change of the grid stops it; using the grid pauses it.

Pop-out windows (Phase 3): one LiveStore per window. `slot` 0 = the main window (the old preference keys), 2–5 =
pop-out windows with their own `live/screen<n>/…` keys. Custom layouts, views and the last tour settings are shared
by all windows of a user (`sharedSaved` → ScreensStore → `reloadShared` on the others). `takeGrid` / `loadGrid`
move a grid between windows (features/live/screens.py).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Property, QStandardPaths, QTimer, Signal, Slot

from app.core.api.errors import ApiError
from app.core.context import AppContext
from app.core.paging import page_count
from app.core.poller import Poller
from app.core.store import BaseStore
from app.features.live import layouts as lay
from app.features.live import tour as tours
from app.features.live.sources import pick_sources, streams_by_profile
from app.features.cameras.store import CamerasStore
from app.features.nodes.store import NodesStore



def _scope_params(scope: dict | None) -> dict:
    """A played group (with sub-groups) or location (with everything below it); an older saved scope has groupId."""
    if not scope:
        return {}
    if scope.get("locationId"):
        return {"location_node_id": scope["locationId"]}
    return {"group_id": scope["groupId"], "recursive": True}


def _from_qml(value):
    """A JS object from QML as plain Python: JS numbers may arrive as floats (3.0 -> 3)."""
    if hasattr(value, "toVariant"):
        value = value.toVariant()
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {k: _from_qml(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_from_qml(v) for v in value]
    return value


def _scope_key(scope: dict | None) -> str:
    if not scope:
        return "all"
    return f"loc{scope['locationId']}" if scope.get("locationId") else f"grp{scope['groupId']}"


class LiveStore(BaseStore):
    gridChanged = Signal()
    urlsChanged = Signal()
    audioChanged = Signal()
    pagesChanged = Signal()
    layoutsChanged = Signal()
    viewsChanged = Signal()
    tourChanged = Signal()
    tourTick = Signal()
    sharedSaved = Signal()  # custom layouts or views changed: the other Live windows re-read them
    audioTaken = Signal()  # this window turned a tile's sound on: the others mute (one tile with sound, D11)

    def __init__(self, ctx: AppContext, cameras: CamerasStore, nodes: NodesStore, parent=None, slot: int = 0):
        super().__init__(ctx, parent)
        self._cameras, self._nodes = cameras, nodes
        self._slot = slot
        self._custom_layouts: list[dict] = ctx.prefs.custom_layouts()
        self._views: list[dict] = ctx.prefs.live_views()
        self._view_id = ""  # the saved view last opened ("Update view" writes the grid into it)
        self._layout_id, self._tiles = self._prefs_layout()
        self._selected = 0
        self._urls: dict[int, dict] = {}  # camera id -> {profile: {"rtsp": ..., "hls": ...}}
        self._url_errors: dict[int, str] = {}
        self._urls_revision = 0  # bumped on every URL change so QML bindings calling sources() re-run
        self._active_audio_camera_id = 0
        self._grid_total: int | None = None  # enabled cameras (for "Page 2 / 63")
        self._grid_page = 0  # 0 = the grid was filled by hand
        self._paging = False
        self._scope: dict | None = self._prefs_scope()  # {"groupId", "name"}: grid pages run in this group
        # camera tour: settings while running (None = off), countdown clock, pages, the page loaded ahead
        self._tour: dict | None = None
        self._last_tour: dict | None = ctx.prefs.live_tour()
        self._last_skip = True
        self._clock = tours.start_clock(60, True)
        self._tour_page = self._tour_pages = 0
        self._tour_total: int | None = None
        self._tour_online: list[int] | None = None  # hand-picked list: who is online this loop
        self._tour_next = None  # (page, ids, total, online) loaded ahead
        self._tour_due = False  # a switch passed while hidden
        self._tour_hidden = False
        self._tour_failures = 0
        self._tour_error = ""
        self._tour_token = 0  # bumped on start / stop: answers of an older tour are dropped
        self._tour_timer = QTimer(self)
        self._tour_timer.setInterval(1000)
        self._tour_timer.timeout.connect(self._tour_tick)
        self.urlsChanged.connect(self._bump_revision)
        self.gridChanged.connect(self._track_tiles)
        self._poller = Poller(self.refresh, 15, self)
        self._active = True  # a closed pop-out window's store is kept for reuse but does nothing
        ctx.centralChanged.connect(self._reload_grid)  # another user / server: their own saved grid
        ctx.centralChanged.connect(self.refresh)
        if slot:
            self.viewsChanged.connect(self._save_extra)
            self.tourChanged.connect(self._save_extra)
        self._track_tiles()
        self._poller.start()

    # ------------------------------------------------------------------ preferences of this window
    def _prefs_layout(self):
        return self.ctx.prefs.live_layout(self._slot) if self._slot else self.ctx.prefs.live_layout()

    def _prefs_scope(self):
        return self.ctx.prefs.live_scope(self._slot) if self._slot else self.ctx.prefs.live_scope()

    def _save_scope(self) -> None:
        if self._slot:
            self.ctx.prefs.save_live_scope(self._scope, self._slot)
        else:
            self.ctx.prefs.save_live_scope(self._scope)

    def _save_extra(self) -> None:
        """A pop-out window remembers its view and running tour, so a restart brings them back (D10)."""
        if self._slot and self._active:
            self.ctx.prefs.save_live_screen_extra(self._slot, self._view_id, dict(self._tour) if self._tour else None)

    slot = Property(int, lambda self: self._slot, constant=True)

    def _reload_grid(self) -> None:
        if not self._active:  # a closed pop-out window: activate() reads the grid when it opens again
            return
        self.stopTour()  # another user / server
        self._last_tour = self.ctx.prefs.live_tour()
        customs, views = self.ctx.prefs.custom_layouts(), self.ctx.prefs.live_views()
        if (customs, views) != (self._custom_layouts, self._views):
            self._custom_layouts, self._views, self._view_id = customs, views, ""
            self.layoutsChanged.emit()
            self.viewsChanged.emit()
        layout_id, tiles = self._prefs_layout()
        scope = self._prefs_scope()
        if (layout_id, tiles, scope) == (self._layout_id, self._tiles, self._scope):
            return
        self._layout_id, self._tiles, self._scope = layout_id, tiles, scope
        self._selected = 0
        self._urls.clear()
        self._url_errors.clear()
        self._grid_total, self._grid_page = None, 0
        self.gridChanged.emit()
        self.urlsChanged.emit()
        self.pagesChanged.emit()

    def _track_tiles(self) -> None:
        key = f"live{self._slot}" if self._slot else "live"
        self._cameras.track(key, [t for t in self._tiles[: self._n()] if t] if self._active else [])

    # ------------------------------------------------------------------ live URLs
    @Slot()
    def refresh(self) -> None:
        if not self._active or not self.allowed(1):  # Perm.LIVE; polls in the background
            return
        for camera_id in {t for t in self._tiles if t}:
            self.ensureUrls(camera_id, force=True)
        scope = self._scope
        self.fetch("grid-total", lambda: self._count(scope), lambda total: self._set_grid_total(total, scope),
                   track_error=False, on_err=lambda exc: self._grid_total_failed(exc, scope))

    def _count(self, scope: dict | None) -> int:
        return self.api.camera_options(enabled=True, limit=1, **_scope_params(scope))[1]

    def _set_grid_total(self, total: int, scope: dict | None = None) -> None:
        if scope != self._scope:
            return  # the scope changed while counting
        if total != self._grid_total:
            self._grid_total = total
            self.pagesChanged.emit()

    def _grid_total_failed(self, exc: Exception, scope: dict | None) -> None:
        if scope and scope == self._scope and isinstance(exc, ApiError) and exc.status == 404:
            self.ctx.toasts.info(f'"{scope["name"]}" no longer exists: showing all cameras')
            self.clearScope()

    @Slot(int)
    @Slot(int, bool)
    def ensureUrls(self, camera_id: int, force: bool = False) -> None:
        if not camera_id or (camera_id in self._urls and not force):
            return

        def ok(live: dict):
            self._urls[camera_id] = streams_by_profile(live)
            self._url_errors.pop(camera_id, None)
            self.urlsChanged.emit()

        def err(exc: Exception):
            self._url_errors[camera_id] = str(exc)
            self.urlsChanged.emit()

        def load():
            camera = self._cameras.byId(camera_id) or self.api.camera(camera_id).to_qml()
            node_id = (camera.get("assignment") or {}).get("node_id")
            access = self._nodes.access(node_id) if node_id else "lan"
            return self.api.live(camera_id, access).to_qml()

        self.fetch(f"live-{camera_id}", load, ok, track_error=False, on_err=err)

    def _bump_revision(self) -> None:
        self._urls_revision += 1

    urlsRevision = Property(int, lambda self: self._urls_revision, notify=urlsChanged)

    @Slot(int, str, str, result="QVariant")
    def sources(self, camera_id: int, profile: str, protocol: str):
        """{source, fallback, protocol, rtsp, error} for one tile. Bind on `urlsRevision` to re-evaluate."""
        return pick_sources(self._urls.get(camera_id), profile, protocol, self._url_errors.get(camera_id, ""))

    # ------------------------------------------------------------------ grid
    def _all_layouts(self) -> list[dict]:
        return lay.BUILTIN_LAYOUTS + self._custom_layouts

    def _current(self) -> dict:
        return (lay.find_layout(self._all_layouts(), self._layout_id)
                or lay.find_layout(lay.BUILTIN_LAYOUTS, lay.DEFAULT_LAYOUT_ID))

    def _n(self) -> int:
        """Tiles of the current layout (= the ‹ › page size)."""
        return lay.tile_count(self._current())

    def _save(self) -> None:
        if self._slot:
            self.ctx.prefs.save_live_layout(self._layout_id, self._tiles, self._slot)
        else:
            self.ctx.prefs.save_live_layout(self._layout_id, self._tiles)
        self.gridChanged.emit()
        self.pagesChanged.emit()  # a manual change ends the grid page

    def _apply_layout(self, layout_id: str) -> None:
        self._layout_id = layout_id
        self._grid_page = 0
        self._selected = min(self._selected, self._n() - 1)
        for camera_id in self._tiles[: self._n()]:
            if camera_id:
                self.ensureUrls(camera_id)
        self._save()

    @Slot(str)
    def setLayoutId(self, layout_id: str) -> None:
        if lay.find_layout(self._all_layouts(), layout_id):
            self._stop_tour_for_edit()
            self._view_id = ""
            self.viewsChanged.emit()
            self._apply_layout(layout_id)

    @Slot(int)
    def select(self, index: int) -> None:
        self._selected = index
        self.touch()
        self.gridChanged.emit()

    @Slot(int)
    @Slot(int, int)
    def place(self, camera_id: int, index: int = -1) -> None:
        """Put a camera in a tile: the given one, else the selected one if empty, else the first empty one."""
        self._stop_tour_for_edit()
        visible = self._tiles[: self._n()]
        if index < 0:
            index = self._selected if visible[self._selected] is None else next(
                (i for i, t in enumerate(visible) if t is None), self._selected)
        self._tiles[index] = camera_id
        self._selected = min(self._n() - 1, index + 1)
        self._grid_page = 0
        self.ensureUrls(camera_id)
        self._save()

    @Slot(int)
    def clearTile(self, index: int) -> None:
        self.touch()
        if self._tiles[index] == self._active_audio_camera_id:
            self.muteAll()
        self._tiles[index] = None
        self._save()

    @Slot()
    def clearAll(self) -> None:
        self._stop_tour_for_edit()
        self.muteAll()
        self._tiles = [None] * 16
        self._grid_page = 0
        self._save()

    # ------------------------------------------------------------------ grid pages
    def _grid_pages(self) -> int:
        return page_count(self._grid_total or 0, self._n())

    @Slot(int)
    def showGridPage(self, page: int) -> None:
        """Fill the grid with page `page` of the enabled cameras (or of the played group; wraps around)."""
        if self._paging or not self._grid_total:
            return
        self._show_page((page - 1) % self._grid_pages() + 1, self._scope)

    @Slot(int, str)
    def playGroup(self, group_id: int, name: str) -> None:
        """Fill the grid with the first page of a group's enabled cameras (sub-groups included)."""
        if group_id > 0 and not self._paging:
            self._stop_tour_for_edit()
            self._show_page(1, {"groupId": group_id, "name": name})

    @Slot(int, str)
    def playLocation(self, node_id: int, name: str) -> None:
        """Fill the grid with the first page of a location's enabled cameras (everything below it included)."""
        if node_id > 0 and not self._paging:
            self._stop_tour_for_edit()
            self._show_page(1, {"locationId": node_id, "name": name})

    @Slot("QVariantList")
    def playCameras(self, ids) -> None:
        """Fill the grid with these cameras (from the map: a pole, the nearest cameras, cameras along a line). A layout
        that shows them all is picked when the current one is too small (the same rule as the web Live page)."""
        cams = [int(i) for i in ids or [] if int(i) > 0][:16]
        if not cams:
            return
        self._stop_tour_for_edit()
        layout_id = lay.layout_for_count(len(cams), self._n(), self._layout_id)
        if layout_id != self._layout_id:
            self._layout_id = layout_id
        self._view_id = ""
        self.viewsChanged.emit()
        if self._scope is not None:
            self._scope = None
            self._save_scope()
        self._grid_total = None
        self._apply_ids(cams, 0)

    @Slot()
    def clearScope(self) -> None:
        if self._scope is not None:
            self._scope = None
            self._grid_total = None
            self._grid_page = 0
            self._save_scope()
            self.pagesChanged.emit()
            self.refresh()

    def _show_page(self, target: int, scope: dict | None) -> None:
        layout_id, layout = self._layout_id, self._n()
        self._paging = True
        self.pagesChanged.emit()

        def ok(result):
            rows, total = result
            self._paging = False
            if total == 0:
                self.ctx.toasts.info(f'No enabled cameras in {scope["name"]}' if scope else "No enabled cameras")
                self.pagesChanged.emit()
                return
            if scope != self._scope:
                self._scope = scope
                self._save_scope()
            self._grid_total = total
            if layout_id == self._layout_id:
                self._apply_ids([r["id"] for r in rows], target)
            self.pagesChanged.emit()

        def err(exc):
            self._paging = False
            self.pagesChanged.emit()
            self.ctx.toasts.error(str(exc))

        def load():
            rows, total = self.api.camera_options(enabled=True, limit=layout, offset=(target - 1) * layout,
                                                  **_scope_params(scope))
            return [r.to_qml() for r in rows], total

        self.fetch(f"grid-page-{_scope_key(scope)}-{target}-{layout_id}", load, ok, track_error=False, on_err=err)

    def _apply_ids(self, ids: list[int], page: int) -> None:
        """Fill the grid with these cameras in tile order (‹ › pages and the tour)."""
        self.muteAll()
        self._tiles = list(ids)[:16] + [None] * (16 - min(16, len(ids)))
        self._selected = 0
        self._grid_page = page
        for camera_id in self._tiles[: self._n()]:
            if camera_id:
                self.ensureUrls(camera_id)
        self._save()

    @Slot()
    def nextGridPage(self) -> None:
        if self._tour is not None:
            return self._tour_jump(self._tour_page + 1)
        self.showGridPage(self._grid_page + 1 if self._grid_page else 1)

    @Slot()
    def prevGridPage(self) -> None:
        if self._tour is not None:
            return self._tour_jump(self._tour_page - 1 if self._tour_page > 1 else max(1, self._tour_pages))
        self.showGridPage(self._grid_page - 1 if self._grid_page else self._grid_pages())

    gridTotal = Property(int, lambda self: self._grid_total if self._grid_total is not None else -1, notify=pagesChanged)
    gridPage = Property(int, lambda self: self._grid_page, notify=pagesChanged)
    gridPages = Property(int, lambda self: self._grid_pages(), notify=pagesChanged)
    gridPaging = Property(bool, lambda self: self._paging, notify=pagesChanged)
    scopeId = Property(int, lambda self: (self._scope.get("groupId") or self._scope.get("locationId") or 0)
                       if self._scope else 0, notify=pagesChanged)
    scopeKind = Property(str, lambda self: ("location" if self._scope.get("locationId") else "group")
                         if self._scope else "", notify=pagesChanged)
    scopeName = Property(str, lambda self: self._scope["name"] if self._scope else "", notify=pagesChanged)

    layoutId = Property(str, lambda self: self._current()["id"], notify=gridChanged)
    layoutName = Property(str, lambda self: self._current()["name"], notify=gridChanged)
    tileCount = Property(int, lambda self: self._n(), notify=gridChanged)
    tileRects = Property("QVariantList", lambda self: lay.tile_rects(self._current()), notify=gridChanged)
    bigTiles = Property("QVariantList", lambda self: lay.big_tiles(self._current()), notify=gridChanged)
    selected = Property(int, lambda self: self._selected, notify=gridChanged)
    tiles = Property("QVariantList", lambda self: self._tiles[: self._n()], notify=gridChanged)
    onView = Property("QVariantList", lambda self: [t for t in self._tiles[: self._n()] if t], notify=gridChanged)

    # ------------------------------------------------------------------ custom layouts
    def _save_custom_layouts(self) -> None:
        self.ctx.prefs.save_custom_layouts(self._custom_layouts)
        self.layoutsChanged.emit()
        self.sharedSaved.emit()

    @Slot("QVariant", result=str)
    def saveLayout(self, raw) -> str:
        """Save a layout from the editor: an existing custom id updates it, anything else makes a new one. The saved
        layout becomes the grid's layout. Returns "" or the error to show."""
        layout, error = lay.validate_layout(_from_qml(raw))
        if error:
            return error
        self._stop_tour_for_edit()
        index = next((i for i, c in enumerate(self._custom_layouts) if c["id"] == layout["id"]), -1)
        if index < 0:
            if len(self._custom_layouts) >= lay.MAX_CUSTOM_LAYOUTS:
                return f"You can keep at most {lay.MAX_CUSTOM_LAYOUTS} layouts. Delete one first."
            layout["id"] = lay.new_id("c")
            self._custom_layouts.append(layout)
        else:
            self._custom_layouts[index] = layout
        self._save_custom_layouts()
        self._view_id = ""
        self.viewsChanged.emit()
        self._apply_layout(layout["id"])  # an edited current layout keeps its cameras by tile number
        return ""

    @Slot(str)
    def deleteLayout(self, layout_id: str) -> None:
        """Only the user's own layouts; views using it then open on 4 × 4."""
        if not any(c["id"] == layout_id for c in self._custom_layouts):
            return
        self._custom_layouts = [c for c in self._custom_layouts if c["id"] != layout_id]
        self._save_custom_layouts()
        if self._layout_id == layout_id:
            self._stop_tour_for_edit()
            self._apply_layout(lay.DEFAULT_LAYOUT_ID)

    @Slot(str, result=int)
    def viewsUsingLayout(self, layout_id: str) -> int:
        return sum(1 for v in self._views if v["layoutId"] == layout_id)

    @Slot(str, result="QVariant")
    def layoutById(self, layout_id: str):
        layout = lay.find_layout(self._all_layouts(), layout_id)
        return dict(layout, custom=layout_id.startswith("c-")) if layout else None

    layouts = Property("QVariantList", lambda self: [dict(layout, custom=layout["id"].startswith("c-"))
                                                     for layout in self._all_layouts()], notify=layoutsChanged)
    maxCustomLayouts = Property(int, lambda self: lay.MAX_CUSTOM_LAYOUTS, constant=True)

    # ------------------------------------------------------------------ saved views
    def _save_views(self) -> None:
        self.ctx.prefs.save_live_views(self._views)
        self.viewsChanged.emit()
        self.sharedSaved.emit()

    def _view(self, view_id: str) -> dict | None:
        return next((v for v in self._views if v["id"] == view_id), None)

    def _grid_as_view(self) -> dict:
        return {"layoutId": self._layout_id, "tiles": self._tiles[: self._n()],
                "scope": dict(self._scope) if self._scope else None}

    @Slot(str)
    def openView(self, view_id: str) -> None:
        """Show a saved view: its layout (4 × 4 if that layout was deleted), cameras and played group. A view saved
        with a tour starts that tour (D17)."""
        view = self._view(view_id)
        if not view:
            return
        self._stop_tour_for_edit()
        layout_id = view["layoutId"] if lay.find_layout(self._all_layouts(), view["layoutId"]) \
            else lay.VIEW_FALLBACK_LAYOUT_ID
        self.muteAll()
        self._view_id = view_id
        self.viewsChanged.emit()
        self._tiles = lay.clean_tiles(view["tiles"])
        if view["scope"] != self._scope:
            self._scope = dict(view["scope"]) if view["scope"] else None
            self._save_scope()
            self._grid_total = None
            self.refresh()
        self._selected = 0
        self._apply_layout(layout_id)
        if view.get("tour"):
            self.startTour(view["tour"])

    @Slot(str, result=str)
    @Slot(str, bool, result=str)
    def saveView(self, name: str, include_tour: bool = False) -> str:
        """Save the grid as a new view (with the running tour if asked). Returns "" or the error to show."""
        text, error = lay.clean_name(name)
        if error:
            return error
        if len(self._views) >= lay.MAX_VIEWS:
            return f"You can keep at most {lay.MAX_VIEWS} views. Delete one first."
        tour = dict(self._tour) if include_tour and self._tour else None
        view = {"id": lay.new_id("v"), "name": text, **self._grid_as_view(), "tour": tour}
        self._views.append(view)
        self._view_id = view["id"]
        self._save_views()
        return ""

    @Slot(str)
    def updateView(self, view_id: str) -> None:
        view = self._view(view_id)
        if view:
            view.update(self._grid_as_view())
            if self._tour is not None:  # a running tour is part of what is on screen
                view["tour"] = dict(self._tour)
            self._save_views()
            self.ctx.toasts.success(f"View \"{view['name']}\" updated")

    @Slot(str, str, result=str)
    def renameView(self, view_id: str, name: str) -> str:
        view = self._view(view_id)
        text, error = lay.clean_name(name)
        if view and not error:
            view["name"] = text
            self._save_views()
        return error

    @Slot(str)
    def deleteView(self, view_id: str) -> None:
        if self._view(view_id):
            self._views = [v for v in self._views if v["id"] != view_id]
            if self._view_id == view_id:
                self._view_id = ""
            self._save_views()

    views = Property("QVariantList", lambda self: [
        {"id": v["id"], "name": v["name"], "layoutId": v["layoutId"],
         "cameras": sum(1 for t in v["tiles"] if t), "scopeName": (v["scope"] or {}).get("name", ""),
         "tour": bool(v.get("tour")), "tourSeconds": (v.get("tour") or {}).get("seconds", 0)}
        for v in self._views], notify=viewsChanged)
    currentViewId = Property(str, lambda self: self._view_id, notify=viewsChanged)
    currentViewName = Property(str, lambda self: (self._view(self._view_id) or {}).get("name", ""), notify=viewsChanged)
    maxViews = Property(int, lambda self: lay.MAX_VIEWS, constant=True)

    @Slot(int)
    def toggleAudio(self, camera_id: int) -> None:
        self.touch()
        self._active_audio_camera_id = 0 if self._active_audio_camera_id == camera_id else camera_id
        self.audioChanged.emit()
        if self._active_audio_camera_id:
            self.audioTaken.emit()

    @Slot()
    def muteAll(self) -> None:
        if self._active_audio_camera_id:
            self._active_audio_camera_id = 0
            self.audioChanged.emit()

    activeAudioCameraId = Property(int, lambda self: self._active_audio_camera_id, notify=audioChanged)

    # ------------------------------------------------------------------ camera tour (CUSTOM_GRID_PLAN.md Phase 2)
    # The grid moves to the next cameras every N seconds and loops forever (rules: features/live/tour.py, the same
    # as the web). The next page's cameras and live URLs are loaded ahead (prefetch), so each tile goes from one
    # camera to the next without a black gap (mpv keeps the last picture until the new stream's first frame).
    def _tour_params(self, settings: dict) -> dict:
        if settings["source"] == "group":
            return {"group_id": settings["groupId"], "recursive": True}
        if settings["source"] == "location":
            return {"location_node_id": settings["locationId"]}
        return {}

    def _tour_loader(self, page: int):
        """A background job for one tour page: (page, camera ids, total, online ids of a list or None)."""
        settings, per_page, online = dict(self._tour), self._n(), self._tour_online
        api = self.api

        def load():
            if settings["source"] == "list":
                ids = settings["ids"]
                known = online
                if settings["skipOffline"] and (page == 1 or known is None):  # who is online: once per loop
                    rows, _ = api.camera_options(ids=ids, online=True, limit=tours.TOUR_MAX_LIST)
                    known = [r.to_qml()["id"] for r in rows]
                shown = known if settings["skipOffline"] else None
                return page, tours.list_page(ids, shown, page, per_page), tours.list_total(ids, shown), known
            rows, total = api.camera_options(enabled=True, limit=per_page, offset=(page - 1) * per_page,
                                             online=settings["skipOffline"], **self._tour_params(settings))
            return page, [r.to_qml()["id"] for r in rows], total, None
        return load

    def _tour_fetch(self, page: int, then) -> None:
        """Load tour page `page` in the background; `then(result)` on success. Failures count towards tourError."""
        token = self._tour_token

        def ok(result):
            if token != self._tour_token:  # the tour stopped or restarted meanwhile
                return
            page_, ids, total, online = result
            self._tour_failures = 0
            if self._tour_error:
                self._tour_error = ""
                self.tourChanged.emit()
            self._tour_online = online
            self._tour_total = total
            if total == 0 or not ids:
                if page_ > 1 and total > 0:  # the list shrank under us: start the loop again
                    self._tour_fetch(1, then)
                    return
                label = self._tour_label()
                self.stopTour()
                where = "" if label == "All cameras" else f" ({label})"
                self.ctx.toasts.info(f"Tour stopped: no {'online ' if self._last_skip else ''}cameras to show{where}")
                return
            then(result)

        def err(exc):
            if token != self._tour_token:
                return
            self._tour_failures += 1
            if self._tour_failures >= 2:
                self._tour_error = "Tour: can't load the next cameras, retrying"
                self.tourChanged.emit()

        self.fetch(f"tour-{token}-{page}", self._tour_loader(page), ok, track_error=False, on_err=err)

    def _tour_show(self, result) -> None:
        """Put a loaded tour page on the grid (the same path as ‹ ›: tiles in order, URLs, saved)."""
        page, ids, total, _online = result
        self._tour_page = page
        self._tour_pages = tours.page_count(total, self._n())
        self._tour_next = None
        self._tour_due = False
        self._apply_ids(ids, 0)
        self.tourChanged.emit()

    def _tour_target(self) -> int:
        return tours.next_page(self._tour_page, self._tour_pages) or 1

    def _tour_prefetch(self) -> None:
        target = self._tour_target()

        def keep(result):
            self._tour_next = result
            for camera_id in result[1]:
                self.ensureUrls(camera_id)

        self._tour_next = None
        self._tour_fetch(target, keep)

    def _tour_switch(self) -> None:
        target = self._tour_target()
        ready = self._tour_next
        if ready is not None and ready[0] == target:
            self._tour_show(ready)
        else:
            self._tour_fetch(target, self._tour_show)

    def _tour_tick(self) -> None:
        if self._tour is None:
            self._tour_timer.stop()
            return
        self._clock, due = tours.tick(self._clock)
        if due == "switch":
            if self._tour_hidden:  # D7: keep counting, load nothing; the due page is shown on return
                self._tour_page = self._tour_target()
                self._tour_next = None
                self._tour_due = True
                self.tourChanged.emit()
            else:
                self._tour_switch()
        elif due == "prefetch" and not self._tour_hidden:
            self._tour_prefetch()
        self.tourTick.emit()

    def _tour_label(self) -> str:
        return tours.tour_label(self._tour)

    @Slot("QVariant", result=str)
    def startTour(self, raw, first_page: int = 1) -> str:
        """Start a tour with these settings (saved as the last used ones). Returns "" or the error to show."""
        settings = tours.clean_tour(_from_qml(raw))
        if settings is None:
            return tours.validate_tour(_from_qml(raw)) or "Broken tour settings."
        self._tour_token += 1
        self._tour, self._last_skip = settings, settings["skipOffline"]
        self.ctx.prefs.save_live_tour(settings)
        self._clock = tours.start_clock(settings["seconds"], settings["pauseOnUse"])
        self._tour_page, self._tour_pages, self._tour_total = 0, 0, None
        self._tour_online, self._tour_next, self._tour_due = None, None, False
        self._tour_failures, self._tour_error = 0, ""
        self.muteAll()
        self._tour_timer.start()
        self._tour_fetch(max(1, int(first_page)), self._tour_show)
        self.tourChanged.emit()
        self.tourTick.emit()
        return ""

    @Slot()
    def stopTour(self) -> None:
        """⏹ (or a manual change of the grid): the grid keeps the page it shows."""
        if self._tour is None:
            return
        self._tour = None
        self._tour_token += 1
        self._tour_timer.stop()
        self._tour_next, self._tour_due, self._tour_error = None, False, ""
        self.tourChanged.emit()
        self.tourTick.emit()

    @Slot()
    def pauseTour(self) -> None:
        if self._tour is not None:
            self._clock = tours.pause(self._clock)
            self.tourChanged.emit()

    @Slot()
    def resumeTour(self) -> None:
        if self._tour is not None:
            self._clock = tours.resume(self._clock)
            self.tourChanged.emit()

    @Slot()
    def nextTourPage(self) -> None:
        """⏭: the next page now, the countdown starts again."""
        if self._tour is not None:
            self._clock = tours.restart(self._clock)
            self._tour_switch()
            self.tourTick.emit()

    def _tour_jump(self, page: int) -> None:
        """‹ › while touring: that page now, the countdown starts again."""
        pages = max(1, self._tour_pages)
        self._clock = tours.restart(self._clock)
        self._tour_next = None
        self._tour_fetch((page - 1) % pages + 1, self._tour_show)
        self.tourTick.emit()

    @Slot()
    def touch(self) -> None:
        """The operator used the grid: the tour pauses until one interval passes without use (if set)."""
        if self._tour is not None:
            before = self._clock["paused"]
            self._clock = tours.touch(self._clock)
            if self._clock["paused"] != before:
                self.tourChanged.emit()
            self.tourTick.emit()

    @Slot(bool)
    def setTourHidden(self, hidden: bool) -> None:
        """The window is minimised (D7): the countdown goes on without loading video; on return the due page."""
        if hidden == self._tour_hidden:
            return
        self._tour_hidden = hidden
        if not hidden and self._tour is not None and self._tour_due:
            self._tour_due = False
            self._tour_fetch(self._tour_page or 1, self._tour_show)

    def _stop_tour_for_edit(self) -> None:
        """A manual change of the grid ends the tour (D: drop a camera, pick a layout / view, Clear, play a group)."""
        if self._tour is not None:
            self.stopTour()

    touring = Property(bool, lambda self: self._tour is not None, notify=tourChanged)
    tourPaused = Property(str, lambda self: self._clock["paused"] if self._tour else "", notify=tourChanged)
    tourPage = Property(int, lambda self: self._tour_page if self._tour else 0, notify=tourChanged)
    tourPages = Property(int, lambda self: self._tour_pages if self._tour else 0, notify=tourChanged)
    tourSecondsLeft = Property(int, lambda self: self._clock["secondsLeft"] if self._tour else 0, notify=tourTick)
    tourLeftText = Property(str, lambda self: tours.format_left(self._clock["secondsLeft"]) if self._tour else "",
                            notify=tourTick)
    tourResumeIn = Property(int, lambda self: self._clock["resumeIn"] if self._tour else 0, notify=tourTick)
    tourSettings = Property("QVariant", lambda self: dict(self._tour or self._last_tour or tours.DEFAULT_TOUR),
                            notify=tourChanged)
    tourLabel = Property(str, lambda self: self._tour_label() if self._tour else "", notify=tourChanged)
    tourError = Property(str, lambda self: self._tour_error, notify=tourChanged)
    tourPresets = Property("QVariantList", lambda self: list(tours.TOUR_PRESETS), constant=True)
    tourMinSeconds = Property(int, lambda self: tours.TOUR_MIN_SECONDS, constant=True)
    tourMaxSeconds = Property(int, lambda self: tours.TOUR_MAX_SECONDS, constant=True)
    tourMaxList = Property(int, lambda self: tours.TOUR_MAX_LIST, constant=True)

    @Slot(int, result=str)
    def formatSeconds(self, seconds: int) -> str:
        return tours.format_left(int(seconds))

    # ------------------------------------------------------------------ pop-out windows (CUSTOM_GRID_PLAN.md Phase 3)
    @Slot(result="QVariant")
    def takeGrid(self) -> dict:
        """What this window shows (layout, cameras, played group / location, opened view, running tour); the grid
        is then left empty, so a camera moved to another window never plays twice (D9)."""
        state = {"layoutId": self._layout_id, "tiles": list(self._tiles),
                 "scope": dict(self._scope) if self._scope else None, "viewId": self._view_id,
                 "tour": dict(self._tour) if self._tour else None, "tourPage": self._tour_page if self._tour else 0}
        self.stopTour()
        self.muteAll()
        self._tiles = [None] * 16
        self._selected = 0
        self._grid_page = 0
        self._view_id = ""
        self.viewsChanged.emit()
        if self._scope is not None:
            self._scope = None
            self._grid_total = None
            self._save_scope()
            self.refresh()
        self._save()
        return state

    @Slot("QVariant")
    def loadGrid(self, raw) -> None:
        """Show a grid taken from another window (takeGrid); a running tour goes on from the same page."""
        state = _from_qml(raw) or {}
        self.stopTour()
        self.muteAll()
        layout_id = state.get("layoutId")
        if not lay.find_layout(self._all_layouts(), layout_id):
            layout_id = lay.VIEW_FALLBACK_LAYOUT_ID
        self._tiles = lay.clean_tiles(state.get("tiles"))
        scope = state.get("scope") or None
        if scope != self._scope:
            self._scope = dict(scope) if scope else None
            self._save_scope()
            self._grid_total = None
            self.refresh()
        self._view_id = state.get("viewId") if self._view(state.get("viewId") or "") else ""
        self.viewsChanged.emit()
        self._selected = 0
        self._apply_layout(layout_id)
        if state.get("tour"):
            self.startTour(state["tour"], state.get("tourPage") or 1)

    def activate(self, state: dict | None = None) -> None:
        """A pop-out window opens on this store: this user's saved grid of the slot, or `state` (takeGrid)."""
        self._active = True
        self._custom_layouts, self._views = self.ctx.prefs.custom_layouts(), self.ctx.prefs.live_views()
        self._last_tour = self.ctx.prefs.live_tour()
        self._layout_id, self._tiles = self._prefs_layout()
        self._scope = self._prefs_scope()
        self._view_id, self._grid_total, self._grid_page, self._selected = "", None, 0, 0
        self._urls.clear()
        self._url_errors.clear()
        for signal in (self.layoutsChanged, self.viewsChanged, self.gridChanged, self.urlsChanged, self.pagesChanged):
            signal.emit()
        self._poller.start()
        if state is not None:
            self.loadGrid(state)

    def restore_extra(self, extra: dict) -> None:
        """After a restart: the view this window had open and its running tour (D10). `extra` is read before
        activate(), which saves the window's (still empty) view / tour."""
        if self._view(extra.get("viewId") or ""):
            self._view_id = extra["viewId"]
            self.viewsChanged.emit()
        if extra.get("tour"):
            self.startTour(extra["tour"])

    def deactivate(self) -> None:
        """The window closed: no tour, no polling, no tracked cameras (the store is kept for the next window).
        Inactive first: the saved view / tour stay as they were, for a restore at the next sign-in."""
        self._active = False
        self.stopTour()
        self.muteAll()
        self._poller.stop()
        self._track_tiles()

    active = Property(bool, lambda self: self._active, notify=gridChanged)

    @Slot()
    def reloadShared(self) -> None:
        """Another window saved custom layouts or views: read them again (the opened view stays if it still exists)."""
        customs, views = self.ctx.prefs.custom_layouts(), self.ctx.prefs.live_views()
        if customs != self._custom_layouts:
            self._custom_layouts = customs
            self.layoutsChanged.emit()
            if not lay.find_layout(self._all_layouts(), self._layout_id):  # its layout was deleted elsewhere
                self.stopTour()
                self._apply_layout(lay.DEFAULT_LAYOUT_ID)
            else:
                self.gridChanged.emit()  # an edited layout moves this window's tiles too
        if views != self._views:
            self._views = views
            if not self._view(self._view_id):
                self._view_id = ""
            self.viewsChanged.emit()

    # ------------------------------------------------------------------ snapshots
    @Slot(str, result=str)
    def snapshotPath(self, camera_name: str) -> str:
        folder = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)) / "Shah-NVR"
        folder.mkdir(parents=True, exist_ok=True)
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in camera_name)
        return str(folder / f"{safe}_{datetime.now():%Y-%m-%d_%H-%M-%S}.png")
