"""External stream API logic (docs/ESSI-Service-doc/40_EXTERNAL_STREAM_API_PLAN.md §4): API client authentication,
rate limit, camera lookup by id or ESSI name, camera rows and fleet status, the revoked list for the nodes."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request
from tortoise.expressions import Q

from app.auth import scope as access
from app.auth.principal import Principal
from app.cameras.models import Camera, CameraStream, StreamStatus
from app.extapi import keys
from app.extapi.models import ApiClient
from app.hierarchy.services import placements_out
from settings.settings import settings
from utilities.common import utcnow

logger = logging.getLogger("central.extapi")

# Stream states in which the camera's video plays now (or connects on demand).
ACTIVE_STATES = {StreamStatus.STREAMING, StreamStatus.RECORDING, StreamStatus.NOT_RECORDING,
                 StreamStatus.SCHEDULED_OFF, StreamStatus.EVENT_STANDBY, StreamStatus.IDLE}
DOWN_REASONS = {
    StreamStatus.UNKNOWN: "no report from the node",
    StreamStatus.UNASSIGNED: "no media node",
    StreamStatus.ASSIGNED: "starting",
    StreamStatus.CONNECTING: "camera not reachable",
    StreamStatus.DISABLED: "disabled",
}
TOMBSTONE = timedelta(hours=13)  # deleted clients stay on the nodes' revoked list this long (> EXT_VOD_TTL_MAX)
FOREVER = 4102444800  # 2100-01-01: "every token of this client" on the revoked list


class ExtError(HTTPException):
    """{"error": {"code", "message", "details"}} (plan §4.0)."""

    def __init__(self, status: int, code: str, message: str, details: dict | None = None,
                 headers: dict | None = None):
        super().__init__(status, {"code": code, "message": message, "details": details or {}}, headers=headers)


# ---------------------------------------------------------------- authentication + rate limit

_buckets: dict[int, tuple[float, float]] = {}  # client id -> (tokens, last refill)
_usage: dict[int, float] = {}  # client id -> last time usage was written
_pending_counts: dict[int, int] = {}


def _rate_ok(client_id: int) -> bool:
    now = time.monotonic()
    tokens_left, last = _buckets.get(client_id, (float(settings.EXT_RATE_BURST), now))
    tokens_left = min(float(settings.EXT_RATE_BURST), tokens_left + (now - last) * settings.EXT_RATE_PER_SEC)
    if tokens_left < 1:
        _buckets[client_id] = (tokens_left, now)
        return False
    _buckets[client_id] = (tokens_left - 1, now)
    return True


async def _note_use(client: ApiClient, ip: str | None) -> None:
    """Request count + last seen, written at most once a minute per client."""
    _pending_counts[client.id] = _pending_counts.get(client.id, 0) + 1
    now = time.monotonic()
    if now - _usage.get(client.id, 0) < 60:
        return
    _usage[client.id] = now
    count = _pending_counts.pop(client.id, 0)
    client.request_count += count
    client.last_used_at, client.last_ip = utcnow(), (ip or "")[:64] or None
    await ApiClient.filter(id=client.id).update(request_count=client.request_count, last_used_at=client.last_used_at,
                                                last_ip=client.last_ip)


def client_principal(client: ApiClient) -> Principal:
    return Principal(user_id=str(client.id), username=f"api:{client.name}"[:128], source="api", api_client=client)


async def authenticate_api_client(request: Request) -> Principal:
    from app.audit.services import record

    key = request.headers.get("x-api-key", "")
    prefix = keys.prefix_of(key)
    if prefix is None:
        raise ExtError(401, "invalid_key", "Missing or malformed X-API-Key header")
    client = await ApiClient.get_or_none(key_prefix=prefix, deleted_at=None)
    if client is None or not keys.matches(key, client.key_hash):
        raise ExtError(401, "invalid_key", "Unknown API key")
    ip = request.client.host if request.client else None
    principal = client_principal(client)
    reason = None
    if not client.enabled:
        reason = ExtError(401, "client_disabled", "This API client is disabled")
    elif client.expires_at is not None and client.expires_at <= utcnow():
        reason = ExtError(401, "client_disabled", "This API client's key has expired")
    elif not keys.ip_allowed(ip, client.allowed_ips or []):
        reason = ExtError(403, "ip_not_allowed", f"Requests from {ip} are not allowed for this API client")
    if reason is not None:
        await record(principal, "ext.denied", method=request.method, path=request.url.path, status="denied",
                     detail={"code": reason.detail["code"]}, ip=ip)
        raise reason
    if not _rate_ok(client.id):
        raise ExtError(429, "rate_limited", "Too many requests", headers={"Retry-After": "1"})
    await _note_use(client, ip)
    return principal


def require_protocol(client: ApiClient, protocol: str) -> None:
    if protocol not in (client.protocols or []):
        raise ExtError(403, "protocol_not_allowed", f"This API client may not use {protocol}")


# ---------------------------------------------------------------- cameras

def _scoped(qs, visible: Q | None):
    return qs if visible is None else qs.filter(visible)


async def resolve_camera(ref: str) -> Camera:
    """{ref}: digits = camera id; otherwise the camera name, case-insensitive. "id:" / "name:" force one meaning.
    Cameras outside the caller's scope do not exist (404)."""
    ref = (ref or "").strip()
    visible = await access.camera_q()
    by_id: int | None = None
    name: str | None = None
    if ref.lower().startswith("id:"):
        by_id = int(ref[3:]) if ref[3:].strip().isdigit() else -1
    elif ref.lower().startswith("name:"):
        name = ref[5:].strip()
    elif ref.isdigit():
        by_id = int(ref)
    else:
        name = ref
    if by_id is not None:
        camera = await _scoped(Camera.filter(id=by_id), visible).first()
        if camera is None:
            raise ExtError(404, "camera_not_found", f"No camera with id {ref}")
        return camera
    matches = await _scoped(Camera.filter(name__iexact=name), visible).order_by("id").limit(10)
    if not matches:
        raise ExtError(404, "camera_not_found", f"No camera named {name!r}")
    if len(matches) > 1:
        places = await placements_out([c.id for c in matches])
        raise ExtError(409, "ambiguous_name", f"{len(matches)} cameras are named {name!r}; ask by id", {
            "candidates": [{"id": c.id, "name": c.name,
                            "location": places[c.id].path_label if c.id in places else None} for c in matches]})
    return matches[0]


