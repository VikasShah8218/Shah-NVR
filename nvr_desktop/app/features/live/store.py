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
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Property, QStandardPaths, Signal, Slot

from app.core.api.errors import ApiError
from app.core.context import AppContext
from app.core.paging import page_count
from app.core.poller import Poller
from app.core.store import BaseStore
from app.features.live import layouts as lay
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

    def __init__(self, ctx: AppContext, cameras: CamerasStore, nodes: NodesStore, parent=None):
        super().__init__(ctx, parent)
        self._cameras, self._nodes = cameras, nodes
        self._custom_layouts: list[dict] = ctx.prefs.custom_layouts()
        self._views: list[dict] = ctx.prefs.live_views()
        self._view_id = ""  # the saved view last opened ("Update view" writes the grid into it)
        self._layout_id, self._tiles = ctx.prefs.live_layout()
        self._selected = 0
        self._urls: dict[int, dict] = {}  # camera id -> {profile: {"rtsp": ..., "hls": ...}}
        self._url_errors: dict[int, str] = {}
        self._urls_revision = 0  # bumped on every URL change so QML bindings calling sources() re-run
        self._active_audio_camera_id = 0
        self._grid_total: int | None = None  # enabled cameras (for "Page 2 / 63")
        self._grid_page = 0  # 0 = the grid was filled by hand
        self._paging = False
        self._scope: dict | None = ctx.prefs.live_scope()  # {"groupId", "name"}: grid pages run in this group
        self.urlsChanged.connect(self._bump_revision)
        self.gridChanged.connect(self._track_tiles)
        self._poller = Poller(self.refresh, 15, self)
        ctx.centralChanged.connect(self._reload_grid)  # another user / server: their own saved grid
        ctx.centralChanged.connect(self.refresh)
        self._track_tiles()
        self._poller.start()

    def _reload_grid(self) -> None:
        customs, views = self.ctx.prefs.custom_layouts(), self.ctx.prefs.live_views()
        if (customs, views) != (self._custom_layouts, self._views):
            self._custom_layouts, self._views, self._view_id = customs, views, ""
            self.layoutsChanged.emit()
            self.viewsChanged.emit()
        layout_id, tiles = self.ctx.prefs.live_layout()
        scope = self.ctx.prefs.live_scope()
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
        self._cameras.track("live", [t for t in self._tiles[: self._n()] if t])

    # ------------------------------------------------------------------ live URLs
    @Slot()
    def refresh(self) -> None:
        if not self.allowed(1):  # Perm.LIVE; polls in the background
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
            self._view_id = ""
            self.viewsChanged.emit()
            self._apply_layout(layout_id)

    @Slot(int)
    def select(self, index: int) -> None:
        self._selected = index
        self.gridChanged.emit()

    @Slot(int)
    @Slot(int, int)
    def place(self, camera_id: int, index: int = -1) -> None:
        """Put a camera in a tile: the given one, else the selected one if empty, else the first empty one."""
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
        if self._tiles[index] == self._active_audio_camera_id:
            self.muteAll()
        self._tiles[index] = None
        self._save()

    @Slot()
    def clearAll(self) -> None:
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
            self._show_page(1, {"groupId": group_id, "name": name})

    @Slot(int, str)
    def playLocation(self, node_id: int, name: str) -> None:
        """Fill the grid with the first page of a location's enabled cameras (everything below it included)."""
        if node_id > 0 and not self._paging:
            self._show_page(1, {"locationId": node_id, "name": name})

    @Slot()
    def clearScope(self) -> None:
        if self._scope is not None:
            self._scope = None
            self._grid_total = None
            self._grid_page = 0
            self.ctx.prefs.save_live_scope(None)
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
                self.ctx.prefs.save_live_scope(scope)
            self._grid_total = total
            if layout_id == self._layout_id:
                self.muteAll()
                self._tiles = [r["id"] for r in rows][:16] + [None] * (16 - min(16, len(rows)))
                self._selected = 0
                self._grid_page = target
                for camera_id in self._tiles[:layout]:
                    self.ensureUrls(camera_id)
                self._save()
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

    @Slot()
    def nextGridPage(self) -> None:
        self.showGridPage(self._grid_page + 1 if self._grid_page else 1)

    @Slot()
    def prevGridPage(self) -> None:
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

    @Slot("QVariant", result=str)
    def saveLayout(self, raw) -> str:
        """Save a layout from the editor: an existing custom id updates it, anything else makes a new one. The saved
        layout becomes the grid's layout. Returns "" or the error to show."""
        layout, error = lay.validate_layout(_from_qml(raw))
        if error:
            return error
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

    def _view(self, view_id: str) -> dict | None:
        return next((v for v in self._views if v["id"] == view_id), None)

    def _grid_as_view(self) -> dict:
        return {"layoutId": self._layout_id, "tiles": self._tiles[: self._n()],
                "scope": dict(self._scope) if self._scope else None}

    @Slot(str)
    def openView(self, view_id: str) -> None:
        """Show a saved view: its layout (4 × 4 if that layout was deleted), cameras and played group."""
        view = self._view(view_id)
        if not view:
            return
        layout_id = view["layoutId"] if lay.find_layout(self._all_layouts(), view["layoutId"]) \
            else lay.VIEW_FALLBACK_LAYOUT_ID
        self.muteAll()
        self._view_id = view_id
        self.viewsChanged.emit()
        self._tiles = lay.clean_tiles(view["tiles"])
        if view["scope"] != self._scope:
            self._scope = dict(view["scope"]) if view["scope"] else None
            self.ctx.prefs.save_live_scope(self._scope)
            self._grid_total = None
            self.refresh()
        self._selected = 0
        self._apply_layout(layout_id)

    @Slot(str, result=str)
    def saveView(self, name: str) -> str:
        """Save the grid as a new view. Returns "" or the error to show."""
        text, error = lay.clean_name(name)
        if error:
            return error
        if len(self._views) >= lay.MAX_VIEWS:
            return f"You can keep at most {lay.MAX_VIEWS} views. Delete one first."
        view = {"id": lay.new_id("v"), "name": text, **self._grid_as_view(), "tour": None}
        self._views.append(view)
        self._view_id = view["id"]
        self._save_views()
        return ""

    @Slot(str)
    def updateView(self, view_id: str) -> None:
        view = self._view(view_id)
        if view:
            view.update(self._grid_as_view())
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
         "cameras": sum(1 for t in v["tiles"] if t), "scopeName": (v["scope"] or {}).get("name", "")}
        for v in self._views], notify=viewsChanged)
    currentViewId = Property(str, lambda self: self._view_id, notify=viewsChanged)
    currentViewName = Property(str, lambda self: (self._view(self._view_id) or {}).get("name", ""), notify=viewsChanged)
    maxViews = Property(int, lambda self: lay.MAX_VIEWS, constant=True)

    @Slot(int)
    def toggleAudio(self, camera_id: int) -> None:
        self._active_audio_camera_id = 0 if self._active_audio_camera_id == camera_id else camera_id
        self.audioChanged.emit()

    @Slot()
    def muteAll(self) -> None:
        if self._active_audio_camera_id:
            self._active_audio_camera_id = 0
            self.audioChanged.emit()

    activeAudioCameraId = Property(int, lambda self: self._active_audio_camera_id, notify=audioChanged)

    # ------------------------------------------------------------------ snapshots
    @Slot(str, result=str)
    def snapshotPath(self, camera_name: str) -> str:
        folder = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)) / "Shah-NVR"
        folder.mkdir(parents=True, exist_ok=True)
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in camera_name)
        return str(folder / f"{safe}_{datetime.now():%Y-%m-%d_%H-%M-%S}.png")
