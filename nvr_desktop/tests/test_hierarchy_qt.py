"""Location hierarchy on the desktop (docs/ESSI-Service-doc/21_HIERARCHY_DESKTOP_PLAN.md): pure form helpers, the
lazy LocationTreeStore (flat rows, cameras only on the node itself, load more, a deleted node is forgotten, search
with a level), the Locations page store (schema check / save, selection, actions, CSV, export), the camera form
placement, the Cameras location filter, Live "play location" and the API parameters. No server: a fake API, and
BaseStore.fetch / act run synchronously (fixtures shared with test_groups_qt.py)."""

from pathlib import Path
from types import SimpleNamespace

from app.core.api.errors import ApiError
from app.features.cameras import forms as cam_forms
from app.features.cameras import store as cam
from app.features.hierarchy import forms
from app.features.hierarchy import store as hstore
from app.features.hierarchy.store import LocationsStore, free_name, read_text_file
from app.features.hierarchy.tree_store import (
    LiveLocationsStore,
    LocationTreeStore,
    ManageLocationsStore,
    reveal_location_keys,
)
from app.features.live import store as live
from tests.test_groups_qt import Ctx, Row, sync  # noqa: F401  (pytest fixture)

LEVELS = [
    {"id": 1, "key": "region", "name": "Region", "depth": 0, "has_geo": False, "fields": [], "nodes": 2},
    {"id": 2, "key": "district", "name": "District", "depth": 1, "has_geo": False, "fields": [], "nodes": 1},
    {"id": 3, "key": "pole", "name": "Pole", "depth": 2, "has_geo": True,
     "fields": [{"key": "jb", "label": "Junction box", "type": "number", "options": None, "required": True},
                {"key": "phase", "label": "Phase", "type": "select", "options": ["1", "2"], "required": False}],
     "nodes": 2},
]


def node(nid, name, parent=None, depth=0, child_nodes=0, direct=0, total=None, level="Region", code=None, path=None):
    path = path or (f"/{parent}/{nid}/" if parent else f"/{nid}/")
    return {"id": nid, "level_id": depth + 1, "level_key": level.lower(), "level_name": level, "parent_id": parent,
            "depth": depth, "code": code, "name": name, "path": path, "path_label": name, "lat": None, "lon": None,
            "attrs": None, "child_nodes": child_nodes, "cameras_direct": direct,
            "cameras_total": direct if total is None else total, "is_leaf_level": depth == 2}


class FakeHierarchyApi:
    def __init__(self):
        self.children = {
            None: [node(1, "Kashmir", code="KA", child_nodes=1, total=3), node(2, "Jammu", code="JA")],
            1: [node(5, "Anantnag", 1, 1, child_nodes=2, direct=1, total=3, level="District", code="AN")],
            5: [node(7, "P0130", 5, 2, direct=2, level="Pole", path="/1/5/7/"),
                node(8, "P0131", 5, 2, level="Pole", path="/1/5/8/")],
        }
        self.cams = {5: [{"id": 10, "name": "HQ"}], 7: [{"id": 11, "name": "ka_an_a"}, {"id": 12, "name": "ka_an_b"}]}
        self.calls: list[tuple] = []
        self.missing: set[int] = set()
        self.schema = {"levels": LEVELS, "nodes": 5, "placed_cameras": 3}

    def locations(self, parent_id=None, limit=50, offset=0):
        self.calls.append(("locations", parent_id, limit, offset))
        if parent_id in self.missing:
            raise ApiError(404, "Location not found")
        rows = self.children.get(parent_id, [])
        return [Row(**n) for n in rows[offset:offset + limit]], len(rows)

    def camera_options(self, *, q=None, enabled=None, limit=50, offset=0, location_node_id=None, location_direct=False,
                       unplaced=False, **_kw):
        self.calls.append(("options", location_node_id, location_direct, unplaced, enabled, limit, offset))
        if unplaced:
            rows = [{"id": 30 + i, "name": f"Loose {i}"} for i in range(3)]
        elif location_direct:
            rows = self.cams.get(location_node_id, [])
        else:
            rows = [c for k, v in self.cams.items() for c in v if location_node_id in (None, 1, 5) or k == location_node_id]
        full = [{"enabled": True, "status": "RECORDING", "location_node_id": None, "location_path": None, **r} for r in rows]
        return [Row(**r) for r in full[offset:offset + limit]], len(full)

    def location_search(self, q="", level=None, limit=20, offset=0):
        self.calls.append(("search", q, level, limit))
        rows = [n for v in self.children.values() for n in v
                if (not q or q.lower() in n["name"].lower() or (n["code"] or "").lower() == q.lower())
                and (not level or n["level_key"] == level)]
        return [Row(**n) for n in rows[:limit]], len(rows)

    def hierarchy_schema(self):
        return Row(**self.schema)

    def hierarchy_templates(self):
        return [Row(key="essi", name="ESSI J&K (Region > District)", description="x", levels=[], text="levels: []")]

    def put_hierarchy_schema(self, text, dry_run):
        self.calls.append(("put-schema", text, dry_run))
        if "bad" in text:
            raise ApiError(422, "levels.0.key: String should match pattern")
        return Row(applied=not dry_run, changes=["Rename level 1: Region -> Zone"], errors=[], levels=[{"name": "Zone"}])

    def location(self, node_id):
        if node_id in self.missing:
            raise ApiError(404, "Location not found")
        n = next(n for v in self.children.values() for n in v if n["id"] == node_id)
        return Row(**n, breadcrumb=[])

    def create_location(self, body):
        self.calls.append(("create", body))
        return Row(**node(99, body["name"], body.get("parent_id"), level="Pole"), breadcrumb=[])

    def update_location(self, node_id, body):
        self.calls.append(("update", node_id, body))
        return Row(**node(node_id, body.get("name", "x")), breadcrumb=[])

    def delete_location(self, node_id, subtree=False):
        self.calls.append(("delete", node_id, subtree))
        return {"nodes": 3 if subtree else 1, "cameras_moved": 2}

    def assign_location(self, camera_ids, node_id):
        self.calls.append(("assign", sorted(camera_ids), node_id))
        return len(camera_ids)

    def import_csv(self, kind, csv, dry_run):
        self.calls.append(("import", kind, csv, dry_run))
        return Row(dry_run=dry_run, rows=2, created=2, updated=0, unchanged=0, errors=[{"row": 3, "message": "gap"}])

    def export_csv(self, kind):
        return "region,region_code\nKashmir,KA\n"

    def set_placement(self, camera_id, body):
        self.calls.append(("placement", camera_id, body))


