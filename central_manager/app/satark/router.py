"""Satark adapter: the reference VMS's (ESSI NVR, a Frigate fork) Satark-facing API on top of Field Streams, so the
Satark app and its backend relay change nothing (docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md §8,
docs/essi-service-integration/VMS_INTEGRATION.md). Translation only: every action is app/field.

Contract points that matter (50_SATARK_STUDY.md §4):
* create answers whip_url / whep_url = null: the relay has no route for a session WHIP path and a failing whip_url
  sends the app OFFLINE without trying the fallback, so the app always uses POST /api/go2rtc/webrtc?dst=<stream_name>;
* stream_name = the session id (flat; the relay ID pattern is [A-Za-z0-9._:-]{1,160});
* the relay strips Content-Range (chunks appended in order) and Authorization / Cookie (it signs in itself);
* the app's upload recovery check reads external_video_analytics/{camera_name}?refresh=false and external_videos/{id}.
"""

from __future__ import annotations

import logging
import time

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, PlainTextResponse, Response

from app.extapi.models import ApiClient
from app.extvideo.models import ExtVideoItem, ItemStatus
from app.field import hooks, live, services, uploads
from app.field.models import BroadcastState, FieldBroadcast, FieldHookJob, FieldReport, FieldSession, FieldUpload, UploadState
from app.satark import auth
from app.runtime import service as rt
from settings.settings import settings
from utilities.common import utcnow

logger = logging.getLogger("central.satark")

router = APIRouter(prefix="/api", tags=["Satark adapter (reference VMS contract)"], include_in_schema=True)
VERSION = "0.16.0-shah-nvr"
ANALYTICS_WAIT_SECONDS = 20.0  # complete waits this long for the node to finish the file (the app gives it 30 s)


def _on() -> None:
    if not rt.on("SATARK_COMPAT_ENABLED"):
        raise HTTPException(404, "Not Found")


# ---------------------------------------------------------------- login (Frigate contract)

@router.get("/version", response_class=PlainTextResponse, summary="Relay health probe")
async def version():
    _on()
    return VERSION


@router.get("/login/key", summary="RSA key + one-time nonce for the sealed login")
async def login_key():
    _on()
    return JSONResponse({"key": auth.public_key(), "nonce": auth.issue_nonce()}, headers={"Cache-Control": "no-store"})


@router.post("/login", summary="Sign in the Satark relay's account; sets the frigate_token cookie")
async def login(request: Request):
    _on()
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"message": "Login failed"}, status_code=401)
    user = str((body or {}).get("user") or "")
    sealed = (body or {}).get("sealed")
    try:
        if isinstance(sealed, dict):
            password = auth.unseal(str(sealed.get("key", "")), str(sealed.get("iv", "")),
                                   str(sealed.get("data", ""))).get("password", "")
        else:
            password = str((body or {}).get("password") or "")
    except ValueError:
        return JSONResponse({"message": "Login failed"}, status_code=401)
    if settings.SATARK_AUTH_MODE != "login" or not auth.check_login(user, password):
        logger.warning("Satark login refused for %r from %s", user[:64], request.client.host if request.client else "?")
        return JSONResponse({"message": "Login failed"}, status_code=401)
    client = await auth.satark_client()
    token, exp = auth.session_token(client)
    response = Response("", status_code=200)
    response.set_cookie(auth.COOKIE, token, max_age=max(exp - int(time.time()), 60), httponly=True,
                        samesite="lax", secure=request.url.scheme == "https", path="/")
    logger.info("Satark relay signed in as %s", user[:64])
    return response


# ---------------------------------------------------------------- sessions (Go Live)

def _ms(dt) -> float | None:
    return dt.timestamp() if dt else None


def _status(b: FieldBroadcast) -> str:
    return {"live": "active", "waiting": "connecting", "reconnecting": "idle"}.get(b.state.value, "idle")


