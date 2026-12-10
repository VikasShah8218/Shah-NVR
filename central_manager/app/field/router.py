"""Field Streams routes (docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md §9-§10).

/api/v1/field/...        our users (web): FIELD_VIEW reads, FIELD_MANAGE ends / deletes / runs analytics / retries
/api/field/v1/...        native outside clients: X-API-Key of an API client with capability "publish"
/internal/v1/field/...   media nodes: clip upload results
"""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from tortoise.expressions import Q

from app.auth.principal import current
from app.extapi.models import ApiClient
from app.extvideo import services as extvideo
from app.extvideo.models import ExtVideoItem, ItemStatus
from app.field import hooks, live, services, uploads
from app.field.models import (
    OPEN_STATES, BroadcastState, FieldBroadcast, FieldHookJob, FieldReport, FieldSession, FieldUpload, HookStatus,
    UploadState,
)
from app.field.schemas import (
    FieldAnalyticsIn, FieldBroadcastDetail, FieldBroadcastPage, FieldBroadcastRow, FieldClipOut, FieldJobOut,
    FieldOperatorAnalyticsIn, FieldReportIn, FieldSessionIn, FieldSessionOut, FieldSessionRow, FieldStatusOut,
    FieldUploadIn, FieldUploadOut,
)
from app.nodes.models import MediaNode
from app.runtime import service as rt
from settings.settings import settings
from utilities.common import utcnow

router = APIRouter(prefix="/api/v1/field", tags=["Field Streams"])
client_router = APIRouter(prefix="/api/field/v1", tags=["Field Streams: client API"])
internal_router = APIRouter(prefix="/internal/v1/field", tags=["Internal: Field Streams"])


# ---------------------------------------------------------------- views

async def _rows(broadcasts: list[FieldBroadcast]) -> list[dict]:
    if not broadcasts:
        return []
    ids = [b.id for b in broadcasts]
    clients = {c.id: c for c in await ApiClient.filter(id__in={b.client_id for b in broadcasts if b.client_id})}
    nodes = dict(await MediaNode.filter(id__in={b.node_id for b in broadcasts if b.node_id}).values_list("id", "name"))
    reports = set(await FieldReport.filter(broadcast_id__in=ids).values_list("broadcast_id", flat=True))
    clips: dict[int, str] = {}
    coll = {b.collection_id: b.id for b in broadcasts if b.collection_id}
    for cid, status in await ExtVideoItem.filter(collection_id__in=list(coll)).exclude(
            status=ItemStatus.DELETED).values_list("collection_id", "status"):
        prev = clips.get(coll[cid])
        clips[coll[cid]] = status if prev is None or status == ItemStatus.COMPLETED else prev
    jobs: dict[tuple[int, str], str] = {}
    for bid, kind, status in await FieldHookJob.filter(broadcast_id__in=ids).order_by("created_at").values_list(
            "broadcast_id", "kind", "status"):
        jobs[(bid, kind)] = status
    return [{
        "id": b.public_id, "client_id": b.client_id, "source": services.label_of(clients.get(b.client_id)),
        "label": b.label, "device_id": b.device_id, "device_name": b.device_name, "state": b.state.value,
        "camera_id": b.camera_id, "node_id": b.node_id, "node_name": nodes.get(b.node_id),
        "camera_name": b.camera_name, "username": b.username, "user_ref": b.user_ref, "was_online": b.was_online,
        "drops": b.drops, "live_seconds": round(b.live_seconds, 1), "started_at": b.started_at,
        "first_live_at": b.first_live_at, "ended_at": b.ended_at, "closed_at": b.closed_at,
        "end_reason": (b.metadata or {}).get("end_reason"),
        "has_report": b.id in reports, "clip_status": str(clips[b.id]) if b.id in clips else None,
        "gis_status": jobs.get((b.id, "gis")), "va_status": jobs.get((b.id, "va")), "collection_id": b.collection_id,
    } for b in broadcasts]


def _clip(i: ExtVideoItem) -> FieldClipOut:
    return FieldClipOut(id=i.id, filename=i.original_filename, status=i.status.value, size_bytes=i.size_bytes,
                        size_expected=i.size_expected, received_bytes=i.received_bytes,
                        duration_seconds=i.duration_seconds, last_error=i.last_error, created_at=i.created_at,
                        completed_at=i.completed_at, expires_at=i.expires_at)