def keys(store):
    return [r["key"] for r in store.listModel.items()]


def last(api, kind):
    """The latest call of one kind (an action also refreshes trees and lists afterwards)."""
    return next(c for c in reversed(api.calls) if c[0] == kind)


# ---------------------------------------------------------------- pure helpers
def test_location_form_helpers():
    pole = LEVELS[2]
    form = {"name": "  P 0130 ", "code": " P0130 ", "lat": "34.01", "lon": "75.31",
            "attrs": {"jb": "12", "phase": "", "junk": "x"}}
    assert forms.validate_location(pole, form) == []
    body = forms.location_body(pole, form, 5)
    assert body == {"name": "P 0130", "code": "P0130", "parent_id": 5, "lat": 34.01, "lon": 75.31, "attrs": {"jb": 12.0}}
    assert "parent_id" not in forms.location_body(pole, form, creating=False)
    assert forms.location_body(LEVELS[0], {"name": "Kashmir", "lat": "1", "lon": "2"}) == \
        {"name": "Kashmir", "code": None, "parent_id": None, "attrs": {}}  # no point on a region
    errs = forms.validate_location(pole, {"name": "", "lat": "34", "lon": "", "attrs": {"jb": "x", "phase": "9"}})
    assert errs == ["Name is required.", "Enter latitude and longitude together.", "Junction box must be a number.",
                    "Phase must be one of 1, 2."]
    assert forms.validate_location(pole, {"name": "P", "attrs": {}}) == ["Junction box is required."]
    assert forms.validate_geo("95", "10") and forms.validate_geo("", "") == []


def test_placement_helpers():
    assert forms.validate_placement("1", "", "") == ["Location: enter latitude and longitude together."]
    assert forms.validate_placement("", "", "400") == ["Location: heading must be 0..359 degrees."]
    body = forms.placement_body(7, "34.5", "75", "")
    assert body == {"node_id": 7, "lat": 34.5, "lon": 75.0, "heading": None}
    assert forms.placement_body(0, "", "", "")["node_id"] is None
    assert not forms.placement_changed(None, forms.placement_body(0, "", "", ""))  # nothing set, nothing sent
    assert forms.placement_changed({"node_id": 7, "lat": None, "lon": None, "heading": None}, forms.placement_body(8, "", "", ""))
    assert not forms.placement_changed({"camera_id": 1, "node_id": 7, "lat": None, "lon": None, "heading": None,
                                        "path_label": "x"}, forms.placement_body(7, "", "", ""))
    assert reveal_location_keys("/1/5/7/") == ["loc-1", "loc-5"]
    assert reveal_location_keys("/1/5/7/", True) == ["loc-1", "loc-5", "loc-7"]