async def _session_payload(session: FieldSession, b: FieldBroadcast) -> dict:
    return {"session_id": session.id, "stream_name": session.id, "display_name": b.label or session.id,
            "label": b.label, "device_id": b.device_id, "deviceId": b.device_id, "device_name": b.device_name,
            "deviceName": b.device_name, "created_at": _ms(session.created_at),
            "last_seen": _ms(session.last_heartbeat_at or session.created_at), "status": _status(b),
            "whip_url": None, "whep_url": None}


async def _session(session_id: str, client: ApiClient) -> FieldSession:
    return await services.get_session(session_id, client)


@router.get("/mobile_streams/sessions", summary="Open sessions of the Satark client (also the 'VMS up' probe)")
async def list_sessions(client: ApiClient = Depends(auth.require)):
    sessions = await FieldSession.filter(released_at=None, broadcast__client_id=client.id).prefetch_related(
        "broadcast").order_by("-created_at").limit(200)
    return {"success": True, "sessions": [await _session_payload(s, s.broadcast) for s in sessions]}


@router.post("/mobile_streams/sessions", status_code=201)
async def create_session(request: Request, client: ApiClient = Depends(auth.require)):
    try:
        body = await request.json()
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    session = await services.create_session(client, body.get("label"), body.get("deviceId", body.get("device_id")),
                                            body.get("deviceName", body.get("device_name")))
    b = await FieldBroadcast.get(id=session.broadcast_id)
    payload = await _session_payload(session, b)
    # the app refuses a session whose echo differs from what it sent: give back exactly its values
    for key in ("label", "deviceId", "deviceName", "device_id"):
        if key in body:
            payload[key] = body[key]
    return JSONResponse(payload, status_code=201)


@router.get("/mobile_streams/sessions/{session_id}")
async def get_session(session_id: str, client: ApiClient = Depends(auth.require)):
    session = await _session(session_id, client)
    return {"success": True, "session": await _session_payload(session, session.broadcast)}


@router.post("/mobile_streams/sessions/{session_id}/heartbeat")
async def heartbeat(session_id: str, client: ApiClient = Depends(auth.require)):
    session = await _session(session_id, client)
    await services.heartbeat(session)
    return {"success": True, "session_id": session.id, "last_seen": time.time()}


@router.delete("/mobile_streams/sessions/{session_id}")
async def delete_session(session_id: str, client: ApiClient = Depends(auth.require)):
    session = await _session(session_id, client)
    await services.release_session(session)
    return {"success": True, "message": f"Session {session_id} deleted"}


@router.post("/go2rtc/webrtc", summary="WHIP offer (application/sdp) for ?dst=<stream_name>")
async def whip(request: Request, dst: str = Query(..., max_length=160), client: ApiClient = Depends(auth.require)):
    session = await _session(dst, client)
    return await live.forward_offer(session.broadcast, session, await request.body())


@router.post("/mobile_streams/sessions/{session_id}/webrtc/whip", summary="Session WHIP path (not relayed)")
async def session_whip(request: Request, session_id: str, client: ApiClient = Depends(auth.require)):
    session = await _session(session_id, client)
    return await live.forward_offer(session.broadcast, session, await request.body())


# ---------------------------------------------------------------- report

@router.post("/mobile_streams/sessions/{session_id}/report")
async def create_report(request: Request, session_id: str, client: ApiClient = Depends(auth.require)):
    session = await _session(session_id, client)
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(422, "A JSON report is required") from None
    if not isinstance(body, dict):
        raise HTTPException(422, "A JSON report is required")
    await services.save_report(session.broadcast, body)
    return {"success": True, "message": "Report saved"}


@router.get("/mobile_streams/sessions/{session_id}/report")
async def get_report(session_id: str, client: ApiClient = Depends(auth.require)):
    session = await _session(session_id, client)
    report = await FieldReport.get_or_none(broadcast_id=session.broadcast_id)
    if report is None:
        raise HTTPException(404, "Report not found")
    data = dict(report.body or {})
    data["camera_name"] = session.broadcast.camera_name
    return {"success": True, "session_id": session.id, "report": data, "created_at": _ms(report.created_at),
            "updated_at": _ms(report.updated_at)}


# ---------------------------------------------------------------- upload

