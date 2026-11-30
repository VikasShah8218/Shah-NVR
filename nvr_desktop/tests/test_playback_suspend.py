"""Playback tiles hidden by the synchronized-playback layout (MpvPlayer.suspended in playback mode) and the
end-of-playlist signal. Fake mpv, no network."""

import pytest

from settings.settings import settings

if not (settings.MPV_DLL_DIR / "libmpv-2.dll").exists():
    pytest.skip("libmpv-2.dll not installed (see README)", allow_module_level=True)

from app.video.loader import prepare_libmpv  # noqa: E402

prepare_libmpv(settings.MPV_DLL_DIR)

from PySide6.QtCore import QCoreApplication  # noqa: E402

from app.video.player import MpvPlayer  # noqa: E402

URL = "http://central/api/v1/playback/1/main/index.m3u8?from=a&to=b"


class FakeMpv(dict):
    def __init__(self):
        super().__init__(pause=False)
        self.loads, self.commands = [], []

    def loadfile(self, url):
        self.loads.append(url)

    def command(self, *args):
        self.commands.append(args)


@pytest.fixture(scope="module", autouse=True)
def app():
    yield QCoreApplication.instance() or QCoreApplication([])


def playing():
    p = MpvPlayer()
    p.mode = "playback"
    fake = FakeMpv()
    p.bridge.player = fake
    p._source = p._active_source = URL
    p._stopped = False
    p._render_ready = True
    p._handle_mpv_event("prop:video-params", {"w": 1920, "h": 1080})
    return p, fake


def test_playback_suspend_pauses_and_resume_does_not_reconnect():
    p, fake = playing()
    p.suspended = True
    assert p.suspended and fake["pause"] is True
    assert not p._watchdog.isActive()
    p.suspended = False
    assert not p.suspended
    assert fake.loads == [] and fake.commands == []  # no reload, no stop: the store seeks / unpauses
    assert p.playState == "playing"


def test_source_set_while_hidden_loads_on_resume():
    p, fake = playing()
    p.suspended = True
    p._load_active_source()  # e.g. the store gave the hidden tile a new playlist
    assert fake.loads == []
    p.suspended = False
    assert fake.loads == [URL]


def test_eof_reached_in_playback_emits_signal():
    p, _ = playing()
    hits = []
    p.eofReached.connect(lambda: hits.append(1))
    p._handle_mpv_event("prop:eof-reached", True)
    p._handle_mpv_event("prop:eof-reached", False)
    assert hits == [1]
    assert p.playState == "playing"  # no reconnect logic in playback