def test_camera_form_validates_and_sends_the_placement(sync):
    form = {"name": "Gate", "streams": [{"profile": "main", "source_url": "rtsp://x/y"}], "retention_days": "7",
            "placement": {"node_id": 7, "lat": "1", "lon": "", "heading": ""}}
    assert "Location: enter latitude and longitude together." in cam_forms.validate(form)
    assert cam_forms.placement_of({"name": "x"}) is None  # no Location row: nothing sent
    _api, ctx = sync
    api = FakeHierarchyApi()
    ctx.central = api
    api.create_camera = lambda body: Row(id=42, name=body["name"])
    api.update_camera = lambda cid, body: None
    api.cameras = lambda **kw: ([], 0)
    api.cameras_by_ids = lambda ids: []
    s = cam.CamerasStore(ctx)
    s.create({**form, "placement": {"node_id": 7, "lat": "", "lon": "", "heading": "90"}})
    assert api.calls[-1] == ("placement", 42, {"node_id": 7, "lat": None, "lon": None, "heading": 90.0})
    s.create({**form, "placement": {"node_id": 0, "lat": "", "lon": "", "heading": ""}})
    assert api.calls[-1][0] == "placement" and api.calls[-1][1] == 42 and len([c for c in api.calls if c[0] == "placement"]) == 1
    s._known[42] = {"id": 42, "streams": [], "location": {"node_id": 7, "lat": None, "lon": None, "heading": 90.0}}
    s.update(42, {**form, "placement": {"node_id": 7, "lat": "", "lon": "", "heading": "90"}})  # unchanged: no call
    assert len([c for c in api.calls if c[0] == "placement"]) == 1
    s.update(42, {**form, "placement": {"node_id": 8, "lat": "", "lon": "", "heading": "90"}})
    assert api.calls[-1] == ("placement", 42, {"node_id": 8, "lat": None, "lon": None, "heading": 90.0})


def test_cameras_store_location_filter(sync):
    _api, ctx = sync
    seen = []
    ctx.central = SimpleNamespace(cameras=lambda **kw: (seen.append(kw), ([], 0))[1], cameras_by_ids=lambda ids: [])
    s = cam.CamerasStore(ctx)
    s.setLocationFilter(5)
    assert seen[-1]["location_node_id"] == 5 and s.locationFilter == 5
    s.setFilter("unplaced")
    assert seen[-1]["unplaced"] is True and "location_node_id" not in seen[-1]
    s.setLocationFilter(7)  # a location again: back to all cameras of it
    assert s.filter == "all" and seen[-1]["location_node_id"] == 7


# ---------------------------------------------------------------- the tree
def test_tree_loads_one_level_per_expand_and_cameras_only_on_the_node(sync):
    _api, ctx = sync
    api = FakeHierarchyApi()
    ctx.central = api
    t = LiveLocationsStore(ctx)
    t.refresh()
    assert keys(t) == ["n:1", "n:2"]
    first = t.listModel.items()[0]
    assert (first["code"], first["levelName"], first["camerasTotal"], first["expandable"]) == ("KA", "Region", 3, True)
    t.toggle("loc-1")
    t.toggle("loc-5")
    assert keys(t) == ["n:1", "n:5", "n:7", "n:8", "c:5:10", "n:2"]
    assert ("options", 5, True, False, None, 50, 0) in api.calls  # location_direct: only cameras on Anantnag itself
    t.toggle("loc-7")
    assert keys(t)[3:5] == ["c:7:11", "c:7:12"]
    assert ctx.prefs.saved["loc-live"]  # expanded keys remembered
    m = ManageLocationsStore(ctx)
    m.refresh()
    m.toggle("loc-1")
    m.toggle("loc-5")
    assert keys(m) == ["n:1", "n:5", "n:7", "n:8", "n:2"]  # management tree: no cameras


