"""Custom grid layouts and saved views (docs/CUSTOM_GRID_PLAN.md Phase 1): the layout model (features/live/layouts.py),
the stored values (Preferences, old 1/4/9/16 grids migrated) and LiveStore (layouts, views, page size).
No server: the fake API and synchronous fetch of test_pagination_qt."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QSettings

from app.features.cameras import store as cam
from app.features.live import layouts as lay
from app.features.live import store as live
from tests.test_pagination_qt import Prefs, Row, sync  # noqa: F401  (sync is a fixture)

WEB_BUILTINS = Path(__file__).resolve().parents[2] / "nvr_client" / "src" / "features" / "live" / "layouts.builtin.json"


def layout(cols, rows, tiles, name="Mine", id=""):
    return {"id": id, "name": name, "cols": cols, "rows": rows, "tiles": tiles}


# ---------------------------------------------------------------- the layout model
def test_builtins_are_valid_in_reading_order_and_unique():
    assert [b["id"] for b in lay.BUILTIN_LAYOUTS] == ["1", "2x2", "3x3", "4x4", "1+5", "1+7", "2+8", "1+12", "3c", "2c+4"]
    for builtin in lay.BUILTIN_LAYOUTS:
        checked, error = lay.validate_layout(builtin)
        assert error == "" and checked == builtin, builtin["id"]
    counts = {b["id"]: lay.tile_count(b) for b in lay.BUILTIN_LAYOUTS}
    assert counts == {"1": 1, "2x2": 4, "3x3": 9, "4x4": 16, "1+5": 6, "1+7": 8, "2+8": 10, "1+12": 13, "3c": 3, "2c+4": 6}


@pytest.mark.skipif(not WEB_BUILTINS.exists(), reason="web client not next to the desktop app")
def test_builtins_equal_the_web_client_list():
    assert json.loads(WEB_BUILTINS.read_text(encoding="utf-8")) == lay.BUILTIN_LAYOUTS


@pytest.mark.parametrize("bad, message", [
    (layout(2, 2, [[0, 0, 2, 1], [0, 0, 1, 1], [0, 1, 1, 1], [1, 1, 1, 1]]), "overlap"),
    (layout(2, 2, [[0, 0, 1, 1], [0, 1, 1, 1], [1, 0, 1, 1]]), "not part of any tile"),
    (layout(2, 2, [[0, 0, 1, 1], [0, 1, 1, 2], [1, 0, 1, 1], [1, 1, 1, 1]]), "outside"),
    (layout(2, 2, [[0, 0, 0, 1], [0, 1, 1, 1], [1, 0, 1, 1], [1, 1, 1, 1]]), "outside"),
    (layout(6, 3, [[r, c, 1, 1] for r in range(3) for c in range(6)]), "at most 16 tiles"),
    (layout(7, 1, [[0, c, 1, 1] for c in range(7)]), "1 to 6"),
    (layout(2, 1, [[0, 0, 1, 1], [0, 1, 1, 1]], name="   "), "Enter a name"),
    (layout(2, 1, [[0, 0, 1, 1], [0, 1, 1, 1]], name="x" * 41), "at most 40"),
    (layout(2, 1, [[0, 0, 1, 1], [0, 1, 1, True]]), "broken"),
    (layout(1, 1, []), "no tiles"),
])
def test_validate_refuses_broken_layouts(bad, message):
    checked, error = lay.validate_layout(bad)
    assert checked is None and message in error


def test_validate_sorts_tiles_and_trims_the_name():
    checked, error = lay.validate_layout(layout(2, 2, [[1, 1, 1, 1], [0, 0, 1, 2], [1, 0, 1, 1]], name="  Top + 2 "))
    assert error == "" and checked["tiles"] == [[0, 0, 1, 2], [1, 0, 1, 1], [1, 1, 1, 1]] and checked["name"] == "Top + 2"


def test_tile_rects_and_the_big_tile_rule():
    one_plus_five = lay.find_layout(lay.BUILTIN_LAYOUTS, "1+5")
    rects = lay.tile_rects(one_plus_five)
    assert rects[0] == {"x": 0, "y": 0, "w": 2 / 3, "h": 2 / 3} and rects[1] == {"x": 2 / 3, "y": 0, "w": 1 / 3, "h": 1 / 3}
    big = {b["id"]: lay.big_tiles(b) for b in lay.BUILTIN_LAYOUTS}
    assert big["1"] == [True] and big["2x2"] == [False] * 4 and big["1+5"] == [True] + [False] * 5
    assert big["3c"] == [True] * 3 and big["1+7"][0] and not big["2+8"][0] and not any(big["2c+4"])


def test_migration_of_old_square_grids_and_unknown_ids():
    known = lay.BUILTIN_IDS | {"c-12345678"}
    assert [lay.migrate_layout_id(v, known) for v in (1, 4, 9, 16, "4", "16")] == ["1", "2x2", "3x3", "4x4", "2x2", "4x4"]
    assert lay.migrate_layout_id("1+5", known) == "1+5" and lay.migrate_layout_id("c-12345678", known) == "c-12345678"
    assert [lay.migrate_layout_id(v, known) for v in (None, 5, "c-gone", "")] == ["2x2"] * 4


def test_new_ids():
    assert lay.new_id("c").startswith("c-") and len(lay.new_id("v")) == 10 and lay.new_id("c") != lay.new_id("c")


# ---------------------------------------------------------------- stored values
@pytest.fixture
def prefs(tmp_path):
    from app.core.preferences import Preferences

    p = Preferences()
    p._store = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    return p


def test_prefs_read_an_old_int_grid_and_keep_the_tiles(prefs):
    prefs._store.setValue("live/layout", 9)
    prefs._store.setValue("live/tiles", json.dumps([3, None, 7]))
    assert prefs.live_layout() == ("3x3", [3, None, 7] + [None] * 13)
    prefs._store.setValue("live/tiles", "{broken")
    assert prefs.live_layout() == ("3x3", [None] * 16)


def test_prefs_custom_layouts_and_views_survive_broken_entries(prefs):
    good = layout(2, 1, [[0, 0, 1, 1], [0, 1, 1, 1]], id="c-0000abcd")
    prefs.save_custom_layouts([good, {"id": "c-bad", "name": "x", "cols": 9}, layout(1, 1, [[0, 0, 1, 1]], id="no-c")])
    assert prefs.custom_layouts() == [good]
    prefs.save_live_layout("c-0000abcd", [1, 2] + [None] * 14)
    assert prefs.live_layout()[0] == "c-0000abcd"
    prefs.save_custom_layouts([])
    assert prefs.live_layout()[0] == "2x2"  # the layout was deleted
    prefs.save_live_views([{"id": "v-1", "name": "Gate", "layoutId": "1+5", "tiles": [4, None, "x"],
                            "scope": {"groupId": 3, "name": "A"}, "tour": None}, {"id": "nope"}, 7])
    assert prefs.live_views() == [{"id": "v-1", "name": "Gate", "layoutId": "1+5", "tiles": [4, None, None],
                                   "scope": {"groupId": 3, "name": "A"}, "tour": None}]
    prefs._store.setValue("live/views", "not json")
    assert prefs.live_views() == []


def test_prefs_layouts_and_views_are_per_user(prefs):
    prefs.save_live_views([{"id": "v-1", "name": "Gate", "layoutId": "1", "tiles": [1]}])
    prefs.set_profile("server-7")
    assert prefs.live_views() == [] and prefs.custom_layouts() == []


# ---------------------------------------------------------------- LiveStore
class MemoryPrefs(Prefs):
    def __init__(self):
        super().__init__()
        self.grid = ("2x2", [None] * 16)
        self.customs: list[dict] = []
        self.views_saved: list[dict] = []
        self.scope = None

    def live_layout(self):
        return self.grid

    def save_live_layout(self, layout_id, tiles):
        self.grid = (layout_id, list(tiles))

    def live_scope(self):
        return self.scope

    def custom_layouts(self):
        return [dict(c) for c in self.customs]

    def save_custom_layouts(self, items):
        self.customs = json.loads(json.dumps(items))

    def live_views(self):
        return json.loads(json.dumps(self.views_saved))

    def save_live_views(self, items):
        self.views_saved = json.loads(json.dumps(items))


@pytest.fixture
def store(sync):
    api, ctx = sync
    ctx.prefs = MemoryPrefs()
    ctx.toasts = SimpleNamespace(error=ctx.errors.append, success=lambda m: None, info=lambda m: None)
    api.live = lambda cid, access: Row(camera_id=cid, streams=[])
    s = live.LiveStore(ctx, cam.CamerasStore(ctx), SimpleNamespace(access=lambda node_id: "lan"))
    return api, ctx, s


def test_layout_switch_page_size_and_rects(store):
    api, ctx, s = store
    assert s.layoutId == "2x2" and s.tileCount == 4 and s.gridPages == 30
    s.setLayoutId("1+12")
    assert s.tileCount == 13 and len(s.tileRects) == 13 and s.bigTiles == [False] * 13
    assert s.gridPages == 10 and ctx.prefs.grid[0] == "1+12"  # 120 cameras / 13 per page
    s.nextGridPage()
    assert s.tiles == list(range(1, 14)) and api.calls[-1][-2:] == (13, 0)
    s.setLayoutId("nope")
    assert s.layoutId == "1+12"
    s.setLayoutId("2x2")
    assert s.tiles == [1, 2, 3, 4] and s.onView == [1, 2, 3, 4]  # hidden tiles keep their cameras


def test_custom_layout_save_edit_delete(store):
    _api, ctx, s = store
    mine = {"id": "", "name": "Two", "cols": 2.0, "rows": 1.0, "tiles": [[0, 1, 1, 1], [0, 0, 1, 1]]}  # QML numbers
    assert s.saveLayout(mine) == ""
    custom = [l for l in s.layouts if l["custom"]]
    assert len(custom) == 1 and custom[0]["tiles"] == [[0, 0, 1, 1], [0, 1, 1, 1]] and s.layoutId == custom[0]["id"]
    assert s.tileCount == 2 and ctx.prefs.customs[0]["name"] == "Two"
    assert "overlap" in s.saveLayout({"name": "x", "cols": 1, "rows": 1, "tiles": [[0, 0, 1, 1], [0, 0, 1, 1]]})
    cid = custom[0]["id"]
    assert s.saveLayout({"id": cid, "name": "Three", "cols": 3, "rows": 1,
                         "tiles": [[0, 0, 1, 1], [0, 1, 1, 1], [0, 2, 1, 1]]}) == ""
    assert [l["name"] for l in s.layouts if l["custom"]] == ["Three"] and s.tileCount == 3
    s.saveView("Corridor")
    assert s.viewsUsingLayout(cid) == 1
    s.deleteLayout("2x2")  # built-ins cannot be deleted
    assert any(l["id"] == "2x2" for l in s.layouts)
    s.deleteLayout(cid)
    assert not any(l["custom"] for l in s.layouts) and s.layoutId == "2x2"
    s.openView(s.views[0]["id"])
    assert s.layoutId == "4x4"  # the view's layout is gone


def test_custom_layout_limit(store):
    _api, ctx, s = store
    ctx.prefs.customs = [{"id": f"c-{i:08x}", "name": f"L{i}", "cols": 1, "rows": 1, "tiles": [[0, 0, 1, 1]]}
                         for i in range(lay.MAX_CUSTOM_LAYOUTS)]
    s._custom_layouts = ctx.prefs.custom_layouts()
    assert "at most 50" in s.saveLayout({"name": "One more", "cols": 1, "rows": 1, "tiles": [[0, 0, 1, 1]]})


def test_views_save_open_update_rename_delete(store):
    _api, ctx, s = store
    s.setLayoutId("1+5")
    s.place(11, 0)
    s.place(12, 3)
    assert s.saveView("  ") == "Enter a name."
    assert s.saveView("Main gate") == ""
    view = s.views[0]
    assert view["name"] == "Main gate" and view["layoutId"] == "1+5" and view["cameras"] == 2
    assert s.currentViewId == view["id"] and s.currentViewName == "Main gate"
    assert ctx.prefs.views_saved[0]["tiles"] == [11, None, None, 12, None, None]

    s.setLayoutId("2x2")  # another layout: no current view any more
    s.clearAll()
    assert s.currentViewId == ""
    s.openView(view["id"])
    assert s.layoutId == "1+5" and s.tiles == [11, None, None, 12, None, None] and s.currentViewId == view["id"]

    s.place(13, 1)  # opening a view never changes it ...
    assert ctx.prefs.views_saved[0]["tiles"][1] is None
    s.updateView(view["id"])  # ... "Update view" does
    assert ctx.prefs.views_saved[0]["tiles"][1] == 13

    assert s.renameView(view["id"], "x" * 41).startswith("The name can have")
    assert s.renameView(view["id"], "Gate") == "" and s.views[0]["name"] == "Gate"
    s.deleteView(view["id"])
    assert s.views == [] and s.currentViewId == "" and ctx.prefs.views_saved == []


def test_view_keeps_the_played_group_and_the_view_limit(store):
    _api, ctx, s = store
    s._scope = {"groupId": 7, "name": "Anantnag"}  # as after "Play group" (the fake API has no group filter)
    assert s.saveView("District") == ""
    s._scope = None
    s.openView(s.views[0]["id"])
    assert s.scopeName == "Anantnag" and ctx.prefs.scope == {"groupId": 7, "name": "Anantnag"}
    assert s.views[0]["scopeName"] == "Anantnag"
    s._views = [dict(s._views[0], id=f"v-{i:08x}") for i in range(lay.MAX_VIEWS)]
    assert "at most 100" in s.saveView("One more")


def test_play_cameras_from_the_map(store):
    """Map → Live (docs/DESKTOP_MAP_PLAN.md): a pole / nearest / along-the-line list fills the grid; a bigger
    layout only when the current one cannot show them all."""
    _api, ctx, s = store
    s.playGroup(5, "Gate")
    s.playCameras([7, 8, 9])
    assert s.layoutId == "2x2" and s.tiles[:4] == [7, 8, 9, None] and ctx.prefs.grid[0] == "2x2"
    assert s.scopeId == 0  # no longer a group page
    s.playCameras(list(range(20, 27)))  # 7 cameras do not fit in 2×2
    assert s.layoutId == "3x3" and s.tiles[:7] == list(range(20, 27))
    s.playCameras([0, -1])
    assert s.layoutId == "3x3" and s.tiles[0] == 20  # nothing to play: unchanged