@router.post("/mobile_streams/sessions/{session_id}/upload/init")
async def init_upload(request: Request, session_id: str, client: ApiClient = Depends(auth.require)):
    session = await _session(session_id, client)
    try:
        body = await request.json()
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    if not body.get("total_bytes"):
        raise HTTPException(400, "total_bytes is required")
    upload = await uploads.init_upload(session.broadcast, client, body.get("filename"), body.get("total_bytes"),
                                       "relay")
    return {"success": True, "upload_id": upload.id, "offset": 0}


async def _upload(upload_id: str, client: ApiClient) -> FieldUpload:
    return await uploads.get_upload(upload_id, client)


@router.get("/mobile_streams/uploads/{upload_id}")
async def upload_status(upload_id: str, client: ApiClient = Depends(auth.require)):
    upload = await _upload(upload_id, client)
    status = {"open": "uploading", "processing": "uploading", "complete": "completed"}.get(upload.state.value,
                                                                                           upload.state.value)
    return {"success": True, "upload_id": upload.id, "status": status, "received_bytes": upload.received_bytes,
            "total_bytes": upload.total_bytes}


@router.put("/mobile_streams/uploads/{upload_id}/chunk")
@router.post("/mobile_streams/uploads/{upload_id}/chunk", include_in_schema=False)
async def upload_chunk(request: Request, upload_id: str, client: ApiClient = Depends(auth.require)):
    out = await uploads.relay_chunk(await _upload(upload_id, client), request)
    return {"success": True, "received_bytes": out["received_bytes"]}


async def _wait_stored(upload: FieldUpload, seconds: float) -> FieldUpload:
    import asyncio

    deadline = time.monotonic() + seconds
    while upload.state == UploadState.PROCESSING and time.monotonic() < deadline:
        await asyncio.sleep(0.5)
        upload = await FieldUpload.get(id=upload.id)
    return upload


@router.post("/mobile_streams/uploads/{upload_id}/complete")
async def complete_upload(upload_id: str, client: ApiClient = Depends(auth.require)):
    upload = await _upload(upload_id, client)
    await uploads.relay_complete(upload)
    upload = await _wait_stored(await FieldUpload.get(id=upload.id), ANALYTICS_WAIT_SECONDS)
    if upload.state == UploadState.FAILED:
        raise HTTPException(400, upload.error or "The clip could not be stored")
    return {"success": True, "download_url": f"/api/external_videos/{upload.item_id}/download"}


@router.post("/mobile_streams/sessions/{session_id}/finalize_submission")
async def finalize(session_id: str, client: ApiClient = Depends(auth.require)):
    session = await _session(session_id, client)
    b = session.broadcast
    if not await FieldReport.exists(broadcast_id=b.id):
        raise HTTPException(400, "Report missing")
    item = await ExtVideoItem.filter(collection_id=b.collection_id or -1, status=ItemStatus.COMPLETED).order_by(
        "-completed_at").first()
    if item is None:
        busy = await FieldUpload.filter(broadcast_id=b.id, state=UploadState.PROCESSING).first()
        if busy is None:
            raise HTTPException(400, "Upload incomplete or missing")
        busy = await _wait_stored(busy, ANALYTICS_WAIT_SECONDS)
        item = await ExtVideoItem.get_or_none(id=busy.item_id, status=ItemStatus.COMPLETED)
        if item is None:
            raise HTTPException(400, "Upload incomplete or missing")
    job = await hooks.request_analysis(item, "finalize")
    if job.status.value == "failed" and job.last_error:
        raise HTTPException(502, job.last_error)
    return {"success": True, "message": "Sent to video analytics", "process_id": job.process_id,
            "status": hooks.frigate_status(job)}


