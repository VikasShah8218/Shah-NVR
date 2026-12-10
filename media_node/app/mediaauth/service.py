"""Signed media link checks on the node (docs/ESSI-Service-doc/40_EXTERNAL_STREAM_API_PLAN.md §6).

* Live: MediaMTX (authMethod http) asks POST /internal/mtx/auth once per new viewer (RTSP connection, WebRTC session,
  HLS session: measured in the spike, §14.1). A playing viewer is never checked again, so it plays as long as it stays.
* Recorded media + export files: every request carries ?t=. A recorded HLS viewing that keeps fetching keeps working
  after the token expires ("sticky", §6.5): the same token + camera + client IP, with gaps under HLS_STICKY_IDLE_SECONDS.
* Central pushes the revoked list in every heartbeat answer (§6.3).
"""

from __future__ import annotations

import hashlib
import ipaddress
import logging
import re
import time
from contextvars import ContextVar
from urllib.parse import parse_qs

from fastapi import HTTPException, Request

from app.mediaauth import tokens
from settings.settings import settings

logger = logging.getLogger("node.mediaauth")

PATH_RE = re.compile(r"^cam-(\d+)/([A-Za-z0-9_-]+)$")


class _State:
    def __init__(self) -> None:
        self.revoked: dict[str, int] = {}  # subject -> not-before epoch (from central)
        self.central_fp: str | None = None
        self.sticky: dict[tuple[str, int, str], tuple[float, float]] = {}  # (token hash, camera, ip) -> (first, last)
        self.sticky_payload: dict[tuple[str, int, str], dict] = {}  # same key -> token payload (revocation check)
        self.last_mismatch_log = 0.0
        self.denials = 0


state = _State()


def enabled() -> bool:
    return settings.MEDIA_AUTH


def secrets() -> list[str]:
    return [s for s in (settings.MEDIA_TOKEN_SECRET, settings.MEDIA_TOKEN_SECRET_OLD) if s]


def fingerprint() -> str:
    return tokens.fingerprint(settings.MEDIA_TOKEN_SECRET)


def report() -> dict:
    """For the heartbeat: central compares the fingerprint with its own."""
    return {"enabled": enabled(), "secret_fp": fingerprint(), "denials": state.denials}


def apply_central(data: dict | None) -> None:
    """The heartbeat answer's media_auth: revoked list + central's fingerprint."""
    if not data:
        return
    revoked = data.get("revoked")
    if isinstance(revoked, dict):
        state.revoked = {str(k): int(v) for k, v in revoked.items()}
    fp = data.get("secret_fp")
    if fp is not None:
        state.central_fp = fp
        if enabled() and fp != fingerprint() and time.monotonic() - state.last_mismatch_log > 60:
            state.last_mismatch_log = time.monotonic()
            logger.error("MEDIA_TOKEN_SECRET differs from central's: every signed link will be refused. "
                         "Use the same value in both .env files")


def is_loopback(ip: str | None) -> bool:
    try:
        return ip is not None and ipaddress.ip_address(ip).is_loopback
    except ValueError:
        return False


def _revoked(payload: dict) -> bool:
    return payload.get("iat", 0) < state.revoked.get(payload.get("s", ""), 0)


def check(token: str | None, kind: str, camera_id: int | None = None, profile: str | None = None,
          export_id: str | None = None, ip: str | None = None, sticky: bool = False) -> str | None:
    """None when allowed, else a short reason (logged, never sent in detail to the client)."""
    if not token:
        return "no token"
    try:
        payload = tokens.verify(token, secrets())
    except tokens.TokenError as exc:
        if exc.code == "expired" and sticky:
            return _sticky_continue(token, camera_id, ip)
        return exc.code
    if payload.get("k") != kind:
        return f"token kind {payload.get('k')} is not {kind}"
    if camera_id is not None and not tokens.allows_camera(payload, camera_id):
        return "token is for another camera"
    if profile is not None and not tokens.allows_profile(payload, profile):
        return "token is for another stream"
    if export_id is not None and payload.get("x") != export_id:
        return "token is for another export"
    if _revoked(payload):
        return "revoked"
    if sticky and camera_id is not None:
        _sticky_touch(token, camera_id, ip, payload)
    return None


# ---------------------------------------------------------------- sticky recorded viewing (§6.5)

def _key(token: str, camera_id: int | None, ip: str | None) -> tuple[str, int, str]:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:24], camera_id or 0, ip or ""


