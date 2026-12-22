"""Camera tour (docs/CUSTOM_GRID_PLAN.md Phase 2): the rules (features/live/tour.py, checked against the web's shared
cases in nvr_client/tests/fixtures/tour_cases.json) and LiveStore's tour (fake API, synchronous fetch)."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.features.cameras import store as cam
from app.features.live import store as live
from app.features.live import tour as T
from tests.test_live_layouts import MemoryPrefs
from tests.test_pagination_qt import Row, camera, sync  # noqa: F401  (sync is a fixture)

CASES = Path(__file__).resolve().parents[2] / "nvr_client" / "tests" / "fixtures" / "tour_cases.json"


@pytest.fixture(scope="module")
def cases():
    if not CASES.exists():
        pytest.skip("web tour cases not found (nvr_client not next to nvr_desktop)")
    return json.loads(CASES.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- shared rules (same answers as the web)
def test_pages_and_next(cases):
    for c in cases["pages"]:
        assert T.page_count(c["total"], c["tiles"]) == c["pages"], c
    for c in cases["next"]:
        assert T.next_page(c["page"], c["pages"]) == c["next"], c


def test_list_pages_keep_the_users_order(cases):
    for c in cases["list"]:
        assert T.list_page(c["ids"], c["online"], c["page"], c["tiles"]) == c["cameras"], c
    for c in cases["listTotals"]:
        assert T.list_total(c["ids"], c["online"]) == c["total"], c


def test_prefetch_and_validate(cases):
    for c in cases["prefetch"]:
        assert T.prefetch_at(c["seconds"]) == c["at"], c
    for c in cases["validate"]:
        assert (T.validate_tour(c["settings"]) is None) == c["valid"], c


def test_clock_steps(cases):
    for run in cases["clocks"]:
        clock = T.start_clock(run["seconds"], run["pauseOnUse"])
        for i, step in enumerate(run["steps"]):
            due = ""
            if step["event"] == "tick":
                clock, due = T.tick(clock)
            else:
                clock = {"touch": T.touch, "pause": T.pause, "resume": T.resume, "restart": T.restart}[step["event"]](clock)
            got = {"due": due, "secondsLeft": clock["secondsLeft"], "paused": clock["paused"], "resumeIn": clock["resumeIn"]}
            want = {k: step[k] for k in got}
            assert got == want, (run["seconds"], i, step["event"])


def test_clean_tour_and_format():
    assert T.clean_tour({"source": "group", "groupId": 4.0, "ids": [1], "seconds": 30.0, "skipOffline": True,
                         "pauseOnUse": False, "name": "Gate"}) == \
        {"source": "group", "groupId": 4, "seconds": 30, "skipOffline": True, "pauseOnUse": False, "name": "Gate"}
    assert T.clean_tour({"source": "all", "seconds": 5, "skipOffline": True, "pauseOnUse": True}) is None
    assert T.validate_tour({**T.DEFAULT_TOUR, "groupId": True, "source": "group"}) == "Pick a group."
    assert (T.format_left(42), T.format_left(65), T.format_left(600)) == ("42 s", "1:05", "10:00")


def test_tour_label():
    assert T.tour_label(None) == ""
    assert T.tour_label({"source": "all", "name": "x"}) == "All cameras"
    assert T.tour_label({"source": "list", "ids": [1, 2]}) == "2 cameras"
    assert T.tour_label({"source": "group", "name": "Gate"}) == "Gate"
    assert T.tour_label({"source": "location"}) == "A location"


# ---------------------------------------------------------------- LiveStore tour (fake API, synchronous fetch)
OFFLINE = {5, 6}


class TourApi:
    """30 cameras; 5 and 6 are offline; 1-10 are in group 7. Records every options call."""

    def __init__(self):
        self.calls: list[dict] = []
        self.fail = False
        self.live_calls: list[int] = []

    def camera_options(self, *, q=None, enabled=None, node_id=None, limit=50, offset=0, group_id=None,
                       recursive=False, location_node_id=None, ids=None, online=False, **_):
        self.calls.append({"limit": limit, "offset": offset, "group_id": group_id, "ids": ids, "online": online})
        if self.fail:
            raise RuntimeError("central down")
        rows = list(range(1, 31))
        if group_id == 7:
            rows = rows[:10]
        if ids is not None:
            rows = sorted(i for i in rows if i in ids)  # the server sorts by name, never in the list's order
        if online:
            rows = [i for i in rows if i not in OFFLINE]
        return [Row(id=i, name=f"Cam {i:03d}") for i in rows[offset:offset + limit]], len(rows)

    def camera(self, cid):
        return Row(**camera(cid))

    def live(self, cid, access):
        self.live_calls.append(cid)
        return Row(camera_id=cid, streams=[])

    def cameras_by_ids(self, ids):
        return [Row(**camera(i)) for i in ids]


class TourPrefs(MemoryPrefs):
    def __init__(self):
        super().__init__()
        self.tour = None

    def live_tour(self):
        return self.tour

    def save_live_tour(self, settings):
        self.tour = dict(settings) if settings else None


@pytest.fixture
def tour_store(sync):
    _api, ctx = sync
    api = TourApi()
    ctx.central = api
    ctx.prefs = TourPrefs()
    ctx.toasts = SimpleNamespace(error=ctx.errors.append, success=lambda m: None, info=ctx.errors.append)
    s = live.LiveStore(ctx, cam.CamerasStore(ctx), SimpleNamespace(access=lambda node_id: "lan"))
    yield api, ctx, s
    s.stopTour()


def settings(**kw):
    return {"source": "all", "seconds": 10, "skipOffline": True, "pauseOnUse": True, **kw}


def ticks(s, n):
    for _ in range(n):
        s._tour_tick()


def test_tour_starts_on_page_one_and_skips_offline(tour_store):
    api, ctx, s = tour_store
    assert s.startTour(settings(seconds=5)) == "Time per page must be 10 seconds to 10 minutes."
    assert s.startTour(settings()) == ""
    assert s.touring and s.tourPage == 1 and s.tourPages == 7  # 28 online / 4 tiles
    assert s.tiles == [1, 2, 3, 4] and api.calls[-1]["online"] is True and api.calls[-1]["limit"] == 4
    assert ctx.prefs.tour["seconds"] == 10 and s.tourLabel == "All cameras" and s.tourSecondsLeft == 10


def test_prefetch_then_switch_and_loop(tour_store):
    api, _ctx, s = tour_store
    s.startTour(settings())
    ticks(s, 4)
    assert s._tour_next is None
    ticks(s, 1)  # 5 s left = prefetch (half of a 10 s interval)
    assert s._tour_next[0] == 2 and s.tiles == [1, 2, 3, 4]
    assert {3 + 4, 8, 9} <= set(api.live_calls)  # live URLs of the next page are loaded ahead
    calls = len(api.calls)
    ticks(s, 5)  # switch: the page loaded ahead, no new request
    assert s.tiles == [7, 8, 9, 10] and s.tourPage == 2 and len(api.calls) == calls
    for _ in range(5):
        ticks(s, 10)
    assert s.tourPage == 7 and s.tiles == [27, 28, 29, 30]
    ticks(s, 10)
    assert s.tourPage == 1 and s.tiles == [1, 2, 3, 4]  # after the last page back to the first, forever


def test_list_keeps_the_users_order_and_skips_offline(tour_store):
    api, _ctx, s = tour_store
    s.startTour(settings(source="list", ids=[9, 3, 7, 1, 5, 2, 8]))
    assert api.calls[-1]["ids"] == [9, 3, 7, 1, 5, 2, 8] and api.calls[-1]["online"] is True
    assert s.tiles == [9, 3, 7, 1] and s.tourPages == 2 and s.tourLabel == "7 cameras"
    ticks(s, 10)
    assert s.tiles == [2, 8, None, None]
    s.stopTour()
    calls = len(api.calls)
    s.startTour(settings(source="list", ids=[9, 5, 3], skipOffline=False))
    assert s.tiles == [9, 5, 3, None] and len(api.calls) == calls  # no request needed without "skip offline"


def test_group_source_and_paging_buttons(tour_store):
    api, _ctx, s = tour_store
    s.startTour(settings(source="group", groupId=7, name="Gate"))
    assert api.calls[-1]["group_id"] == 7 and s.tourPages == 2 and s.tourLabel == "Gate"  # 8 online in the group
    ticks(s, 3)
    s.nextGridPage()  # › while touring: that page now, the countdown starts again
    assert s.tourPage == 2 and s.tourSecondsLeft == 10 and s.tiles == [7, 8, 9, 10]
    s.prevGridPage()
    assert s.tourPage == 1
    s.nextTourPage()
    assert s.tourPage == 2 and s.touring


def test_use_pauses_and_resumes_by_itself(tour_store):
    _api, _ctx, s = tour_store
    s.startTour(settings())
    ticks(s, 2)
    s.select(1)  # a click on a tile
    assert s.tourPaused == "use" and s.tourSecondsLeft == 8
    ticks(s, 9)
    assert s.tourPaused == "use" and s.tourSecondsLeft == 8
    ticks(s, 1)
    assert s.tourPaused == ""
    ticks(s, 1)
    assert s.tourSecondsLeft == 7
    s.pauseTour()
    ticks(s, 30)
    s.toggleAudio(1)  # use while paused by hand: stays paused
    assert s.tourPaused == "manual" and s.tourPage == 1
    s.resumeTour()
    assert s.tourPaused == ""


def test_no_pause_on_use_when_off(tour_store):
    _api, _ctx, s = tour_store
    s.startTour(settings(pauseOnUse=False))
    s.select(2)
    assert s.tourPaused == ""


@pytest.mark.parametrize("edit", ["place", "layout", "clear", "group"])
def test_manual_changes_stop_the_tour_and_keep_the_grid(tour_store, edit):
    _api, _ctx, s = tour_store
    s.startTour(settings())
    ticks(s, 10)
    assert s.tiles == [7, 8, 9, 10]
    if edit == "place":
        s.place(20, 0)
        assert s.tiles == [20, 8, 9, 10]
    elif edit == "layout":
        s.setLayoutId("3x3")
        assert s.tiles[:4] == [7, 8, 9, 10]
    elif edit == "clear":
        s.clearAll()
    else:
        s.playGroup(7, "Gate")
    assert not s.touring and s.tourPage == 0


def test_hidden_keeps_counting_and_shows_the_due_page_on_return(tour_store):
    api, _ctx, s = tour_store
    s.startTour(settings())
    s.setTourHidden(True)
    calls = len(api.calls)
    ticks(s, 25)  # two switches while minimised: nothing loaded
    assert len(api.calls) == calls and s.tiles == [1, 2, 3, 4] and s.tourPage == 3
    s.setTourHidden(False)
    assert s.tiles == [11, 12, 13, 14] and s.tourPage == 3


def test_two_failures_show_an_error_and_keep_the_grid(tour_store):
    api, _ctx, s = tour_store
    s.startTour(settings())
    api.fail = True
    ticks(s, 5)  # prefetch fails
    assert s.tourError == ""
    ticks(s, 5)  # switch fails too
    assert s.tourError.startswith("Tour: can't load") and s.tiles == [1, 2, 3, 4] and s.touring
    api.fail = False
    ticks(s, 10)
    assert s.tourError == "" and s.tourPage == 2


def test_no_cameras_stops_the_tour(tour_store):
    _api, ctx, s = tour_store
    s.startTour(settings(source="list", ids=[5, 6]))  # both offline
    assert not s.touring and ctx.errors[-1].startswith("Tour stopped: no online cameras")


def test_view_with_a_tour_starts_it(tour_store):
    _api, ctx, s = tour_store
    s.startTour(settings(source="group", groupId=7, name="Gate", seconds=30))
    assert s.saveView("Night patrol", True) == ""
    assert ctx.prefs.views_saved[0]["tour"]["groupId"] == 7 and s.views[0]["tour"] is True
    assert s.saveView("Plain") == "" and ctx.prefs.views_saved[1]["tour"] is None
    s.stopTour()
    s.openView(s.views[1]["id"])
    assert not s.touring
    s.openView(s.views[0]["id"])
    assert s.touring and s.tourSettings["seconds"] == 30 and s.tourLabel == "Gate"
    s.openView(s.views[1]["id"])  # a view without a tour stops it
    assert not s.touring


def test_user_switch_stops_the_tour(tour_store):
    _api, ctx, s = tour_store
    s.startTour(settings())
    ctx.centralChanged.emit()
    assert not s.touring
