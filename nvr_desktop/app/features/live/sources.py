"""Which URL a live video surface plays. Used by the Live View tiles and the camera preview.

Desktop protocols: "auto" = RTSP (lowest delay), falling back to LL-HLS when RTSP fails;
"rtsp" = RTSP only; "hls" = LL-HLS only. mpv cannot play WebRTC/WHEP, so there is no WebRTC option.
"""

from __future__ import annotations

from app.core import media_links

EMPTY = {"source": "", "fallback": "", "protocol": "", "rtsp": "", "error": ""}


def streams_by_profile(live: dict) -> dict[str, dict]:
    """Index live streams without dropping capability metadata (notably audio).

    Signed URLs (server MEDIA_AUTH on) are kept token-less here, so a token refresh does not restart a tile; the
    player adds the newest token on every load (app/core/media_links.py)."""
    out = {}
    for s in live.get("streams", []):
        row = dict(s)
        for key in ("rtsp", "hls", "webrtc", "whep"):
            if row.get(key):
                row[key] = media_links.remember(row[key])
        out[s["profile"]] = row
    return out


def pick_sources(streams: dict[str, dict] | None, profile: str, protocol: str, error: str = "") -> dict:
    """{source, fallback, protocol, rtsp, error} for one video surface."""
    if not streams:
        return {**EMPTY, "error": error}
    urls = streams.get(profile) or next(iter(streams.values()))
    if protocol == "hls":
        return {**urls, "source": urls["hls"], "fallback": "", "protocol": "LL-HLS", "error": ""}
    fallback = urls["hls"] if protocol == "auto" else ""
    return {**urls, "source": urls["rtsp"], "fallback": fallback, "protocol": "RTSP", "error": ""}
