"""Signed media links on the desktop (docs/ESSI-Service-doc/40_EXTERNAL_STREAM_API_PLAN.md §7): tiles keep token-less
sources (a token refresh never restarts a player), the player loads the newest signed URL, app-built node URLs get the
token, and unsigned URLs (MEDIA_AUTH off) pass unchanged."""

from app.core import media_links
from app.features.live.sources import pick_sources, streams_by_profile


def _live(token: str) -> dict:
    q = f"?t={token}" if token else ""
    return {"streams": [{"profile": "main", "rtsp": f"rtsp://10.0.0.5:8554/cam-7/main{q}",
                         "hls": f"http://10.0.0.5:8888/cam-7/main/index.m3u8{q}",
                         "webrtc": f"http://10.0.0.5:8889/cam-7/main{q}", "whep": f"http://10.0.0.5:8889/cam-7/main/whep{q}",
                         "audio_state": "none"}]}


def test_sources_stay_stable_and_player_gets_newest_token():
    first = pick_sources(streams_by_profile(_live("v1.a.b")), "main", "auto")
    assert first["source"] == "rtsp://10.0.0.5:8554/cam-7/main"
    assert first["fallback"] == "http://10.0.0.5:8888/cam-7/main/index.m3u8"
    assert media_links.fresh(first["source"]) == "rtsp://10.0.0.5:8554/cam-7/main?t=v1.a.b"
    second = pick_sources(streams_by_profile(_live("v1.c.d")), "main", "auto")
    assert second["source"] == first["source"]  # same source string: the tile does not reload
    assert media_links.fresh(first["source"]) == "rtsp://10.0.0.5:8554/cam-7/main?t=v1.c.d"
    assert media_links.fresh(first["fallback"]).endswith("index.m3u8?t=v1.c.d")


def test_unsigned_urls_unchanged():
    url = "rtsp://10.0.0.9:8554/cam-9/main"
    assert pick_sources(streams_by_profile(_live("").copy() | {"streams": [{"profile": "main", "rtsp": url,
                        "hls": "h", "webrtc": "w", "audio_state": "none"}]}), "main", "rtsp")["source"] == url
    assert media_links.fresh(url) == url
    assert media_links.strip("http://x/a?video_only=true&t=abc") == "http://x/a?video_only=true"


def test_with_token():
    assert media_links.with_token("http://n:7100/api/v1/media/s/file.mp4", None).endswith("file.mp4")
    assert media_links.with_token("http://n:7100/api/v1/media/s/file.mp4", "tok").endswith("file.mp4?t=tok")
    assert media_links.with_token("http://n/thumb.jpg?at_ms=0&w=240", "tok").endswith("&w=240&t=tok")
