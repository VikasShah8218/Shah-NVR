"""Pop-out Live windows (docs/CUSTOM_GRID_PLAN.md Phase 3): slot preference keys, ScreensStore (pop out, cap, close,
sign-out, restore, back to main, load warning, one audio tile / one PTZ panel) and the window placement rules.
No server and no windows: the fake API and synchronous fetch of test_pagination_qt / test_live_tour."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, QSettings, Signal

from app.core.preferences import Preferences
from app.features.cameras import store as cam
from app.features.live import screens as scr
from app.features.live import store as live
from tests.test_live_tour import TourApi
from tests.test_pagination_qt import sync  # noqa: F401  (sync is a fixture)

MONITORS = [
    {"name": "DISPLAY1", "x": 0, "y": 0, "width": 1920, "height": 1040, "primary": True, "label": "Screen 1"},
    {"name": "DISPLAY2", "x": 1920, "y": 0, "width": 2560, "height": 1400, "primary": False, "label": "Screen 2"},
]


@pytest.fixture
def prefs(tmp_path):
    p = Preferences()
    p._store = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    return p


class Auth(QObject):
    sessionStarted = Signal()
    sessionEnded = Signal()


@pytest.fixture
def env(sync, prefs):
    _api, ctx = sync
    api = TourApi()
    ctx.central = api
    ctx.prefs = prefs
    ctx.auth = Auth()
    ctx.toasts = SimpleNamespace(error=ctx.errors.append, success=lambda m: None, info=ctx.errors.append)
    cameras = cam.CamerasStore(ctx)
    nodes = SimpleNamespace(access=lambda node_id: "lan")
    main = live.LiveStore(ctx, cameras, nodes)
    screens = scr.ScreensStore(ctx, main, lambda slot: live.LiveStore(ctx, cameras, nodes, slot=slot),
                               monitors=lambda: list(MONITORS))
    yield ctx, main, screens
    for store in [main, *screens._stores.values()]:
        store.stopTour()


def fill(store, ids, layout="2x2"):
    store.setLayoutId(layout)
    for i, camera_id in enumerate(ids):
        store.place(camera_id, i)


# ---------------------------------------------------------------- preference keys
def test_slot_keys_never_mix_between_windows_and_users(prefs):
    prefs.save_live_layout("1+5", [1, 2] + [None] * 14)
    prefs.save_live_layout("3x3", [7] + [None] * 15, 2)
    prefs.save_live_scope({"groupId": 4, "name": "Gate"}, 2)
    assert prefs.live_layout() == ("1+5", [1, 2] + [None] * 14)  # the main window keeps its old keys
    assert prefs._store.value("live/layout") == "1+5" and prefs._store.value("live/screen2/layout") == "3x3"
    assert prefs.live_layout(2) == ("3x3", [7] + [None] * 15) and prefs.live_scope() is None
    assert prefs.live_scope(2) == {"groupId": 4, "name": "Gate"}
    prefs.set_profile("srv-9")  # another user: none of it
    assert prefs.live_layout(2) == ("2x2", [None] * 16) and prefs.live_scope(2) is None and prefs.live_screens() == []
    prefs.save_live_screens([{"slot": 3, "monitor": "DISPLAY2", "geometry": [1, 2, 3, 4], "fullscreen": True},
                             {"slot": 9}, "junk", {"slot": 3}])
    assert prefs.live_screens() == [{"slot": 3, "monitor": "DISPLAY2", "geometry": [1, 2, 3, 4], "fullscreen": True}]
    prefs.set_profile("")
    assert prefs.live_screens() == []
    assert prefs.liveExtraWindows == 0  # off by default
    prefs.liveExtraWindows = 9
    assert prefs.liveExtraWindows == 4 and prefs._store.value("live/extraWindows") == 4  # per PC, not per user


# ---------------------------------------------------------------- placement rules
def test_free_slot_reuses_the_lowest_number():
    assert scr.free_slot([]) == 2 and scr.free_slot([2, 4]) == 3 and scr.free_slot([3, 2, 5]) == 4
    assert scr.free_slot([2, 3, 4, 5]) == 0


def test_placement_same_monitor_missing_monitor_and_new_window():
    saved = {"slot": 2, "monitor": "DISPLAY2", "geometry": [2000, 50, 1600, 900], "fullscreen": True}
    assert scr.placement(saved, MONITORS, 2) == {"monitor": "DISPLAY2", "x": 2000, "y": 50, "width": 1600,
                                                 "height": 900, "fullscreen": True}
    # that monitor is unplugged: a normal window in the middle of the main screen
    p = scr.placement(saved, MONITORS[:1], 2)
    assert p["monitor"] == "DISPLAY1" and not p["fullscreen"]
    assert 0 <= p["x"] and p["x"] + p["width"] <= 1920 and p["width"] == 1600
    # same name but the place is off that monitor now (resolution changed): main screen too
    moved = dict(saved, geometry=[9000, 9000, 800, 600])
    assert scr.placement(moved, MONITORS, 2)["monitor"] == "DISPLAY1"
    # a new window goes to the other monitor; the next one a little shifted
    a, b = scr.placement(None, MONITORS, 2), scr.placement(None, MONITORS, 3)
    assert a["monitor"] == b["monitor"] == "DISPLAY2" and a["x"] >= 1920 and b["x"] == a["x"] + 32
    assert scr.placement(None, MONITORS[:1], 2)["monitor"] == "DISPLAY1"
    assert scr.placement(None, [], 2)["width"] == 1280


# ---------------------------------------------------------------- ScreensStore
def test_pop_out_moves_the_grid_and_follows_the_cap(env):
    ctx, main, screens = env
    fill(main, [1, 2, 3])
    assert screens.popOut().startswith("Extra Live windows are off") and screens.openCount == 0  # default 0
    screens.setAllowed(1)
    assert screens.allowedWindows == 1 and screens.canPopOut
    assert screens.popOut() == ""
    pop = screens.storeFor(2)
    assert screens.openSlots == [2] and pop.slot == 2 and pop.active
    assert pop.layoutId == "2x2" and pop.tiles == [1, 2, 3, None]
    assert main.onView == [] and main.layoutId == "2x2"  # D9: moved, the main grid is empty
    assert ctx.prefs.live_layout(2)[1][:3] == [1, 2, 3] and ctx.prefs.live_layout()[1][:3] == [None] * 3
    assert "All 1 extra Live window is open" in screens.popOut() and not screens.canPopOut
    assert screens.storeFor(0) is main


def test_pop_out_carries_scope_view_and_running_tour(env):
    ctx, main, screens = env
    screens.setAllowed(2)
    fill(main, [4, 5])
    assert main.saveView("Gate") == ""
    main.playGroup(7, "Yard")
    main.startTour({"source": "group", "groupId": 7, "seconds": 30, "skipOffline": False, "pauseOnUse": True})
    main.nextTourPage()
    assert main.touring and main.tourPage == 2
    screens.popOut()
    pop = screens.storeFor(2)
    assert not main.touring and main.scopeId == 0 and main.currentViewId == ""
    assert pop.touring and pop.tourPage == 2 and pop.scopeName == "Yard" and pop.tourLabel
    assert ctx.prefs.live_screen_extra(2)["tour"]["groupId"] == 7


def test_back_to_main_only_when_the_main_grid_is_empty(env):
    _ctx, main, screens = env
    screens.setAllowed(1)
    fill(main, [1, 2])
    screens.popOut()
    main.place(9, 0)
    assert "not empty" in screens.backToMain(2) and screens.openCount == 1
    main.clearAll()
    assert screens.backToMain(2) == "" and screens.openCount == 0
    assert main.tiles == [1, 2, None, None] and not screens.storeFor(2).active


def test_sign_out_closes_all_and_restore_brings_them_back(env):
    ctx, main, screens = env
    screens.setAllowed(2)
    fill(main, [1, 2])
    screens.popOut()
    fill(main, [3])
    main.saveView("Three")
    view_id = main.currentViewId
    screens.openView(view_id)
    assert screens.openSlots == [2, 3] and screens.storeFor(3).currentViewName == "Three"
    screens.noteWindow(2, "DISPLAY2", 2000, 40, 1500, 900, False)
    screens.noteWindow(2, "DISPLAY2", 1920, 0, 2560, 1400, True)  # full screen keeps the normal geometry
    ctx.auth.sessionEnded.emit()  # sign-out
    assert screens.openCount == 0 and not screens.storeFor(2).active
    saved = ctx.prefs.live_screens()
    assert [s["slot"] for s in saved] == [2, 3]
    assert saved[0] == {"slot": 2, "monitor": "DISPLAY2", "geometry": [2000, 40, 1500, 900], "fullscreen": True}
    screens.flush()  # quit after sign-out: nothing changed, the list is not wiped
    assert len(ctx.prefs.live_screens()) == 2
    screens.restore()
    assert screens.openSlots == [2, 3]
    assert screens.storeFor(2).tiles == [1, 2, None, None] and screens.storeFor(3).currentViewId == view_id
    assert screens.placement(2)["fullscreen"] and screens.placement(2)["x"] == 2000
    screens.close(3)  # closed by the user: forgotten
    assert [s["slot"] for s in ctx.prefs.live_screens()] == [2]
    screens.setAllowed(0)  # setting lowered: the newest closes
    screens.restore()
    assert screens.openCount == 0


def test_restore_reopens_the_running_tour(env):
    ctx, main, screens = env
    screens.setAllowed(1)
    screens.popOut()
    screens.storeFor(2).startTour({"source": "all", "seconds": 60, "skipOffline": True, "pauseOnUse": True})
    screens.closeAll()
    assert not screens.storeFor(2).touring
    screens.restore()
    assert screens.storeFor(2).touring and screens.storeFor(2).tourPage == 1


def test_lowering_the_setting_closes_the_newest(env):
    _ctx, _main, screens = env
    screens.setAllowed(3)
    for _ in range(3):
        screens.popOut()
    screens.close(3)
    assert screens.popOut() == "" and screens.openSlots == [2, 4, 3]  # number 3 is reused
    assert screens.setAllowed(1) == 2 and screens.openSlots == [2]


def test_shared_views_audio_and_ptz_across_windows(env):
    _ctx, main, screens = env
    screens.setAllowed(1)
    fill(main, [1, 2])
    screens.popOut()
    pop = screens.storeFor(2)
    assert pop.saveView("From window 2") == ""
    assert [v["name"] for v in main.views] == ["From window 2"]  # the other window sees it at once
    main.deleteView(pop.currentViewId)
    assert pop.views == [] and pop.currentViewId == ""
    main.place(5, 0)
    main.toggleAudio(5)
    pop.toggleAudio(1)  # D11: one tile with sound in the whole app
    assert pop.activeAudioCameraId == 1 and main.activeAudioCameraId == 0
    screens.claimPtz(0)
    screens.claimPtz(2)  # D12: window 2's panel takes over
    assert screens.ptzOwner == 2 and not screens.releasePtz(0) and screens.releasePtz(2) and screens.ptzOwner == -1


def test_load_warning_once_per_session(env):
    _ctx, main, screens = env
    screens.setAllowed(2)
    fill(main, range(1, 17), "4x4")
    screens.popOut()
    fill(main, range(17, 33), "4x4")
    assert screens.totalTiles == 32 and not screens.overLimit and not screens.loadWarning
    screens.popOut()
    fill(main, [33])
    assert screens.totalTiles == 33 and screens.overLimit and screens.loadWarning
    screens.dismissLoadWarning()
    main.clearAll()
    fill(main, [33, 34])
    assert screens.overLimit and not screens.loadWarning  # D14: not again this session


def test_quit_waits_for_every_window_and_remembers_them(env, monkeypatch):
    """DESKTOP_LOAD_GUARD_PLAN P1: quitting frees each window's players first, then closes them remembered."""
    ctx, main, screens = env
    screens.setAllowed(2)
    fill(main, [1, 2])
    screens.popOut()
    fill(main, [3])
    screens.popOut()
    assert screens.openSlots == [2, 3] and not screens.quitting and screens.quitPending == 0
    screens.beginQuit()
    assert screens.quitting and screens.quitPending == 2
    screens.beginQuit()  # a second close click changes nothing
    assert screens.quitPending == 2
    screens.quitReleased(3)
    assert screens.quitPending == 1
    screens.close(2)  # a window the user was already closing finishes the normal way
    assert screens.quitPending == 0
    quits = []
    monkeypatch.setattr(scr.QCoreApplication, "quit", lambda: quits.append(1))
    monkeypatch.setattr(scr.QTimer, "singleShot", lambda _ms, fn: fn())
    screens.finishQuit()
    assert quits == [1] and screens.openCount == 0
    assert [s["slot"] for s in ctx.prefs.live_screens()] == [3]  # closed by quitting: remembered (D13)