async def _broadcast(public_id: str) -> FieldBroadcast:
    b = await FieldBroadcast.get_or_none(public_id=public_id)
    if b is None:
        raise HTTPException(404, "Broadcast not found")
    return b


async def _detail(b: FieldBroadcast) -> FieldBroadcastDetail:
    row = (await _rows([b]))[0]
    report = await FieldReport.get_or_none(broadcast_id=b.id)
    sessions = await FieldSession.filter(broadcast_id=b.id).order_by("created_at")
    jobs = await FieldHookJob.filter(Q(broadcast_id=b.id) | Q(item__collection_id=b.collection_id or -1)).order_by(
        "created_at")
    return FieldBroadcastDetail(
        **row, report=services.public_report(report) if report else None,
        sessions=[FieldSessionRow(id=s.id, created_at=s.created_at, last_heartbeat_at=s.last_heartbeat_at,
                                  released_at=s.released_at, release_reason=s.release_reason) for s in sessions],
        clips=[_clip(i) for i in await services.clip_items(b)],
        jobs=[FieldJobOut(**hooks.job_view(j)) for j in {j.id: j for j in jobs}.values()])


# ---------------------------------------------------------------- our users

@router.get("/status", response_model=FieldStatusOut, summary="Switches, live counts, hook health")
async def status():
    today = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    satark = await ApiClient.filter(name__iexact=settings.SATARK_CLIENT_NAME, deleted_at=None).first()
    publishers = sum("publish" in (c or []) for c in await ApiClient.filter(deleted_at=None).values_list(
        "capabilities", flat=True))
    return FieldStatusOut(
        enabled=rt.on("FIELD_ENABLED"),
        live=await FieldBroadcast.filter(state=BroadcastState.LIVE).count(),
        reconnecting=await FieldBroadcast.filter(state=BroadcastState.RECONNECTING).count(),
        today=await FieldBroadcast.filter(started_at__gte=today).count(),
        uploads_active=await FieldUpload.filter(state__in=(UploadState.OPEN, UploadState.PROCESSING)).count(),
        analytics_running=await FieldHookJob.filter(kind="va", status__in=(HookStatus.PENDING, HookStatus.SENDING,
                                                                           HookStatus.RUNNING)).count(),
        hook_failures=await FieldHookJob.filter(status=HookStatus.FAILED, updated_at__gte=today - timedelta(days=7))
        .count(),
        gis_enabled=rt.on("GIS_ENABLED") and bool(rt.value("GIS_BASE_URL")),
        va_enabled=rt.on("VA_ENABLED") and bool(rt.value("VA_BASE_URL")),
        va_login=bool(rt.value("VA_AUTH_URL") and settings.VA_USERNAME),
        satark_enabled=rt.on("SATARK_COMPAT_ENABLED"), satark_auth_mode=settings.SATARK_AUTH_MODE,
        satark_client=satark.name if satark else None, publish_clients=publishers)


@router.get("/broadcasts", response_model=FieldBroadcastPage, summary="Broadcasts, newest first")
async def list_broadcasts(state: str | None = Query(None, description="waiting|live|reconnecting|ended|closed|open"),
                          client_id: int | None = None, q: str | None = Query(None, max_length=128),
                          limit: int = Query(25, ge=1, le=200), offset: int = Query(0, ge=0)):
    qs = FieldBroadcast.all()
    if state == "open":
        qs = qs.filter(state__in=OPEN_STATES)
    elif state:
        try:
            qs = qs.filter(state=BroadcastState(state))
        except ValueError:
            raise HTTPException(422, "Unknown state") from None
    if client_id:
        qs = qs.filter(client_id=client_id)
    if q:
        text = q.strip()
        qs = qs.filter(Q(label__icontains=text) | Q(username__icontains=text) | Q(camera_name__icontains=text)
                       | Q(device_name__icontains=text) | Q(device_id__icontains=text) | Q(public_id=text))
    total = await qs.count()
    items = await qs.order_by("-started_at", "-id").offset(offset).limit(limit)
    return FieldBroadcastPage(items=[FieldBroadcastRow(**r) for r in await _rows(items)], total=total, limit=limit,
                              offset=offset)


@router.get("/broadcasts/{broadcast_id}", response_model=FieldBroadcastDetail)
async def get_broadcast(broadcast_id: str):
    return await _detail(await _broadcast(broadcast_id))


