"""Keyframes-only ("trick") playback (docs/IFRAME_SCRUBBING_PLAN.md): MpvPlayer.trick / trickSource, the speed
threshold and the trick drift rule. Fake mpv, no network."""

import pytest

from app.features.playback.sync_clock import TRICK_BEHIND_MIN_MS, trick_drift_action
from app.features.playback.transport import RATES, TRICK_MIN_RATE, uses_trick
from settings.settings import settings


def test_threshold_full_decode_up_to_4x_keyframes_from_8x():
    assert [r for r in RATES if uses_trick(r)] == [8, 16]
    assert not uses_trick(4 * 1.1) and uses_trick(8 * 0.9)  # sync's +-10 % nudge never crosses it
    assert uses_trick(-16) and 4 < TRICK_MIN_RATE < 8


def test_trick_drift_allows_one_gop_behind_and_the_seek_lead_ahead():
    t = 1_000_000.0
    assert trick_drift_action(t - 3000, t, 8).kind == "none"                       # keyframe still on screen
    assert trick_drift_action(t - TRICK_BEHIND_MIN_MS - 1, t, 8).kind == "seek"
    assert trick_drift_action(t - 7000, t, 16).kind == "none"                     # 500 ms x 16
    assert trick_drift_action(t - 9000, t, 16).kind == "seek"
    assert trick_drift_action(t - 9000, t, 16, gop_ms=10_000).kind == "none"      # long-GOP camera
    assert trick_drift_action(t + 6000, t, 16, lead_ms=6400).kind == "none"       # landed ahead on purpose
    assert trick_drift_action(t + 2000, t, 16).kind == "seek"
    assert trick_drift_action(t - 3000, t, 8).kind != "nudge"


if (settings.MPV_DLL_DIR / "libmpv-2.dll").exists():
    from app.video.loader import prepare_libmpv

    prepare_libmpv(settings.MPV_DLL_DIR)
    from PySide6.QtCore import QCoreApplication

    from app.video.player import MpvPlayer

    URL = "http://central/api/v1/playback/1/index.m3u8?start=a&end=b"
    TRICK = URL + "&trick=true"

    class FakeMpv(dict):
        def __init__(self):
            super().__init__(pause=False)
            self.loads, self.commands = [], []

        def loadfile(self, url, **options):
            self.loads.append((url, options.get("start")))

        def command(self, *args):
            self.commands.append(args)

        def seek(self, *args, **kw):
            self.commands.append(("seek", args, kw))

    @pytest.fixture(scope="module", autouse=True)
    def app():
        yield QCoreApplication.instance() or QCoreApplication([])

    def turn():
        QCoreApplication.processEvents()  # the deferred trick switch

    def playing(trick_source=TRICK):
        p = MpvPlayer()
        p.mode = "playback"
        fake = FakeMpv()
        p.bridge.player = fake
        p._source = p._active_source = URL
        p.trickSource = trick_source
        p._stopped = False
        p._render_ready = True
        p._handle_mpv_event("prop:time-pos", 218_282_410.5)
        p._handle_mpv_event("playback-restart", None)
        return p, fake

    def test_trick_on_loads_the_keyframes_playlist_at_the_current_position():
        p, fake = playing()
        assert not p.trickActive
        p.trick = True
        turn()
        assert fake.loads == [(TRICK, "218282410.500")]
        assert p.activeSource == TRICK and p.trickActive
        p._handle_mpv_event("prop:time-pos", 218_282_500.0)
        p.trick = False
        turn()
        assert fake.loads[-1] == (URL, "218282500.000") and not p.trickActive

    def test_trick_keeps_reverse_play_going():
        p, fake = playing()
        p.startReverse(0)
        assert p.reversing
        p.trick = True
        turn()
        assert p.reversing and fake.loads[-1][0] == TRICK

    def test_no_trick_source_means_no_switch():
        p, fake = playing(trick_source="")
        p.trick = True
        turn()
        assert fake.loads == [] and p.activeSource == URL and not p.trickActive

    def test_new_trick_source_while_on_reloads_it():
        p, fake = playing()
        p.trick = True
        turn()
        p.trickSource = TRICK + "&x"
        turn()
        assert fake.loads[-1][0] == TRICK + "&x"

    def test_new_source_plays_the_wanted_playlist():
        p, fake = playing()
        p.trick = True
        turn()
        p.source = URL + "&2"       # the store rebuilt both playlists: play() runs from the timer
        p.trickSource = TRICK + "&2"
        assert p._play_timer.isActive()
        p.play()
        assert fake.loads[-1] == (TRICK + "&2", None)

    def test_trick_off_and_a_new_source_in_the_same_turn_load_once():
        p, fake = playing()
        p.trick = True
        turn()
        n = len(fake.loads)
        p.trick = False             # SyncStore: released + T left the playlist -> rebuilt in the same tick
        p.source = URL + "&3"
        p.trickSource = TRICK + "&3"
        turn()
        assert fake.loads[n:] == [(URL + "&3", None)]

    def test_live_mode_ignores_trick():
        p, fake = playing()
        p.mode = "live"
        p.trick = True
        turn()
        assert fake.loads == [] and p.activeSource == URL