def test_tree_load_more_deleted_node_and_search(sync):
    _api, ctx = sync
    api = FakeHierarchyApi()
    ctx.central = api
    api.children[None] = [node(100 + i, f"Site {i:02d}") for i in range(60)]
    t = LocationTreeStore(ctx, show_cameras=False, persist_key=None)
    t.refresh()
    assert keys(t)[-1] == "more:n:root" and len(keys(t)) == 51
    t.loadMore("n:root")
    assert len(keys(t)) == 60
    api.children[None] = [node(1, "Kashmir", child_nodes=1)]
    t.invalidate()
    t.toggle("loc-1")
    api.missing.add(1)
    t.refresh()  # Kashmir's children are gone (deleted elsewhere): the node is collapsed and forgotten
    assert "loc-1" not in t._expanded
    t.setSearchLevel("pole")
    assert t.searching and [r["name"] for r in t.searchModel.items()] == ["P0130", "P0131"]
    t._search, t._query = "an", "an"
    t._run_search()
    assert api.calls[-1] == ("search", "an", "pole", 20)
    t.resetSearch()
    assert not t.searching and t.searchModel.count == 0


# ---------------------------------------------------------------- the Locations page
def test_locations_store_schema_selection_and_actions(sync):
    _api, ctx = sync
    api = FakeHierarchyApi()
    ctx.central = api
    tree = ManageLocationsStore(ctx)
    refreshed = []
    s = LocationsStore(ctx, [tree], [lambda: refreshed.append(1)])
    assert s.hasLevels and s.levelsLabel == "Region › District › Pole" and s.levelAt(2)["key"] == "pole"
    assert '"key": "region"' in s.schemaText() and '"has_geo": true' in s.schemaText()
    s.loadTemplates()
    assert s.templates[0]["key"] == "essi"
    s.putSchema("levels: [x]", True)
    assert s.plan["applied"] is False and s.plan["changes"]
    saved = []
    s.schemaSaved.connect(lambda: saved.append(1))
    s.putSchema("levels: [x]", False)
    assert saved == [1] and refreshed
    s.putSchema("bad", True)
    assert "pattern" in s.planError and s.plan == {}
    s.select(7)
    assert s.nodeId == 7 and s.detail["name"] == "P0130" and s.locationCameras.total == 2
    s.locationCameras.setDirect(True)
    assert api.calls[-1][:3] == ("options", 7, True)
    ids = []
    s.saved.connect(ids.append)
    s.createLocation(5, 2, {"name": "P0132", "code": "P0132", "lat": "1", "lon": "2", "attrs": {"jb": "4"}})
    assert last(api, "create") == ("create", {"name": "P0132", "code": "P0132", "parent_id": 5, "lat": 1.0, "lon": 2.0,
                                        "attrs": {"jb": 4.0}}) and ids == [99]
    s.updateLocation(7, 2, {"name": "P0130", "code": "", "lat": "", "lon": "", "attrs": {}})
    assert last(api, "update") == ("update", 7, {"name": "P0130", "code": None, "lat": None, "lon": None, "attrs": {}})
    assert s.validateLocation(2, {"name": ""})[0] == "Name is required."
    s.deleteLocation(7, 5, False)
    assert last(api, "delete") == ("delete", 7, False) and s.nodeId == 5  # the parent gets selected
    s.removeCamera(11)
    assert last(api, "assign") == ("assign", [11], None)


def test_locations_store_missing_place_picker_csv_and_export(sync, tmp_path, monkeypatch):
    _api, ctx = sync
    api = FakeHierarchyApi()
    ctx.central = api
    s = LocationsStore(ctx)
    api.missing.add(8)
    s.select(8)
    assert s.missing and s.detail == {}
    picker = s.placePicker
    picker.start(7)
    assert picker.onlyUnplaced and api.calls[-1][3] is True and picker.total == 3
    picker.toggleSelected(30)
    picker.toggleSelected(31)
    s.placePickedCameras()
    assert last(api, "assign") == ("assign", [30, 31], 7) and picker.selectedCount == 0
    picker.setOnlyUnplaced(False)
    assert api.calls[-1][3] is False
    s.importCsv("nodes", "region\nKashmir\n", True)
    assert s.importResult["dry_run"] is True and s.importResult["errors"][0]["row"] == 3
    s.importCsv("placements", "camera\nx\n", False)
    assert last(api, "import") == ("import", "placements", "camera\nx\n", False) and s.importResult["dry_run"] is False
    monkeypatch.setattr(hstore, "downloads_folder", lambda: tmp_path)
    s.exportCsv("nodes")
    s.exportCsv("nodes")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["locations (2).csv", "locations.csv"]
    assert (tmp_path / "locations.csv").read_text(encoding="utf-8-sig").startswith("region,region_code")