@router.post("/broadcasts/{broadcast_id}/end", response_model=FieldBroadcastDetail,
             summary="Stop treating it as live (the phone's report / upload are still accepted)")
async def end_broadcast(broadcast_id: str):
    b = await _broadcast(broadcast_id)
    await services.end_broadcast(b)
    return await _detail(await _broadcast(broadcast_id))


@router.delete("/broadcasts/{broadcast_id}", status_code=204,
               summary="End it, delete its clips and its mobile camera (with its recordings)")
async def delete_broadcast(broadcast_id: str):
    from app.cameras.models import Camera

    b = await _broadcast(broadcast_id)
    await services.end_broadcast(b)
    for item in await services.clip_items(b):
        await extvideo.delete_item(item)
    await FieldHookJob.filter(broadcast_id=b.id, status__in=(HookStatus.PENDING, HookStatus.RUNNING)).update(
        status=HookStatus.CANCELLED)
    if b.camera_id:
        camera_id = b.camera_id
        await FieldBroadcast.filter(id=b.id).update(camera_id=None)
        await Camera.filter(id=camera_id, kind="mobile").delete()
    await FieldBroadcast.filter(id=b.id).delete()


@router.post("/clips/{item_id}/analytics", response_model=FieldJobOut, summary="Run Video Analytics on a clip")
async def operator_analytics(item_id: str, body: FieldOperatorAnalyticsIn):
    item = await ExtVideoItem.get_or_none(id=item_id)
    if item is None or item.status == ItemStatus.DELETED:
        raise HTTPException(404, "Clip not found")
    job = await hooks.request_analysis(item, "operator", modes=body.modes, rerun=body.rerun,
                                       created_by=current().username[:128])
    return FieldJobOut(**hooks.job_view(job))


