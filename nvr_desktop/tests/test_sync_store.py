"""SyncStore (app/features/playback/sync_store.py): synchronized playback driven with a fake clock, fake players,
a fake Playback store and a fake API. `_tick(now)` is called directly; nothing plays."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QObject, Signal

from app.features.playback import sync_store as ss
from app.features.playback.sync_store import SyncStore
from app.features.playback.timeline import DAY, local_midnight

app = QCoreApplication.instance() or QCoreApplication([])

DAY0 = local_midnight(1_795_000_000_000.0)
H10 = DAY0 + 10 * 3_600_000  # 10:00 local


def iso(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat()


class FakeApi:
    def __init__(self, ranges):
        self.ranges = ranges  # camera id -> [(a, b)]
        self.urls = []

    def timeline(self, cid, profile, a, b):
        segs = [{"start_time": iso(x), "end_time": iso(y), "node_id": 1, "audio_codec": "aac" if cid == 1 else None}
                for x, y in self.ranges.get(cid, [])]
        return SimpleNamespace(to_qml=lambda: {"segments": segs})

    def playlist_url(self, cid, profile, a, b, access, trick=False, fill_gaps=False):
        url = f"http://c/{cid}/{profile}?from={a.timestamp():.0f}&to={b.timestamp():.0f}" + ("&trick" if trick else "")
        if trick:
            return url
        self.urls.append((cid, url))
        return url


class FakePlayer(QObject):
    eofReached = Signal()

    def __init__(self):
        super().__init__()
        self.source, self.playState, self.errorText = "", "idle", ""
        self.paused, self.speed, self.muted, self.suspended = False, 1.0, True, False
        self.videoWidth = self.videoHeight = 0
        self.hwdecCurrent = "d3d11va"
        self.wall = 0.0
        self.seeks, self.steps = [], []
        self.trick = False  # the real player then plays its trickSource (keyframes only)

    @property
    def trickActive(self):
        return self.trick

    def wallClockMs(self):
        return self.wall

    def seekToWallClock(self, t):
        self.seeks.append(t)
        self.wall = t

    def frameStep(self):
        self.steps.append(1)
        self.wall += 40

    def frameBackStep(self):
        self.steps.append(-1)
        self.wall -= 40


class FakePlayback(QObject):
    selectionChanged = Signal()
    playChanged = Signal()

    def __init__(self):
        super().__init__()
        self.cameraId, self.day, self.playFrom, self.playhead = 1, DAY0, 0.0, 0.0
        self.zoom, self.viewStart = DAY, DAY0
        self.calls = []

    def setCamera(self, cid):
        self.calls.append(("setCamera", cid))
        self.cameraId, self.playFrom = cid, 0.0
        self.selectionChanged.emit()
        self.playChanged.emit()

    def openAt(self, cid, profile, t):
        self.calls.append(("openAt", cid, t))
        self.cameraId = cid

    def setDay(self, t):
        self.day = local_midnight(t)
        self.selectionChanged.emit()

    def pan(self, start):
        self.viewStart = start

    def seek(self, t):  # what the events / bookmarks panels call
        self.playFrom = self.playhead = t
        self.playChanged.emit()


class FakeCameras(QObject):
    camerasChanged = Signal()

    def __init__(self):
        super().__init__()
        self.tracked = {}

    def byId(self, cid):
        return {"id": cid, "name": f"Cam {cid}", "streams": [{"profile": "main", "record": True}]}

    def track(self, key, ids):
        self.tracked[key] = list(ids)


class Clock:
    def __init__(self):
        self.mono = 1_000.0
        self.wall = DAY0 + 20 * 3_600_000  # "now" = 20:00 the same day


@pytest.fixture
def env():
    ranges = {1: [(DAY0, DAY0 + 18 * 3_600_000)], 2: [(DAY0, DAY0 + 18 * 3_600_000)],
              3: [(H10 + 60_000, H10 + 120_000)], 4: [(DAY0, DAY0 + 18 * 3_600_000)]}
    api = FakeApi(ranges)
    clock = Clock()
    ctx = SimpleNamespace(central=api, ready=True, toasts=None)
    pb, cams = FakePlayback(), FakeCameras()
    nodes = SimpleNamespace(access=lambda node_id: "lan")
    store = SyncStore(ctx, cams, nodes, pb, mono_ms=lambda: clock.mono, wall_ms=lambda: clock.wall)
    store.fetch = lambda name, fn, ok, **kw: ok(fn())  # synchronous API
    store.setPageShown(True)
    return SimpleNamespace(store=store, api=api, clock=clock, pb=pb, cams=cams)


def attach(env, n):
    """Register one fake player per tile slot; returns them."""
    players = [FakePlayer() for _ in range(n)]
    for i, p in enumerate(players):
        env.store.registerTile(i, p)
    return players


def run(env, players, seconds=0.0, step=250):
    """Advance the fake clock, letting the QML bindings (source <- tiles[i].url) and the players react."""
    t = 0.0
    while True:
        env.store._tick(env.clock.mono)
        for tile, p in zip(env.store.tiles, players):
            if p.source != tile["url"]:
                p.source = tile["url"]
                p.playState = "playing" if tile["url"] else "idle"
                p.wall = env.store._cams[tile["cameraId"]].play_from
        if t >= seconds * 1000:
            break
        env.clock.mono += step
        t += step
        for p in players:  # playing tiles move at their own speed
            if not p.paused and p.playState == "playing" and not p.suspended:
                p.wall += step * p.speed


def test_add_remove_max_six_and_back_to_one(env):
    s, pb = env.store, env.pb
    assert not s.active
    s.addCamera(2)
    assert s.active and s.order == [1, 2] and s.focus == 1
    for cid in (3, 4, 5, 6, 7):
        s.addCamera(cid)
    assert s.order == [1, 2, 3, 4, 5, 6] and not s.canAdd
    assert env.cams.tracked["sync"] == [1, 2, 3, 4, 5, 6]
    s.startAt(H10)
    for cid in (6, 5, 4, 3):
        s.removeCamera(cid)
    s.removeCamera(1)
    assert not s.active and s.order == []
    assert pb.calls[-1] == ("openAt", 2, H10)  # single mode goes on at the same moment


def test_drift_nudge_seek_and_paused_exact(env):
    s = env.store
    s.openMany([1, 2], H10)
    players = attach(env, 2)
    run(env, players, 2)
    t = s._t()
    assert all(abs(p.wall - t) < 250 for p in players)
    players[1].wall = s._t() + 500  # ahead -> slows down
    run(env, players)
    assert players[1].speed == pytest.approx(0.9)
    players[1].wall = s._t() - 1500  # far behind -> seek
    env.clock.mono += 1000
    run(env, players)
    assert players[1].seeks[-1] == pytest.approx(s._t() + ss.SEEK_LEAD_S * 1000, abs=1)  # aims ahead while playing
    s.pause()
    players[0].wall = s._t() + 200
    env.clock.mono += 1000
    run(env, players)
    assert players[0].seeks[-1] == pytest.approx(s._t())
    assert all(p.paused for p in players)


def test_loading_tile_holds_the_clock_at_most_three_seconds(env):
    s = env.store
    s.openMany([1, 2], H10)
    players = attach(env, 2)
    run(env, players, 1)
    s.seek(s._t() + 60_000)  # a seek arms the hold (a stall in the middle of playing does not: next test)
    players[1].playState = "connecting"
    env.store._tick(env.clock.mono)  # the tile reports "loading"
    env.store._tick(env.clock.mono)  # ... and the next tick holds the clock
    t_hold = s._t()
    assert s.waitingFor == "Cam 2"
    for _ in range(4):
        env.clock.mono += 500
        s._tick(env.clock.mono)
    assert s._t() == pytest.approx(t_hold)  # held
    for _ in range(4):
        env.clock.mono += 500
        s._tick(env.clock.mono)
    assert s.waitingFor == "" and s._t() > t_hold  # gave up on it after 3 s


def test_gap_tile_waits_and_all_in_gap_jumps(env):
    s = env.store
    s.openMany([3, 1], H10)  # camera 3 records 10:01-10:02 only
    players = attach(env, 2)
    run(env, players)
    tile = s.tiles[0]
    assert tile["state"] == "gap" and tile["nextAt"] == H10 + 60_000
    assert players[0].paused
    s.removeCamera(1)  # back to one -> single mode
    s.openMany([3, 2], H10 + 30 * 60_000)  # 10:30: camera 2 has video, so no jump
    players = attach(env, 2)
    run(env, players)
    assert s._t() == pytest.approx(H10 + 30 * 60_000, abs=1)
    env.api.ranges[2] = [(H10, H10 + 60_000), (H10 + 3_600_000, H10 + 7_200_000)]
    s.openMany([3, 2], H10 + 30 * 60_000)  # both in a gap -> jump to 11:00
    run(env, attach(env, 2))
    assert s._t() == pytest.approx(H10 + 3_600_000, abs=1)
    s.seek(DAY0 + 19 * 3_600_000)  # nothing more today -> paused
    run(env, attach(env, 2))
    assert not s.playing


def test_focus_follows_playback_and_only_star_is_audible(env):
    s, pb = env.store, env.pb
    s.openMany([1, 2, 4], H10)
    players = attach(env, 3)
    s.setFocus(2)
    assert pb.cameraId == 2 and ("setCamera", 2) in pb.calls
    s.setListen(True)
    run(env, players)
    assert [p.muted for p in players] == [True, False, True]
    pb.seek(H10 + 600_000)  # events panel jumps: the clock follows
    assert s._t() == pytest.approx(H10 + 600_000)


def test_hidden_tiles_are_suspended(env):
    s = env.store
    s.openMany([1, 2, 4], H10)
    players = attach(env, 3)
    s.setLayout("1+1")
    run(env, players)
    assert [p.suspended for p in players] == [False, False, True]
    s.toggleEnlarge(2)
    assert [p.suspended for p in players] == [True, False, True]
    s.clearEnlarge()
    s.setPageShown(False)
    assert all(p.suspended for p in players)


def test_playlist_rebuilt_only_on_start_seek_outside_and_eof(env):
    s = env.store
    s.openMany([1, 2], H10)
    players = attach(env, 2)
    run(env, players, 5)
    built = len(env.api.urls)
    assert built == 2  # once per camera, not per tick
    s.seek(H10 + 1000)  # inside the playlist: no rebuild
    run(env, players, 1)
    assert len(env.api.urls) == 2
    s.seek(H10 - 3_600_000)  # before it: rebuild both
    run(env, players)
    assert len(env.api.urls) == 4
    env.clock.mono += 4000
    players[0].eofReached.emit()
    run(env, players)
    assert len(env.api.urls) == 5


def test_frame_step_moves_the_clock_to_the_star_tile(env):
    s = env.store
    s.openMany([1, 2], H10)
    players = attach(env, 2)
    run(env, players, 1)
    s.stepFrame(1)
    assert players[0].steps == [1] and not s.playing
    s._after_step()
    assert s._t() == pytest.approx(players[0].wall)


def test_frame_back_and_bad_step_positions_use_exact_seeks(env):
    s = env.store
    s.openMany([1, 2], H10)
    players = attach(env, 2)
    run(env, players, 2)
    s.stepFrame(1)
    s._after_step()  # good step: 40 ms learned
    t = s._t()
    s.stepFrame(-1)  # back: the clock moves one frame time, every tile seeks there exactly
    assert s._t() == pytest.approx(t - 40) and players[0].steps == [1]
    env.clock.mono += 1000
    run(env, players)
    assert all(p.seeks[-1] == pytest.approx(t - 40) for p in players)
    t = s._t()
    s.stepFrame(1)
    players[0].wall = 1_577_836_800_000.0 + 352_000  # mpv reported a 2020 position
    s._after_step()
    assert s._t() == pytest.approx(t + 40)  # one frame, not 2020


def test_bad_or_stale_position_is_not_drift(env):
    s = env.store
    s.openMany([1, 2], H10)
    players = attach(env, 2)
    run(env, players, 1)
    players[0].wall = 1_577_836_800_000.0  # time-pos 0 = 2020-01-01: a fresh load
    n = len(players[0].seeks)
    env.clock.mono += 1000
    s._tick(env.clock.mono)
    assert len(players[0].seeks) == n and s.tiles[0]["state"] == "loading"


def test_loading_player_is_not_touched(env):
    s = env.store
    s.openMany([1, 2], H10)
    players = attach(env, 2)
    run(env, players, 1)
    s.pause()
    players[0].playState = "connecting"
    players[0].paused = False
    s._tick(env.clock.mono)
    assert players[0].paused is False  # no mpv write while it opens the playlist
    assert players[1].paused is True


def test_today_newest_recording_holds_instead_of_stopping(env):
    s, clock = env.store, env.clock
    end = DAY0 + 18 * 3_600_000  # last uploaded chunk of cameras 1 and 2
    clock.wall = end + 30_000    # 30 s later: still recording, the next chunk isn't uploaded yet
    s.openMany([1, 2], end - 2000)
    players = attach(env, 2)
    run(env, players, 4)
    assert s.playing and s.waitingFor == "new recordings"   # held, not stopped
    assert s._t() == pytest.approx(end, abs=300)
    assert s.tiles[0]["state"] == "gap" and s.tiles[0]["edge"] is True
    env.api.ranges[1] = env.api.ranges[2] = [(DAY0, end + 10_000)]  # the next chunk arrives
    env.clock.mono += ss.EDGE_POLL_MS
    run(env, players, 2)
    assert s.waitingFor == "" and s._t() > end + 1000 and s.tiles[0]["state"] == "playing"
    clock.wall = end + 10_000 + 400_000  # nothing new for minutes: a real end, playback stops
    s.seek(end + 9000)
    run(env, players, 3)
    assert not s.playing


def test_new_players_start_one_per_tick(env):
    s = env.store
    s.openMany([1, 2, 4], H10)
    attach(env, 3)
    s._tick(env.clock.mono)
    assert [bool(t["url"]) for t in s.tiles] == [True, False, False]  # one mpv + render context per tick
    s._tick(env.clock.mono + 250)
    assert [bool(t["url"]) for t in s.tiles] == [True, True, False]


def test_heavy_text(env):
    s = env.store
    s.openMany([1, 2], H10)
    players = attach(env, 2)
    for p in players:
        p.videoWidth, p.videoHeight, p.hwdecCurrent = 3840, 2160, "no"
    run(env, players)
    assert s.heavy.startswith("Heavy: 2 cameras are above 1080p.") and s.heavy.endswith("Decoding on the CPU.")


def test_lanes_and_union(env):
    s = env.store
    s.openMany([3, 2], H10)
    assert [lane["id"] for lane in s.lanes] == [3, 2]
    assert s.unionRanges == [{"a": DAY0, "b": DAY0 + 18 * 3_600_000}]


def test_day_change_stops_and_reloads(env):
    s, pb = env.store, env.pb
    s.openMany([1, 2], H10)
    assert s.started
    pb.setDay(DAY0 - DAY / 2)
    assert not s.started and not s.playing and s._day == local_midnight(DAY0 - DAY / 2)


def test_timer_constants_match_web():
    assert ss.HOLD_LIMIT_MS == 3000 and ss.TICK_MS == 250


def test_above_4x_tiles_switch_to_keyframes_and_use_the_gop_aware_drift(env):
    s = env.store
    s.openMany([1, 2], H10)
    players = attach(env, 2)
    run(env, players, 1)
    assert all(t["trickUrl"].endswith("&trick") for t in s.tiles) and not s.trick
    assert not any(p.trick for p in players)
    s.setSpeed(4)
    run(env, players, 1)
    assert not any(p.trick for p in players)  # full decode up to 4x
    s.setSpeed(16)
    run(env, players)
    assert all(p.trick for p in players) and s.trick
    assert {t["state"] for t in s.tiles} == {"loading"}  # one reload each
    run(env, players, 2)
    assert all(p.speed == 16 for p in players)
    env.clock.mono += 1000  # past the seek settle time
    seeks = len(players[1].seeks)
    players[1].wall = s._t() - 3000  # the keyframe on screen lags T by up to one GOP: fine, no nudge
    run(env, players)
    assert len(players[1].seeks) == seeks and players[1].speed == 16
    players[1].wall = s._t() - 20_000  # really off: seek (aiming ahead by the lead)
    run(env, players)
    assert players[1].seeks[-1] == pytest.approx(s._t() + ss.SEEK_LEAD_S * 1000 * 16, abs=1)
    s.pause()  # paused at 16x: still keyframes (a pause must not reload six playlists)
    run(env, players)
    assert all(p.trick for p in players) and s.trick
    t0 = s._t()
    s.stepFrame(1)  # a frame step asks for exact frames: full playlists, the clock moves one frame time
    run(env, players)
    assert not any(p.trick for p in players) and not s.trick and s._t() == pytest.approx(t0 + ss.DEFAULT_FRAME_MS)
    s.play()  # play (or a speed change) = keyframes again
    run(env, players)
    assert all(p.trick for p in players)


def test_a_stall_while_playing_does_not_hold_the_clock(env):
    """Web ea5f226b: at 16x keyframe tiles stall often; holding for each made the clock crawl at ~1x."""
    s = env.store
    s.openMany([1, 2], H10)
    players = attach(env, 2)
    s.setSpeed(16)
    run(env, players, 2)  # started, arm over
    assert s._armed_at is None
    t0 = s._t()
    players[1].playState = "connecting"  # a stall mid-play
    for _ in range(4):
        env.clock.mono += 500
        s._tick(env.clock.mono)
    assert s.waitingFor == "" and s._t() - t0 == pytest.approx(2000 * 16, rel=0.05)  # the clock keeps 16x
    players[1].playState = "playing"
    s.seek(s._t() + 60_000)  # a seek arms again: a loading tile may hold
    players[1].playState = "connecting"
    s._tick(env.clock.mono)
    s._tick(env.clock.mono)
    assert s.waitingFor == "Cam 2"


def test_ended_when_the_recordings_run_out(env):
    s = env.store
    s.openMany([1, 2], DAY0 + 18 * 3_600_000 - 2000)  # 2 s before both recordings end (no more that day)
    players = attach(env, 2)
    run(env, players, 4)
    assert not s.playing and s.ended
    s.seek(H10)
    assert not s.ended


def test_dragging_the_playhead_shows_keyframes_and_plays_exactly_on_release(env):
    s = env.store
    s.openMany([1, 2], H10)
    players = attach(env, 2)
    run(env, players, 1)
    s.scrubStart()
    assert s.trick and not s.playing
    run(env, players)
    assert all(p.trick for p in players)
    run(env, players, 1)
    back = H10 - 600_000  # before the playlists' start: the keyframes playlist covers the whole day
    s.scrubTo(back)
    run(env, players, 1)
    assert s._t() == pytest.approx(back)
    assert all(p.seeks[-1] == pytest.approx(back) for p in players)  # paused: the keyframe at T, no lead
    urls_before = len(env.api.urls)
    players[0].wall = back - 800  # the keyframe on screen is < 1 s before T: no new seek
    seeks = len(players[0].seeks)
    run(env, players, 1)
    assert len(players[0].seeks) == seeks
    assert len(env.api.urls) == urls_before  # no playlist rebuild while dragging
    s.scrubEnd(back)
    run(env, players)
    assert not s.trick and s.playing and not any(p.trick for p in players)
    assert len(env.api.urls) == urls_before + 2  # T left the normal playlists: rebuilt at once
    assert all(s._cams[c].play_from <= back for c in (1, 2))


def test_scrub_end_keeps_a_paused_clock_paused(env):
    s = env.store
    s.openMany([1, 2], H10)
    players = attach(env, 2)
    run(env, players, 1)
    s.pause()
    s.scrubStart()
    s.scrubTo(H10 + 30_000)
    s.scrubEnd(H10 + 30_000)
    assert not s.playing and s._t() == pytest.approx(H10 + 30_000)


def test_gop_is_learnt_from_small_steps_while_playing_only(env):
    s = env.store
    s.openMany([1, 2], H10)
    players = attach(env, 2)
    run(env, players, 1)
    s.scrubStart()
    run(env, players, 1)
    s.scrubTo(H10 + 3_600_000)  # a one-hour jump while dragging must not become the "GOP"
    run(env, players, 1)
    assert all(s._cams[c].gop_ms == 0 for c in (1, 2))
    players[0].wall = s._t() - 30_000  # paused: 30 s behind is far more than any GOP -> seek
    seeks = len(players[0].seeks)
    run(env, players, 1)
    assert len(players[0].seeks) > seeks
