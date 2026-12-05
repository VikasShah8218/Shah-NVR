"""The ENS recording handoff (docs/essi-service-integration/ENS_VMS_INTEGRATION.md §5), the VMS end.

POST  /api/v1/integrations/ens/satark-alert-meetings/{room_name}/recordings   HMAC only, no user token
GET   /api/v1/integrations/ens/satark-alert-meetings                          signed-in user (EXTVIDEO_VIEW)
GET   /api/v1/integrations/ens/satark-alert-meetings/{room_name}              signed-in user (EXTVIDEO_VIEW)

Same answers and error texts as the reference VMS, so ENS needs no change (30_EXTERNAL_VIDEO_STORE_PLAN.md §5.1).
"""

from __future__ import annotations

import json
import logging
import time

from fastapi import APIRouter, HTTPException, Query, Request

from app.audit.services import record
from app.auth.principal import Principal
from app.extvideo import ens_auth
from app.extvideo.models import ExtVideoCollection, ExtVideoItem
from app.extvideo.policy import PolicyError, check_download_url
from app.extvideo.services import ENS, ens_meeting_view, ens_recording_view, save_handoff
from settings.settings import settings

logger = logging.getLogger("central.extvideo.ens")

BASE = "/api/v1/integrations/ens/satark-alert-meetings"
router = APIRouter(prefix=BASE, tags=["ENS integration"])

ENS_PRINCIPAL = Principal(user_id="", username="ENS")
_RATE, _BURST = 10.0, 30
_buckets: dict[str, tuple[float, float]] = {}


def _rate_ok(ip: str) -> bool:
    now = time.monotonic()
    tokens, at = _buckets.get(ip, (float(_BURST), now))
    tokens = min(_BURST, tokens + (now - at) * _RATE)
    if tokens < 1:
        _buckets[ip] = (tokens, now)
        return False
    _buckets[ip] = (tokens - 1, now)
    if len(_buckets) > 10000:
        _buckets.clear()
    return True


def _enabled() -> None:
    if not settings.EXTVIDEO_ENABLED:
        raise HTTPException(404, "Not Found")


@router.post("/{room_name}/recordings", summary="ENS hands off a finished meeting's recordings (HMAC)")
async def ingest_meeting_recordings(room_name: str, request: Request):
    _enabled()
    ip = request.client.host if request.client else ""
    if not _rate_ok(ip):
        raise HTTPException(429, "Too many requests")
    raw = await request.body()
    try:
        request_id, expires_at = ens_auth.verify_handoff(
            room_name, request.headers.get("x-ens-timestamp"), request.headers.get("x-ens-signature"), raw)
    except ens_auth.ENSAuthError as exc:
        logger.warning("ENS handoff auth failed for %s from %s: %s", room_name, ip, exc)
        await record(ENS_PRINCIPAL, "extvideo.ens_handoff", method="POST", path=request.url.path, status="denied",
                     detail={"room": room_name, "reason": str(exc)}, ip=ip)
        detail = "Authentication failed" if isinstance(exc, ens_auth.ENSSecretMissing) else str(exc)
        raise HTTPException(401, detail) from None

    try:
        payload = json.loads(raw)
    except (ValueError, TypeError, UnicodeDecodeError):
        raise HTTPException(400, "invalid JSON body") from None
    if not isinstance(payload, dict):
        raise HTTPException(400, "invalid JSON body")
    recordings = payload.get("recordings") or []
    if not isinstance(recordings, list):
        raise HTTPException(400, "recordings must be a list")
    # every fetchable link is checked before anything is written (a mixed payload never half-commits)
    for index, rec in enumerate(recordings):
        if not isinstance(rec, dict) or not rec.get("filename") or not rec.get("url"):
            continue
        try:
            check_download_url(rec["url"])
        except PolicyError as exc:
            logger.warning("ENS handoff room=%s recording %d refused by the download policy: %s", room_name, index, exc)
            raise HTTPException(400, "recording URL is not permitted") from None

    result = await save_handoff(room_name, payload, recordings, request_id, expires_at)
    await record(ENS_PRINCIPAL, "extvideo.ens_handoff", method="POST", path=request.url.path,
                 detail={"room": room_name, "reason": payload.get("reason"),
                         **{k: result[k] for k in ("accepted", "updated", "skipped")}}, ip=ip)
    return result


@router.get("", summary="ENS meetings with their recordings, newest first")
async def list_meetings(limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0)):
    query = ExtVideoCollection.filter(source=ENS)
    total = await query.count()
    meetings = []
    for c in await query.order_by("-created_at").offset(offset).limit(limit):
        items = await ExtVideoItem.filter(collection_id=c.id).order_by("-created_at")
        meetings.append({**ens_meeting_view(c), "recordings": [ens_recording_view(v) for v in items]})
    return {"success": True, "total": total, "meetings": meetings}


@router.get("/{room_name}", summary="One ENS meeting")
async def get_meeting(room_name: str):
    c = await ExtVideoCollection.get_or_none(source=ENS, external_ref=room_name)
    if c is None:
        raise HTTPException(404, "meeting not found")
    items = await ExtVideoItem.filter(collection_id=c.id).order_by("-created_at")
    return {"success": True, **ens_meeting_view(c), "recordings": [ens_recording_view(v) for v in items]}
