"""Signed media links for outside API clients and (MEDIA_AUTH on) our own users (40_EXTERNAL_STREAM_API_PLAN.md §5, §7)."""

from __future__ import annotations

import logging
import secrets as _secrets
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.extapi import tokens
from settings.settings import settings

logger = logging.getLogger("central.media")

_RUN_SECRET = _secrets.token_urlsafe(32)  # used only when MEDIA_TOKEN_SECRET is empty (MEDIA_AUTH off)


def secret() -> str:
    return settings.MEDIA_TOKEN_SECRET or _RUN_SECRET


def accepted_secrets() -> list[str]:
    return [s for s in (secret(), settings.MEDIA_TOKEN_SECRET_OLD) if s]


def check_settings() -> None:
    """Called on start: MEDIA_AUTH on needs a real shared secret (the nodes must know it)."""
    if settings.MEDIA_AUTH and len(settings.MEDIA_TOKEN_SECRET) < 32:
        raise RuntimeError("MEDIA_AUTH=true needs MEDIA_TOKEN_SECRET (at least 32 characters, the same on every media "
                           "node). Generate one with: py -c \"import secrets; print(secrets.token_urlsafe(48))\"")
    if not settings.MEDIA_TOKEN_SECRET:
        logger.info("MEDIA_TOKEN_SECRET not set: signed recorded links last only until central restarts")


def fingerprint() -> str:
    return tokens.fingerprint(settings.MEDIA_TOKEN_SECRET)


def user_subject(principal) -> str:
    return f"u:{principal.user_id or 'local'}"


def make(subject: str, kind: str, camera, ttl: int, profile: str = "*", **extra) -> tuple[str, int]:
    return tokens.make(secret(), subject, kind, camera, ttl, profile, **extra)


def verify(token: str) -> dict:
    return tokens.verify(token, accepted_secrets())


def with_token(url: str, token: str | None, name: str = "t") -> str:
    if not token:
        return url
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != name] + [(name, token)]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def live_urls(node, stream, access: str, token: str | None) -> dict:
    """Where a stream plays live on its node; every URL carries the token when there is one."""
    host = node.media_host_for(access)
    scheme = node.media_scheme_for(access)
    path = stream.path_name()
    page = f"{scheme}://{host}:{node.webrtc_port_for(access)}/{path}"
    return {
        "rtsp": with_token(f"rtsp://{host}:{node.rtsp_port_for(access)}/{path}", token),
        "hls": with_token(f"{scheme}://{host}:{node.hls_port_for(access)}/{path}/index.m3u8", token),
        "webrtc": with_token(page, token),
        "whep": with_token(f"{page}/whep", token),
    }


def internal_token(principal, kind: str, camera, profile: str = "*", ttl: int | None = None, **extra) -> str | None:
    """Our own users' token, or None while MEDIA_AUTH is off (links stay exactly as before)."""
    if not settings.MEDIA_AUTH:
        return None
    return make(user_subject(principal), kind, camera, ttl or settings.MEDIA_TOKEN_TTL_SECONDS, profile, **extra)[0]