def test_read_text_file_and_free_name(tmp_path):
    f = tmp_path / "schema.yaml"
    f.write_text("levels: []", encoding="utf-8-sig")
    assert read_text_file(str(f)) == "levels: []"
    assert read_text_file(Path(f).as_uri()) == "levels: []"  # a FileDialog URL
    assert free_name(tmp_path, "schema.yaml").name == "schema (2).yaml"
    assert free_name(tmp_path, "new.csv").name == "new.csv"


# ---------------------------------------------------------------- Live: play a location
def test_live_play_location_pages_inside_the_location_and_old_scope_still_loads(sync):
    _api, ctx = sync
    api = FakeHierarchyApi()
    ctx.central = api
    api.cameras = lambda **kw: ([], 0)
    api.cameras_by_ids = lambda ids: []
    api.live = lambda cid, access: Row(camera_id=cid, streams=[])
    cameras = cam.CamerasStore(ctx)
    nodes = SimpleNamespace(access=lambda node_id: "lan")
    api.cams[7] = [{"id": 40 + i, "name": f"Pole cam {i}"} for i in range(6)]
    s = live.LiveStore(ctx, cameras, nodes)
    s.playLocation(7, "P0130")
    assert s.scopeId == 7 and s.scopeKind == "location" and s.scopeName == "P0130"
    assert ctx.prefs.scope == {"locationId": 7, "name": "P0130"}
    assert api.calls[-1][1:3] == (7, False)  # everything below the location (not direct)
    assert live._scope_params({"groupId": 3, "name": "A"}) == {"group_id": 3, "recursive": True}
    assert live._scope_params({"locationId": 7, "name": "P"}) == {"location_node_id": 7}


def test_preferences_accept_the_location_scope_and_tab(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings

    from app.core.preferences import Preferences

    p = Preferences()
    p._store = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    p.save_live_scope({"locationId": 7, "name": "P0130"})
    assert p.live_scope() == {"locationId": 7, "name": "P0130"}
    p.save_live_scope({"groupId": 3, "name": "A"})
    assert p.live_scope() == {"groupId": 3, "name": "A"}
    p.liveSidebarTab = "locations"
    assert p.liveSidebarTab == "locations"
    p.liveSidebarTab = "nonsense"
    assert p.liveSidebarTab == "groups"


def test_api_location_params(monkeypatch):
    from app.core.api.central import CentralApi

    api = CentralApi("http://central")
    sent = []

    def request(method, path, **kw):
        sent.append((method, path, kw))
        if path.endswith("/assign"):
            return {"updated": 2}
        if path.endswith("/placement"):
            return None
        if "export" in path:
            return SimpleNamespace(content="﻿a,b\n".encode("utf-8"))
        if "import" in path:
            return {"dry_run": True, "rows": 1, "created": 1, "updated": 0, "unchanged": 0, "errors": []}
        if method == "PUT":
            return {"applied": False, "changes": [], "errors": [], "levels": []}
        return {"items": [], "total": 0, "limit": 50, "offset": 0}

    monkeypatch.setattr(api, "_request", request)
    api.camera_options(location_node_id=5, location_direct=True)
    assert sent[-1][2]["params"] == {"limit": 50, "offset": 0, "location_node_id": 5, "location_direct": True}
    api.cameras(unplaced=True)
    assert sent[-1][2]["params"]["unplaced"] is True and "location_node_id" not in sent[-1][2]["params"]
    api.camera_options(location_direct=True)  # direct without a node means nothing
    assert "location_direct" not in sent[-1][2]["params"]
    api.locations()
    assert sent[-1][1] == "/api/v1/hierarchy/nodes" and "parent_id" not in sent[-1][2]["params"]
    api.location_search("P01", "pole")
    assert sent[-1][2]["params"] == {"q": "P01", "level": "pole", "limit": 20, "offset": 0}
    api.put_hierarchy_schema("levels: []", True)
    assert sent[-1][2]["params"] == {"dry_run": True} and sent[-1][2]["json"] == {"text": "levels: []"}
    assert api.assign_location([3, 1, 3], None) == 2 and sent[-1][2]["json"] == {"camera_ids": [1, 3], "node_id": None}
    assert api.set_placement(4, {"node_id": None}) is None and sent[-1][1] == "/api/v1/cameras/4/placement"
    api.delete_location(9, True)
    assert sent[-1][2]["params"] == {"subtree": True}
    api.import_csv("placements", "camera\n1\n", False)
    assert sent[-1][1] == "/api/v1/hierarchy/placements/import" and sent[-1][2]["json"]["dry_run"] is False
    assert api.export_csv("nodes") == "a,b\n" and sent[-1][1] == "/api/v1/hierarchy/nodes/export"
    api.close()