def _status_of(camera: Camera, streams: list[CameraStream]) -> tuple[str, str, datetime | None, bool]:
    """(active | down, reason, since, recording) from the main stream (else the first recorded, else the first)."""
    if not camera.enabled:
        return "down", "disabled", camera.updated_at, False
    if not streams:
        return "down", "no stream configured", None, False
    main = next((s for s in streams if s.profile == "main"), None) or next((s for s in streams if s.record), streams[0])
    recording = any(s.status == StreamStatus.RECORDING for s in streams)
    if main.status in ACTIVE_STATES:
        return "active", "on demand" if main.status == StreamStatus.IDLE else "", main.last_status_at, recording
    reason = main.status_detail or DOWN_REASONS.get(main.status, main.status.value.lower())
    return "down", reason[:200], main.last_status_at, recording


def _epoch(dt: datetime | None) -> float | None:
    return round(dt.timestamp(), 3) if dt else None


async def camera_rows(cameras: list[Camera]) -> list[dict]:
    if not cameras:
        return []
    ids = [c.id for c in cameras]
    streams: dict[int, list[CameraStream]] = {i: [] for i in ids}
    for s in await CameraStream.filter(camera_id__in=ids).order_by("id"):
        streams[s.camera_id].append(s)
    places = await placements_out(ids)
    out = []
    for c in cameras:
        state, reason, since, recording = _status_of(c, streams[c.id])
        p = places.get(c.id)
        out.append({
            "id": c.id, "name": c.name, "enabled": c.enabled, "status": state, "reason": reason, "since": since,
            "recording": recording, "has_ptz": c.has_ptz,
            "profiles": [{"profile": s.profile, "recorded": s.record, "audio": s.audio_state == "available"}
                         for s in streams[c.id]],
            "location": None if p is None else {
                "node_id": p.node_id, "path": p.path_label, "lat": p.effective_lat, "lon": p.effective_lon,
                "heading": p.heading},
        })
    return out