def _sticky_touch(token: str, camera_id: int, ip: str | None, payload: dict) -> None:
    now = time.monotonic()
    key = _key(token, camera_id, ip)
    first, _ = state.sticky.get(key, (now, now))
    state.sticky[key] = (first, now)
    state.sticky_payload[key] = payload
    if len(state.sticky) > 20000:
        prune()


def _sticky_continue(token: str, camera_id: int | None, ip: str | None) -> str | None:
    """An expired token is still good for a viewing that is under way (same token, camera, IP, no long pause)."""
    key = _key(token, camera_id, ip)
    entry = state.sticky.get(key)
    now = time.monotonic()
    if entry is None:
        return "expired"
    first, last = entry
    if now - last > settings.HLS_STICKY_IDLE_SECONDS:
        state.sticky.pop(key, None)
        return "expired (viewing paused too long)"
    if settings.HLS_STICKY_MAX_HOURS and now - first > settings.HLS_STICKY_MAX_HOURS * 3600:
        return "expired (viewing longer than HLS_STICKY_MAX_HOURS)"
    payload = state.sticky_payload.get(key) or {}
    if _revoked(payload):
        state.sticky.pop(key, None)
        return "revoked"
    state.sticky[key] = (first, now)
    return None


def prune() -> None:
    cutoff = time.monotonic() - settings.HLS_STICKY_IDLE_SECONDS
    payloads = state.sticky_payload
    for key in [k for k, (_, last) in state.sticky.items() if last < cutoff]:
        state.sticky.pop(key, None)
        payloads.pop(key, None)


# ---------------------------------------------------------------- request helpers (recorded media, exports)

_request: ContextVar[Request | None] = ContextVar("media_request", default=None)


async def capture_request(request: Request) -> None:
    """Router dependency: keeps the request so _segment() can check the token once it knows the camera."""
    _request.set(request)


def _deny(reason: str, what: str, ip: str | None) -> None:
    state.denials += 1
    logger.info("Refused %s from %s: %s", what, ip, reason)
    raise HTTPException(401, "A valid media link token (?t=) is required", headers={"X-Media-Auth": "denied"})


def require(kind: str, camera_id: int | None = None, export_id: str | None = None, sticky: bool = False,
            request: Request | None = None) -> None:
    """Raise 401 unless MEDIA_AUTH is off, the caller is this PC, or the request's ?t= allows it."""
    if not enabled():
        return
    request = request or _request.get()
    if request is None:
        return  # not called from a request (internal use)
    ip = request.client.host if request.client else None
    if is_loopback(ip):
        return
    reason = check(request.query_params.get("t"), kind, camera_id, None, export_id, ip, sticky)
    if reason:
        _deny(reason, f"{kind} {request.url.path}", ip)


# ---------------------------------------------------------------- MediaMTX hook (§6.1)

def _token_from_hook(body: dict) -> str | None:
    query = parse_qs(body.get("query") or "")
    if query.get("t"):
        return query["t"][0]
    if body.get("token"):  # Authorization: Bearer (HLS / WebRTC)
        return body["token"]
    if body.get("user") == "t" and body.get("password"):  # rtsp://t:<token>@host/...
        return body["password"]
    return None


def _publish_decision(body: dict) -> tuple[bool, str]:
    """Field Streams (51_FIELD_STREAMS_PLAN.md §4.5): a pushed stream needs a "pub" token for exactly this path,
    made by central for one session. Pulled camera paths are never publishable (their source is the camera)."""
    if not settings.FIELD_ENABLED:
        return False, "publishing is not allowed"
    match = PATH_RE.match(body.get("path") or "")
    if not match:
        return False, f"unknown path {body.get('path')!r}"
    from app.node.utils import runtime

    camera_id, profile = int(match.group(1)), match.group(2)
    cam = runtime.assignments.get(camera_id) or {}
    if not any(s.get("profile") == profile and s.get("source_url") == "publisher" for s in cam.get("streams") or []):
        return False, "not a publisher path"
    reason = check(_token_from_hook(body), "pub", camera_id, profile)
    return (reason is None), (reason or "publish token ok")


def mtx_decision(body: dict) -> tuple[bool, str]:
    action = body.get("action")
    if action in ("api", "metrics", "pprof"):
        return True, "excluded action"
    if action == "publish":
        return _publish_decision(body)
    if is_loopback(body.get("ip")):
        return True, "this PC"
    match = PATH_RE.match(body.get("path") or "")
    if not match:
        return False, f"unknown path {body.get('path')!r}"
    reason = check(_token_from_hook(body), "live", int(match.group(1)), match.group(2))
    return (reason is None), (reason or "token ok")
