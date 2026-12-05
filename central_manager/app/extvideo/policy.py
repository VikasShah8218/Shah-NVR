"""Which download links we accept from ENS (ENS_VMS_INTEGRATION.md §6.4; reference VMS util/outbound.py).

A link must be a string of at most 4096 characters without '#', backslash, spaces or control characters, and its
origin (scheme + host + port) must be exactly one of ENS_DOWNLOAD_ORIGINS. Production origins are https; an http
origin is accepted only when it is listed (the local ENS simulator).
"""

from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

from settings.settings import settings


class PolicyError(Exception):
    pass


def origin_of(url: str) -> tuple[str, str, int]:
    parts = urlsplit(url)
    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https") or not parts.hostname:
        raise PolicyError("not an http(s) URL")
    try:
        port = parts.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise PolicyError("bad port") from exc
    return scheme, parts.hostname.lower(), port


def check_download_url(url: object) -> str:
    if not isinstance(url, str) or not url or len(url) > 4096:
        raise PolicyError("invalid ENS recording URL")
    if any(ch in url for ch in "#\\ ") or any(ord(ch) < 32 for ch in url):
        raise PolicyError("ENS recording URL has characters that are not allowed")
    allowed = settings.ens_download_origins
    if not allowed:
        raise PolicyError("no trusted ENS download origin is configured")
    target = origin_of(url)
    trusted = set()
    for origin in allowed:
        try:
            trusted.add(origin_of(origin))
        except PolicyError:
            continue
    if target not in trusted:
        raise PolicyError("ENS recording URL origin is not allowed")
    return url


def link_expiry(url: str) -> datetime | None:
    """The `expires=` epoch of an ENS signed link (we never try after it)."""
    try:
        value = parse_qs(urlsplit(url).query).get("expires", [None])[0]
        return datetime.fromtimestamp(int(value), tz=timezone.utc) if value else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None