@router.post("/mobile_streams/upload", summary="Legacy one-shot upload of an offline-only recording (multipart)")
async def legacy_upload(video: UploadFile = File(...), reason: str | None = Form(None),
                        landmark: str | None = Form(None), district: str | None = Form(None),
                        start_timestamp: float | None = Form(None), end_timestamp: float | None = Form(None),
                        latitude: float | None = Form(None), longitude: float | None = Form(None),
                        was_online: bool | None = Form(None), stream_label: str | None = Form(None),
                        client: ApiClient = Depends(auth.require)):
    size = video.size or 0
    if size <= 0:
        raise HTTPException(400, "Empty file")
    b = await FieldBroadcast.create(public_id=services.new_id("fb"), client=client, label=stream_label,
                                    state=BroadcastState.CLOSED, was_online=bool(was_online), released=True,
                                    state_changed_at=utcnow(), closed_at=utcnow(), ended_at=utcnow())
    await services.save_report(b, {"purpose": reason, "landmark": landmark, "district": district,
                                   "location_lat": latitude, "location_lon": longitude, "start_time": start_timestamp,
                                   "end_time": end_timestamp, "was_online": was_online})
    upload = await uploads.init_upload(b, client, video.filename, size, "relay")
    stored = await _push_file(upload, video)
    return {"success": True, "id": upload.item_id, "status": stored.state.value,
            "download_url": f"/api/external_videos/{upload.item_id}/download"}


async def _push_file(upload: FieldUpload, video: UploadFile) -> FieldUpload:
    """One-shot: stream the (spooled) form file to the node in chunks, then complete."""
    import httpx

    from app.extapi import media

    offset = 0
    base = await uploads.node_upload_url(upload, "internal")
    async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=10)) as http:
        while True:
            block = await video.read(settings.FIELD_MAX_CHUNK_BYTES)
            if not block:
                break
            r = await http.put(media.with_token(base, str(offset), name="offset"), content=block,
                               headers={"content-type": "application/octet-stream"})
            if r.status_code >= 400:
                raise HTTPException(502, "The storing node refused the file")
            offset += len(block)
    upload.received_bytes = offset
    await upload.save(update_fields=["received_bytes", "updated_at"])
    await uploads.relay_complete(upload)
    return await _wait_stored(await FieldUpload.get(id=upload.id), ANALYTICS_WAIT_SECONDS)


# ---------------------------------------------------------------- recovery checks + analytics status

@router.get("/external_videos/{video_id}")
async def external_video(video_id: str, client: ApiClient = Depends(auth.require)):
    item = await ExtVideoItem.get_or_none(id=video_id)
    if item is None or item.status == ItemStatus.DELETED:
        raise HTTPException(404, "Video not found")
    b = await FieldBroadcast.filter(collection_id=item.collection_id).first()
    status = {"receiving": "uploading", "completed": "completed", "error": "failed"}.get(item.status.value,
                                                                                         item.status.value)
    return {"success": True, "id": item.id, "meet_id": b.public_id if b else None,
            "title": b.camera_name if b else item.original_filename, "status": status,
            "received_bytes": item.received_bytes or item.size_bytes,
            "total_bytes": item.size_expected or item.size_bytes, "duration_seconds": item.duration_seconds}


@router.post("/external_videos/{video_id}/analytics")
async def external_video_analytics(request: Request, video_id: str, client: ApiClient = Depends(auth.require)):
    item = await ExtVideoItem.get_or_none(id=video_id)
    if item is None or item.status == ItemStatus.DELETED:
        raise HTTPException(404, "Video not found")
    try:
        body = await request.json()
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    job = await hooks.request_analysis(item, "api", modes=body.pop("modes", None), rerun=bool(body.pop("rerun", False)),
                                       overrides=body, created_by=f"api:{client.name}")
    return await hooks.frigate_job(job)


@router.get("/external_video_analytics/{process_id}")
async def analytics_status(process_id: str, refresh: bool = True, client: ApiClient = Depends(auth.require)):
    job = await FieldHookJob.filter(kind="va", process_id=process_id).order_by("-created_at").first()
    if job is None:
        raise HTTPException(404, "Analytics job not found")
    return await hooks.frigate_job(job)


@router.post("/external_video_analytics/{process_id}/stop")
async def analytics_stop(process_id: str, client: ApiClient = Depends(auth.require)):
    job = await FieldHookJob.filter(kind="va", process_id=process_id).order_by("-created_at").first()
    if job is None:
        raise HTTPException(404, "Analytics job not found")
    return await hooks.frigate_job(await hooks.stop_va(job))