async def fleet_status(names: list[str] | None) -> dict:
    """Preksha-shaped fleet health (plan §4.8): every camera in scope, or the named ones."""
    visible = await access.camera_q()
    qs = _scoped(Camera.all(), visible)
    wanted = None
    if names:
        wanted = {n.strip().lower() for n in names if n.strip()}
        qs = qs.filter(Q(*[Q(name__iexact=n) for n in wanted], join_type="OR")) if len(wanted) <= 50 else qs
    cameras = await qs.order_by("name", "id")
    if wanted is not None:
        cameras = [c for c in cameras if c.name.lower() in wanted]
    streams: dict[int, list[CameraStream]] = {c.id: [] for c in cameras}
    if cameras:
        for s in await CameraStream.filter(camera_id__in=list(streams)).order_by("id"):
            streams[s.camera_id].append(s)
    rows = []
    for c in cameras:
        state, reason, since, recording = _status_of(c, streams[c.id])
        rows.append({"camera": c.name, "id": c.id, "status": state, "reason": reason, "since": _epoch(since),
                     "recording": recording})
    found = {c.name.lower() for c in cameras}
    return {
        "checked_at": round(time.time(), 3), "count": len(rows),
        "active_count": sum(1 for r in rows if r["status"] == "active"), "cameras": rows,
        "unknown_cameras": sorted(n for n in (wanted or ()) if n not in found),
    }


# ---------------------------------------------------------------- times

def parse_time(value: str | None, field: str) -> datetime | None:
    """ISO 8601 (naive = UTC) or epoch seconds."""
    if value is None or str(value).strip() == "":
        return None
    v = str(value).strip()
    try:
        if v.replace(".", "", 1).isdigit():
            return datetime.fromtimestamp(float(v), tz=timezone.utc)
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except (ValueError, OverflowError, OSError) as exc:
        raise ExtError(400, "bad_request", f"{field}: not an ISO 8601 time or epoch seconds") from exc
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def time_window(start: str | None, end: str | None, timestamp: str | None, pre: int | None, post: int | None,
                default_pre: int, default_post: int) -> tuple[datetime, datetime]:
    t = parse_time(timestamp, "timestamp")
    if t is not None:
        return t - timedelta(seconds=default_pre if pre is None else pre), t + timedelta(
            seconds=default_post if post is None else post)
    s, e = parse_time(start, "start"), parse_time(end, "end")
    if s is None or e is None:
        raise ExtError(400, "bad_request", "Give start and end, or timestamp (+ pre_seconds / post_seconds)")
    if e <= s:
        raise ExtError(400, "bad_request", "end must be after start")
    return s, e


# ---------------------------------------------------------------- what the nodes must refuse

async def revoked_subjects() -> dict[str, int]:
    """{"a:<id>": not-before epoch}: tokens of that client issued before it are refused (plan §6.3)."""
    now = utcnow()
    await ApiClient.filter(deleted_at__lt=now - TOMBSTONE).delete()  # their links have all expired by now
    out: dict[str, int] = {}
    for c in await ApiClient.filter(Q(enabled=False) | Q(links_not_before__not_isnull=True) |
                                    Q(expires_at__lte=now) | Q(deleted_at__not_isnull=True)):
        if not c.enabled or c.deleted_at is not None or (c.expires_at is not None and c.expires_at <= now):
            out[c.subject] = FOREVER
        elif c.links_not_before is not None:
            out[c.subject] = int(c.links_not_before.timestamp())
    return out
