"""Signed media links (docs/ESSI-Service-doc/40_EXTERNAL_STREAM_API_PLAN.md §7).

With the server's MEDIA_AUTH on, every live URL from central carries a short-lived token (?t=) and every /live refresh
brings a new one. Tiles keep the URL *without* the token as their source, so a token refresh never restarts a player;
the player swaps in the newest signed URL on every load (play, reconnect, retry) through `fresh()`.
With MEDIA_AUTH off there are no tokens and every URL passes unchanged.
"""

from __future__ import annotations

import threading
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_lock = threading.Lock()
_latest: dict[str, str] = {}  # URL without its token -> newest signed URL


def strip(url: str) -> str:
    if not url or "t=" not in url:
        return url
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "t"]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def remember(url: str) -> str:
    """Store the newest signed form of `url`; returns the stable (token-less) URL to use as a source."""
    if not url:
        return url
    stable = strip(url)
    if stable != url:
        with _lock:
            _latest[stable] = url
    return stable


def fresh(url: str) -> str:
    """The newest signed URL for a (token-less or older) URL; unchanged when nothing is known."""
    if not url:
        return url
    with _lock:
        return _latest.get(strip(url), url)


def with_token(url: str, token: str | None) -> str:
    """Add a media token to a node URL built by the app (thumbnails, downloads); None = MEDIA_AUTH off."""
    if not token:
        return url
    return f"{url}{'&' if '?' in url else '?'}t={token}"
