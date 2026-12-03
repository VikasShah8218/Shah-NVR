"""LocationsStore: the Locations page (port of nvr_client LocationsPage.tsx + LocationDialogs.tsx;
docs/ESSI-Service-doc/21_HIERARCHY_DESKTOP_PLAN.md).

* the schema (levels and counts), the templates, Check / Save of an uploaded or edited schema;
* the selected location (`Router.go("locations", id)`), its detail with breadcrumb, and the cameras there
  (paged; "only on this location" or with everything below);
* "Place cameras here": a paged camera picker (unplaced only by default) whose selection survives paging;
* actions: add / edit / delete a location, place / remove cameras, CSV Check / Import, CSV export to Downloads.
Actions emit `saved(id)` / `failed()`; dialogs close or re-enable on them. Location ids in slots: 0 = none.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot

from app.core.api.errors import ApiError
from app.core.context import AppContext
from app.core.downloads import downloads_folder
from app.core.paged_store import PagedStore
from app.core.poller import Poller
from app.core.store import BaseStore
from app.features.groups.store import CameraSelectStore
from app.features.hierarchy.forms import location_body, validate_location

CAMERA_ROLES = ["id", "name", "status", "enabled", "location_node_id", "location_path"]
MAX_FILE_BYTES = 20_000_000  # the API's CSV limit
CAMERAS_MANAGE = 20


def _nid(value) -> int | None:
    return int(value) if value and int(value) > 0 else None


def read_text_file(path_or_url: str) -> str:
    """A local file picked in a FileDialog (a file:// URL or a path), as text. BOM-tolerant, size-limited."""
    path = Path(QUrl(path_or_url).toLocalFile() if path_or_url.startswith("file:") else path_or_url)
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError(f"{path.name} is larger than 20 MB")
    return path.read_text(encoding="utf-8-sig")


def free_name(folder: Path, name: str) -> Path:
    """`folder/name`, or `name (2).ext`, `(3)`... when it exists: an export never overwrites a file."""
    target = folder / name
    stem, suffix, n = target.stem, target.suffix, 2
    while target.exists():
        target = folder / f"{stem} ({n}){suffix}"
        n += 1
    return target


class LocationCamerasStore(PagedStore):
    """Cameras at the selected location (and below it, unless `direct`)."""

    modeChanged = Signal()

    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(ctx, CAMERA_ROLES, page_size=25, poll_seconds=ctx.prefs.pollSeconds, parent=parent)
        self.node_id: int | None = None
        self._direct = False

    def _can_load(self) -> bool:
        return self.node_id is not None

    def _load(self, limit: int, offset: int):
        rows, total = self.api.camera_options(q=self._query, limit=limit, offset=offset,
                                              location_node_id=self.node_id, location_direct=self._direct)
        return [r.to_qml() for r in rows], total

    @Slot(bool)
    def setDirect(self, value: bool) -> None:
        if value != self._direct:
            self._direct = value
            self.modeChanged.emit()
            self.reset()

    direct = Property(bool, lambda self: self._direct, notify=modeChanged)


class PlaceCamerasStore(CameraSelectStore):
    """"Place cameras on <location>" dialog: cameras on no location by default, or all cameras."""

    modeChanged = Signal()  # own signal: a subclass Property must not notify on a base-class Signal (crash)

    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(ctx, parent)
        self.target: int | None = None
        self._only_unplaced = True

    def _selectable(self, row: dict) -> bool:
        return row.get("location_node_id") != self.target

    @Slot(int)
    def start(self, node_id: int) -> None:
        self.target = node_id
        self._only_unplaced = True
        self._picked.clear()
        self._search = self._query = ""
        self.searchChanged.emit()
        self.scope = {"unplaced": True}
        self.selectionChanged.emit()
        self.modeChanged.emit()
        self.reset()

    @Slot(bool)
    def setOnlyUnplaced(self, value: bool) -> None:
        if value != self._only_unplaced:
            self._only_unplaced = value
            self.scope = {"unplaced": True} if value else {}
            self.selectionChanged.emit()
            self.modeChanged.emit()
            self.reset()

    onlyUnplaced = Property(bool, lambda self: self._only_unplaced, notify=modeChanged)


class LocationsStore(BaseStore):
    changed = Signal()
    schemaChanged = Signal()
    planChanged = Signal()
    importChanged = Signal()
    saved = Signal(int)  # location id after a successful create / edit (closes dialogs)
    deleted = Signal(int)  # parent id (0 = top level) after a delete
    schemaSaved = Signal()
    failed = Signal()  # an action failed (the toast shows why): dialogs re-enable their buttons

    def __init__(self, ctx: AppContext, trees: list = (), after_change: list = (), parent=None):
        super().__init__(ctx, parent)
        self._trees = list(trees)  # location tree stores to refresh after a change
        self._after_change = list(after_change)  # other refreshers (the Cameras list)
        self.cameras = LocationCamerasStore(ctx, self)
        self.place_picker = PlaceCamerasStore(ctx, self)
        self._schema: dict = {"levels": [], "nodes": 0, "placed_cameras": 0}
        self._schema_loaded = False
        self._templates: list[dict] = []
        self._node_id = 0
        self._detail: dict = {}
        self._missing = False
        self._active = False
        self._seq = 0
        self._plan: dict = {}
        self._plan_error = ""
        self._busy = False
        self._import: dict = {}
        self._poller = Poller(self._poll, ctx.prefs.pollSeconds, self)
        ctx.prefs.pollSecondsChanged.connect(lambda: self._poller.set_interval(ctx.prefs.pollSeconds))
        ctx.centralChanged.connect(self.refreshAll)
        self.refreshSchema()

    # ------------------------------------------------------------------ schema
    @Slot()
    def refreshSchema(self) -> None:
        def ok(schema):
            self._schema, self._schema_loaded = schema, True
            self.schemaChanged.emit()

        self.fetch("schema", lambda: self.api.hierarchy_schema().to_qml(), ok)

    @Slot()
    def loadTemplates(self) -> None:
        if self._templates:
            return

        def ok(rows):
            self._templates = rows
            self.schemaChanged.emit()

        self.fetch("templates", lambda: [t.to_qml() for t in self.api.hierarchy_templates()], ok, track_error=False,
                   on_err=lambda exc: self.ctx.toasts.error(str(exc)))

    def schema_text(self) -> str:
        """The saved levels as an editable JSON document (the server reads YAML, and JSON is YAML)."""
        import json

        levels = []
        for lv in self._schema.get("levels") or []:
            item = {"key": lv["key"], "name": lv["name"]}
            if lv.get("has_geo"):
                item["has_geo"] = True
            if lv.get("fields"):
                item["fields"] = [{k: v for k, v in f.items() if v not in (None, False, [])} for f in lv["fields"]]
            levels.append(item)
        return json.dumps({"levels": levels}, indent=2) if levels else ""

    @Slot(result=str)
    def schemaText(self) -> str:
        return self.schema_text()

    @Slot(str, result=str)
    def readFile(self, url: str) -> str:
        """Text of a file picked in a FileDialog ("" + a toast when it can't be read)."""
        try:
            return read_text_file(url)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            self.ctx.toasts.error(f"Could not read the file: {exc}")
            return ""

    @Slot()
    def clearPlan(self) -> None:
        self._plan, self._plan_error = {}, ""
        self.planChanged.emit()

    @Slot(str, bool)
    def putSchema(self, text: str, dry_run: bool) -> None:
        """Check (dry_run) or save the levels; the result (changes / errors) shows in the dialog."""
        if not text.strip() or self._busy:
            return
        self._busy = True
        self._plan_error = ""
        self.planChanged.emit()

        def ok(plan):
            self._busy = False
            self._plan = plan
            self.planChanged.emit()
            if plan.get("applied"):
                self.ctx.toasts.success("Location hierarchy saved")
                self._changed()
                self.schemaSaved.emit()

        def err(exc):
            self._busy = False
            self._plan, self._plan_error = {}, str(exc)
            self.planChanged.emit()
            self.failed.emit()

        self.fetch(f"put-schema-{dry_run}", lambda: self.api.put_hierarchy_schema(text, dry_run).to_qml(), ok,
                   track_error=False, on_err=err)

    def level_at(self, depth: int) -> dict | None:
        return next((lv for lv in self._schema.get("levels") or [] if lv["depth"] == depth), None)

    @Slot(int, result="QVariant")
    def levelAt(self, depth: int):
        return self.level_at(depth) or {}

    # ------------------------------------------------------------------ selection
    @Slot(int)
    def select(self, node_id: int) -> None:
        node_id = node_id if node_id > 0 else 0
        if node_id == self._node_id and (self._detail or not node_id):
            return
        self._node_id = node_id
        self._detail, self._missing = {}, False
        self.cameras.node_id = node_id or None
        self.cameras._search = self.cameras._query = ""
        self.cameras.searchChanged.emit()
        self.changed.emit()
        self.cameras.reset()
        self._load_detail()

    def _load_detail(self) -> None:
        if not self._node_id:
            return
        self._seq += 1
        seq, node_id = self._seq, self._node_id

        def ok(detail):
            if seq == self._seq:
                self._detail, self._missing = detail, False
                self.changed.emit()

        def err(exc):
            if seq == self._seq and isinstance(exc, ApiError) and exc.status == 404:
                self._detail, self._missing = {}, True
                self.changed.emit()

        self.fetch(f"detail-{seq}", lambda: self.api.location(node_id).to_qml(), ok, track_error=False, on_err=err)

    def _poll(self) -> None:
        self.refreshSchema()
        self._load_detail()

    @Slot(bool)
    def setActive(self, active: bool) -> None:
        """Poll only while the Locations page is open."""
        if active == self._active:
            return
        self._active = active
        for poller in (self._poller, self.cameras._poller):
            if active:
                poller.start(immediately=False)
            else:
                poller.stop()
        if active:
            self.refreshAll()

    @Slot()
    def refreshAll(self) -> None:
        self.refreshSchema()
        self._load_detail()
        self.cameras.refresh()

    def _changed(self) -> None:
        self.refreshAll()
        for tree in self._trees:
            tree.invalidate()
        for refresh in self._after_change:
            refresh()

    # ------------------------------------------------------------------ actions (location ids: 0 = none)
    @Slot(int, "QVariant", result="QVariantList")
    def validateLocation(self, depth: int, form) -> list[str]:
        level = self.level_at(depth)
        return validate_location(level, dict(form or {})) if level else ["Unknown level"]

    @Slot(int, int, "QVariant")
    def createLocation(self, parent_id: int, depth: int, form) -> None:
        level = self.level_at(depth)
        if not level or not self.allowed(CAMERAS_MANAGE):
            return
        body = location_body(level, dict(form or {}), _nid(parent_id), creating=True)

        def after(n):
            self._changed()
            self.saved.emit(n["id"])

        self.act(lambda: self.api.create_location(body).to_qml(),
                 success=lambda n: f'{n["level_name"]} "{n["name"]}" added', after=after,
                 on_error=lambda _e: self.failed.emit())

    @Slot(int, int, "QVariant")
    def updateLocation(self, node_id: int, depth: int, form) -> None:
        level = self.level_at(depth)
        if not level or not self.allowed(CAMERAS_MANAGE):
            return
        body = location_body(level, dict(form or {}), creating=False)
        self.act(lambda: self.api.update_location(node_id, body).to_qml(), success="Location saved",
                 after=lambda n: (self._changed(), self.saved.emit(n["id"])), on_error=lambda _e: self.failed.emit())

    @Slot(int, int, bool)
    def deleteLocation(self, node_id: int, parent_id: int, subtree: bool) -> None:
        def after(_r):
            if self._node_id == node_id:
                self.select(parent_id)
            self._changed()
            self.deleted.emit(parent_id)

        def done(r) -> str:
            text = f'{r["nodes"]} location{"" if r["nodes"] == 1 else "s"} deleted'
            moved = r.get("cameras_moved") or 0
            return text + (f", {moved} camera{'' if moved == 1 else 's'} moved up" if moved else "")

        self.act(lambda: self.api.delete_location(node_id, subtree), success=done, after=after,
                 on_error=lambda _e: self.failed.emit())

    @Slot(int)
    def removeCamera(self, camera_id: int) -> None:
        """Take one camera off its location."""
        self.act(lambda: self.api.assign_location([camera_id], None), success="Camera taken off its location",
                 after=lambda _n: self._changed())

    @Slot()
    def placePickedCameras(self) -> None:
        ids, target = self.place_picker.picked_ids(), self.place_picker.target
        if not ids or not target:
            return

        def after(_n):
            self.place_picker.clearSelection()
            self._changed()
            self.saved.emit(target)

        self.act(lambda: self.api.assign_location(ids, target),
                 success=lambda n: f"{n} camera{'' if n == 1 else 's'} placed", after=after,
                 on_error=lambda _e: self.failed.emit())

    # ------------------------------------------------------------------ CSV
    @Slot()
    def clearImport(self) -> None:
        self._import = {}
        self.importChanged.emit()

    @Slot(str, str, bool)
    def importCsv(self, kind: str, text: str, dry_run: bool) -> None:
        """Check (dry_run) or import a CSV of locations ("nodes") or camera locations ("placements")."""
        if not text or self._busy:
            return
        self._busy = True
        self.importChanged.emit()

        def ok(result):
            self._busy = False
            self._import = result
            self.importChanged.emit()
            if not dry_run:
                self._changed()

        def err(exc):
            self._busy = False
            self.importChanged.emit()
            self.ctx.toasts.error(str(exc))
            self.failed.emit()

        self.fetch(f"import-{kind}-{dry_run}", lambda: self.api.import_csv(kind, text, dry_run).to_qml(), ok,
                   track_error=False, on_err=err)

    @Slot(str)
    def exportCsv(self, kind: str) -> None:
        """Save locations.csv / camera_locations.csv in Downloads (never overwrites: "name (2).csv")."""
        name = "locations.csv" if kind == "nodes" else "camera_locations.csv"

        def run() -> Path:
            text = self.api.export_csv(kind)
            target = free_name(downloads_folder(), name)
            target.write_text(text, encoding="utf-8-sig")
            return target

        self.act(run, success=lambda path: f"Saved {path}")

    # ------------------------------------------------------------------ properties
    schema = Property("QVariant", lambda self: self._schema, notify=schemaChanged)
    schemaLoaded = Property(bool, lambda self: self._schema_loaded, notify=schemaChanged)
    levels = Property("QVariantList", lambda self: self._schema.get("levels") or [], notify=schemaChanged)
    hasLevels = Property(bool, lambda self: bool(self._schema.get("levels")), notify=schemaChanged)
    levelsLabel = Property(str, lambda self: " › ".join(lv["name"] for lv in self._schema.get("levels") or []),
                           notify=schemaChanged)
    templates = Property("QVariantList", lambda self: self._templates, notify=schemaChanged)
    nodeId = Property(int, lambda self: self._node_id, notify=changed)
    detail = Property("QVariant", lambda self: self._detail, notify=changed)
    missing = Property(bool, lambda self: self._missing, notify=changed)
    plan = Property("QVariant", lambda self: self._plan, notify=planChanged)
    planError = Property(str, lambda self: self._plan_error, notify=planChanged)
    busy = Property(bool, lambda self: self._busy, notify=planChanged)
    importBusy = Property(bool, lambda self: self._busy, notify=importChanged)
    importResult = Property("QVariant", lambda self: self._import, notify=importChanged)
    locationCameras = Property(QObject, lambda self: self.cameras, constant=True)
    placePicker = Property(QObject, lambda self: self.place_picker, constant=True)
    canManage = Property(bool, lambda self: self.allowed(CAMERAS_MANAGE), notify=schemaChanged)