async def _job(job_id: int) -> FieldHookJob:
    job = await FieldHookJob.get_or_none(id=job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    return job


@router.post("/jobs/{job_id}/retry", response_model=FieldJobOut)
async def retry_job(job_id: int):
    return FieldJobOut(**hooks.job_view(await hooks.retry_job(await _job(job_id))))


@router.post("/jobs/{job_id}/stop", response_model=FieldJobOut)
async def stop_job(job_id: int):
    return FieldJobOut(**hooks.job_view(await hooks.stop_va(await _job(job_id))))


# ---------------------------------------------------------------- native clients (X-API-Key)

def _client(request: Request) -> ApiClient:
    principal = getattr(request.state, "principal", None)
    return services.require_publisher(getattr(principal, "api_client", None))


async def _own_session(request: Request, session_id: str) -> FieldSession:
    return await services.get_session(session_id, _client(request))


@client_router.post("/sessions", response_model=FieldSessionOut, status_code=201,
                    summary="Start (or, after a drop, continue) a broadcast; publish to one of publish_urls")
async def client_create_session(request: Request, body: FieldSessionIn):
    client = _client(request)
    session = await services.create_session(client, body.label, body.device_id, body.device_name)
    b = await FieldBroadcast.get(id=session.broadcast_id)
    joined = await FieldSession.filter(broadcast_id=b.id).count() > 1
    urls = await services.publish_urls(b, session, body.access)
    return FieldSessionOut(session_id=session.id, broadcast_id=b.public_id, stream_name=session.id,
                           state=b.state.value, camera_id=b.camera_id, joined=joined, publish_urls=urls,
                           publish_token=services.publish_token(b, session),
                           publish_token_expires_in=settings.FIELD_PUBLISH_TOKEN_TTL)


@client_router.post("/sessions/{session_id}/heartbeat", status_code=204)
async def client_heartbeat(request: Request, session_id: str):
    await services.heartbeat(await _own_session(request, session_id))


@client_router.delete("/sessions/{session_id}", status_code=204,
                      summary="Before a report: a reconnect (the broadcast stays open). After: the broadcast ends")
async def client_release(request: Request, session_id: str):
    await services.release_session(await _own_session(request, session_id))


@client_router.post("/sessions/{session_id}/whip", summary="WHIP offer relayed to the node (application/sdp)")
async def client_whip(request: Request, session_id: str):
    session = await _own_session(request, session_id)
    return await live.forward_offer(session.broadcast, session, await request.body())


@client_router.patch("/sessions/{session_id}/whip", summary="Trickle ICE for the relayed WHIP session")
async def client_whip_patch(request: Request, session_id: str):
    session = await _own_session(request, session_id)
    return await live.forward_resource(session.broadcast, session, "PATCH", await request.body(),
                                       request.headers.get("content-type"))


@client_router.delete("/sessions/{session_id}/whip", summary="Hang up the relayed WHIP session")
async def client_whip_delete(request: Request, session_id: str):
    session = await _own_session(request, session_id)
    return await live.forward_resource(session.broadcast, session, "DELETE", b"", None)


@client_router.post("/sessions/{session_id}/report", summary="The report after the broadcast (GPS, purpose, ...)")
async def client_report(request: Request, session_id: str, body: FieldReportIn):
    session = await _own_session(request, session_id)
    report = await services.save_report(session.broadcast, body.model_dump(exclude_none=True))
    b = await FieldBroadcast.get(id=session.broadcast_id)
    return {"success": True, "camera_name": b.camera_name, "report": services.public_report(report)}


@client_router.get("/sessions/{session_id}/report")
async def client_get_report(request: Request, session_id: str):
    session = await _own_session(request, session_id)
    report = await FieldReport.get_or_none(broadcast_id=session.broadcast_id)
    if report is None:
        raise HTTPException(404, "No report yet")
    return {"success": True, "camera_name": session.broadcast.camera_name, "report": services.public_report(report)}


@client_router.post("/sessions/{session_id}/uploads", response_model=FieldUploadOut, status_code=201,
                    summary="Start a clip upload: PUT the bytes to upload_url (straight to the storing node)")
async def client_upload(request: Request, session_id: str, body: FieldUploadIn):
    session = await _own_session(request, session_id)
    upload = await uploads.init_upload(session.broadcast, _client(request), body.filename, body.total_bytes, "node")
    return FieldUploadOut(upload_id=upload.id, video_id=upload.item_id, status=upload.state.value,
                          upload_url=await uploads.node_upload_url(upload, body.access),
                          total_bytes=upload.total_bytes)


@client_router.get("/uploads/{upload_id}", response_model=FieldUploadOut)
async def client_upload_status(request: Request, upload_id: str):
    upload = await uploads.get_upload(upload_id, _client(request))
    return FieldUploadOut(upload_id=upload.id, video_id=upload.item_id, status=upload.state.value,
                          received_bytes=upload.received_bytes, total_bytes=upload.total_bytes)


@client_router.post("/clips/{video_id}/analytics", summary="Ask for Video Analytics on an uploaded clip")
async def client_analytics(request: Request, video_id: str, body: FieldAnalyticsIn):
    client = _client(request)
    item = await ExtVideoItem.get_or_none(id=video_id)
    b = await FieldBroadcast.filter(collection_id=item.collection_id).first() if item else None
    if item is None or b is None or b.client_id != client.id:
        raise HTTPException(404, "Clip not found")
    data = body.model_dump(exclude_none=True)
    job = await hooks.request_analysis(item, "api", modes=data.pop("modes", None), rerun=data.pop("rerun", False),
                                       overrides=data, created_by=f"api:{client.name}")
    return await hooks.frigate_job(job)


@client_router.get("/analytics/{process_id}", summary="State of an analytics job")
async def client_analytics_status(request: Request, process_id: str):
    client = _client(request)
    job = await FieldHookJob.filter(kind="va", process_id=process_id).order_by("-created_at").first()
    b = await FieldBroadcast.get_or_none(id=job.broadcast_id) if job and job.broadcast_id else None
    if job is None or b is None or b.client_id != client.id:
        raise HTTPException(404, "Job not found")
    return await hooks.frigate_job(job)


# ---------------------------------------------------------------- media nodes

@internal_router.post("/uploads/{upload_id}/received", status_code=204)
async def node_received(upload_id: str, body: dict):
    await uploads.node_received(upload_id, int(body.get("node_id") or 0), int(body.get("received_bytes") or 0))


@internal_router.post("/uploads/{upload_id}/complete", status_code=204)
async def node_complete(upload_id: str, body: dict):
    await uploads.node_complete(upload_id, int(body.get("node_id") or 0), str(body.get("relpath") or ""),
                                int(body.get("size_bytes") or 0), body.get("sha256"), body.get("duration_seconds"),
                                body.get("content_type"))


@internal_router.post("/uploads/{upload_id}/fail", status_code=204)
async def node_failed(upload_id: str, body: dict):
    await uploads.node_failed(upload_id, int(body.get("node_id") or 0), str(body.get("message") or ""))

