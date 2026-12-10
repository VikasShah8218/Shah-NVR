"""External on-demand stream API for outside applications (Preksha, Video Analytics, ...).

docs/ESSI-Service-doc/40_EXTERNAL_STREAM_API_PLAN.md §4. Every route needs `X-API-Key` (guard rule `external`),
except /vod/*.m3u8, where the signed token in the URL is the authority (players cannot send headers).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import PlainTextResponse
from tortoise.exceptions import IntegrityError

from app.assignments.models import CameraAssignment
from app.audit.services import record
from app.auth import scope as access
from app.auth.principal import Principal, current
from app.cameras.models import Camera, CameraStream
from app.exports.router import queue_export
from app.exports.schemas import ExportCreate
from app.extapi import media, tokens
from app.extapi.models import ApiClient
from app.extapi.schemas import (
    ExtAudio,
    ExtCamera,
    ExtCameraPage,
    ExtCameraRef,
    ExtClip,
    ExtClipIn,
    ExtLive,
    ExtMe,
    ExtPlayback,
    ExtRecordings,
    ExtSpan,
    ExtStatus,
    ExtStatusIn,
    ExtWebrtc,
)
from app.extapi.services import (
    ExtError,
    camera_rows,
    fleet_status,
    require_protocol,
    resolve_camera,
    time_window,
)
from app.groups.services import camera_scope
from app.hierarchy.models import HierarchyNode
from app.hierarchy.services import location_scope
from app.nodes.models import MediaNode
from app.playback.utils import build_audio_playlist, build_vod_playlist
from app.recordings.models import ExportJob, ExportState
from app.recordings.utils import compute_gaps, find_segments
from settings.settings import settings
from utilities.common import utcnow
from utilities.pagination import PageParams

router = APIRouter(prefix="/api/ext/v1", tags=["External API"])

HLS_MEDIA_TYPE = "application/vnd.apple.mpegurl"
VOD_MAX = timedelta(hours=24)
FLAG_VIDEO_ONLY = 1


def _client() -> ApiClient:
    client = current().api_client
    assert client is not None  # the guard's `external` rule set it
    return client  # type: ignore[return-value]


def _principal() -> Principal:
    return current()


def _ref(c: Camera) -> ExtCameraRef:
    return ExtCameraRef(id=c.id, name=c.name)


def _at(epoch: int) -> datetime:
    return datetime.fromtimestamp(epoch, tz=timezone.utc)


async def _audit(request: Request, action: str, camera_id: int | None, detail: dict | None = None) -> None:
    await record(_principal(), action, method=request.method, path=request.url.path, camera_id=camera_id,
                 detail=detail, ip=request.client.host if request.client else None)


async def _stream(camera: Camera, profile: str) -> CameraStream:
    stream = await CameraStream.get_or_none(camera_id=camera.id, profile=profile)
    if stream is None:
        raise ExtError(404, "profile_not_found", f"Camera {camera.name!r} has no {profile!r} stream",
                       {"profiles": await CameraStream.filter(camera_id=camera.id).values_list("profile", flat=True)})
    return stream


# ---------------------------------------------------------------- who am I

@router.get("/me", response_model=ExtMe, summary="This API client: name, camera scope, protocols, link lifetime")
async def me():
    client = _client()
    s = await access.summary(_principal())
    return ExtMe(id=client.id, name=client.name, all_cameras=client.all_cameras,
                 scope={"groups": s["groups"], "cameras": s["cameras"]}, protocols=client.protocols or [],
                 link_ttl_seconds=client.link_ttl_seconds, access=client.access, media_auth=settings.MEDIA_AUTH,
                 server_time=utcnow())


# ---------------------------------------------------------------- cameras

@router.get("/cameras", response_model=ExtCameraPage, summary="Find cameras (by ESSI name, text, location, group)")
async def list_cameras(
    page: PageParams = Depends(),
    name: list[str] | None = Query(default=None, description="Exact name(s), case-insensitive; repeat or comma-separate"),
    q: str | None = Query(default=None, max_length=128, description="Name contains"),
    location: str | None = Query(default=None, description="Location id or code: cameras there and below"),
    group: int | None = Query(default=None, description="Group id (with its sub-groups)"),
    status: str | None = Query(default=None, pattern="^(active|down)$"),
):
    qs = Camera.all()
    if (visible := await access.camera_q()) is not None:
        qs = qs.filter(visible)
    if name:
        wanted = [n.strip() for part in name for n in part.split(",") if n.strip()][:500]
        from tortoise.expressions import Q

        qs = qs.filter(Q(*[Q(name__iexact=n) for n in wanted], join_type="OR")) if wanted else qs
    if q and q.strip():
        qs = qs.filter(name__icontains=q.strip())
    if group is not None:
        if (g := await camera_scope(group, False, True)) is not None:
            qs = qs.filter(g)
    if location:
        node = (await HierarchyNode.get_or_none(id=int(location)) if location.isdigit() else None) or \
            await HierarchyNode.filter(code__iexact=location).first()
        if node is None:
            raise ExtError(404, "location_not_found", f"No location {location!r}")
        if (loc := await location_scope(node.id, False)) is not None:
            qs = qs.filter(loc)
    qs = qs.order_by("name", "id")
    if status:  # computed from stream state: filter the converted rows (small fleets; ≤10k cameras)
        rows = [r for r in await camera_rows(await qs) if r["status"] == status]
        items, total = rows[page.offset:page.offset + page.limit], len(rows)
    else:
        total = await qs.count()
        items = await camera_rows(await qs.offset(page.offset).limit(page.limit))
    return ExtCameraPage(items=[ExtCamera(**r) for r in items], total=total, limit=page.limit, offset=page.offset,
                         server_time=utcnow())


@router.get("/cameras/status", response_model=ExtStatus, summary="Fleet health: active / down per camera")
async def cameras_status(names: str | None = Query(default=None, description="Comma-separated names; default all")):
    return ExtStatus(**await fleet_status(names.split(",") if names else None))


@router.post("/cameras/status", response_model=ExtStatus, summary="Fleet health for a long list of names")
async def cameras_status_post(body: ExtStatusIn):
    return ExtStatus(**await fleet_status(body.names or None))


@router.get("/cameras/{ref}", response_model=ExtCamera, summary="One camera, by id or ESSI name")
async def get_camera(ref: str):
    return ExtCamera(**(await camera_rows([await resolve_camera(ref)]))[0])


# ---------------------------------------------------------------- live

@router.get("/cameras/{ref}/live", response_model=ExtLive, summary="Live links: RTSP, LL-HLS, WebRTC (signed)")
async def live(
    request: Request,
    ref: str,
    profile: str = Query(default="main", pattern=r"^[a-z0-9_-]{1,32}$"),
    protocols: str | None = Query(default=None, description="rtsp,hls,webrtc (default: all this client may use)"),
    access_mode: str | None = Query(default=None, alias="access", pattern="^(lan|public)$"),
):
    client = _client()
    allowed = [p for p in ("rtsp", "hls", "webrtc") if p in (client.protocols or [])]
    wanted = [p.strip() for p in protocols.split(",") if p.strip()] if protocols else allowed
    for p in wanted:
        if p not in ("rtsp", "hls", "webrtc"):
            raise ExtError(400, "bad_request", f"Unknown live protocol {p!r}")
        require_protocol(client, p)
    if not wanted:
        raise ExtError(403, "protocol_not_allowed", "This API client may not use any live protocol")
    camera = await resolve_camera(ref)
    if not camera.enabled:
        raise ExtError(409, "camera_disabled", f"Camera {camera.name!r} is disabled")
    stream = await _stream(camera, profile)
    assignment = await CameraAssignment.get_or_none(camera_id=camera.id).prefetch_related("node")
    if assignment is None or assignment.node is None:
        raise ExtError(409, "camera_unassigned", f"Camera {camera.name!r} is not running on any media node yet")
    token, exp = media.make(client.subject, "live", camera.id, client.link_ttl_seconds, profile)
    urls = media.live_urls(assignment.node, stream, access_mode or client.access, token)
    await _audit(request, "ext.live", camera.id, {"profile": profile, "protocols": wanted})
    return ExtLive(
        camera=_ref(camera), profile=profile, expires_at=_at(exp),
        rtsp=urls["rtsp"] if "rtsp" in wanted else None,
        hls=urls["hls"] if "hls" in wanted else None,
        webrtc=ExtWebrtc(whep=urls["whep"], page=urls["webrtc"]) if "webrtc" in wanted else None,
        audio=ExtAudio(codec=stream.audio_codec, sample_rate=stream.audio_sample_rate,
                       channels=stream.audio_channels) if stream.audio_state == "available" else None,
        server_time=utcnow())


# ---------------------------------------------------------------- recordings

@router.get("/cameras/{ref}/recordings", response_model=ExtRecordings, summary="What is recorded in a time range")
async def recordings(
    ref: str,
    profile: str = Query(default="main", pattern=r"^[a-z0-9_-]{1,32}$"),
    start: str | None = None,
    end: str | None = None,
):
    camera = await resolve_camera(ref)
    if start is None and end is None:
        e = utcnow()
        s = e - timedelta(hours=24)
    else:
        s, e = time_window(start, end or utcnow().isoformat(), None, None, None, 0, 0)
    if e - s > timedelta(days=31):
        raise ExtError(400, "range_too_long", "At most 31 days per request")
    segments = await find_segments(camera.id, profile, s, e)
    gaps = compute_gaps(segments, s, e)
    spans: list[ExtSpan] = []
    for seg in segments:
        a, b = max(s, seg.start_time), min(e, seg.end_time)
        if b <= a:
            continue
        if spans and (a - spans[-1].end).total_seconds() < 1:
            spans[-1].end = max(spans[-1].end, b)
        else:
            spans.append(ExtSpan(start=a, end=b))
    recorded = sum((x.end - x.start).total_seconds() for x in spans)
    return ExtRecordings(camera=_ref(camera), profile=profile, start=s, end=e,
                         first=spans[0].start if spans else None, last=spans[-1].end if spans else None,
                         recorded_seconds=round(recorded, 3), spans=spans,
                         gaps=[ExtSpan(start=a, end=b) for a, b in gaps])


@router.get("/cameras/{ref}/playback", response_model=ExtPlayback, summary="Recorded video as a signed HLS link")
async def playback(
    request: Request,
    ref: str,
    profile: str = Query(default="main", pattern=r"^[a-z0-9_-]{1,32}$"),
    start: str | None = None,
    end: str | None = None,
    timestamp: str | None = Query(default=None, description="With pre_seconds / post_seconds instead of start / end"),
    pre_seconds: int | None = Query(default=None, ge=0, le=86400),
    post_seconds: int | None = Query(default=None, ge=0, le=86400),
    video_only: bool = Query(default=False, description="Video track alone (browsers); audio_url gives the sound"),
    access_mode: str | None = Query(default=None, alias="access", pattern="^(lan|public)$"),
):
    client = _client()
    require_protocol(client, "vod")
    camera = await resolve_camera(ref)
    await _stream(camera, profile)
    s, e = time_window(start, end, timestamp, pre_seconds, post_seconds, 30, 30)
    if e - s > VOD_MAX:
        raise ExtError(400, "range_too_long", "At most 24 hours per playback link")
    segments = await find_segments(camera.id, profile, s, e)
    if not segments:
        raise ExtError(404, "no_recordings", f"Camera {camera.name!r} has no recording in this range")
    ttl = min(settings.EXT_VOD_TTL_MAX, max(client.link_ttl_seconds, int((e - s).total_seconds()) + 3600))
    mode = access_mode or client.access
    flags = FLAG_VIDEO_ONLY if video_only else 0
    rng = [int(s.timestamp() * 1000), int(e.timestamp() * 1000), flags, mode]
    token, exp = media.make(client.subject, "vod", camera.id, ttl, profile, r=rng)
    base = (settings.EXT_PUBLIC_URL or str(request.base_url)).rstrip("/")
    url = media.with_token(f"{base}/api/ext/v1/vod/index.m3u8", token)
    audio_url = None
    if video_only and any(seg.audio_codec for seg in segments):
        audio_url = media.with_token(f"{base}/api/ext/v1/vod/audio.m3u8", token)
    await _audit(request, "ext.playback", camera.id,
                 {"profile": profile, "start": s.isoformat(), "end": e.isoformat()})
    return ExtPlayback(camera=_ref(camera), profile=profile, url=url, audio_url=audio_url, start=s, end=e,
                       expires_at=_at(exp), has_gaps=bool(compute_gaps(segments, s, e)), server_time=utcnow())


def _vod_token(t: str) -> dict:
    try:
        payload = media.verify(t)
    except tokens.TokenError as exc:
        raise ExtError(401, "invalid_link", f"Playback link is not valid ({exc.code}); ask for a new one") from exc
    if payload.get("k") != "vod" or not isinstance(payload.get("r"), list) or not isinstance(payload.get("c"), int):
        raise ExtError(401, "invalid_link", "Not a playback link")
    return payload


async def _vod_segments(payload: dict):
    from app.extapi.services import revoked_subjects

    revoked = await revoked_subjects()
    if payload.get("iat", 0) < revoked.get(payload.get("s", ""), 0):
        raise ExtError(401, "invalid_link", "This playback link was revoked; ask for a new one")
    start_ms, end_ms, flags, mode = payload["r"]
    s = datetime.fromtimestamp(start_ms / 1000, tz=timezone.utc)
    e = datetime.fromtimestamp(end_ms / 1000, tz=timezone.utc)
    segments = await find_segments(payload["c"], payload["p"], s, e)
    nodes = {n.id: n for n in await MediaNode.filter(id__in={seg.node_id for seg in segments})}
    # Node media links: same subject and expiry, kind "rec", this camera only.
    node_token = tokens.sign(media.secret(), {"s": payload["s"], "k": "rec", "c": payload["c"], "p": payload["p"],
                                              "iat": payload["iat"], "exp": payload["exp"]})
    return segments, nodes, s, e, bool(flags & FLAG_VIDEO_ONLY), mode, node_token


@router.get("/vod/index.m3u8", response_class=PlainTextResponse, summary="Signed HLS VOD playlist (no API key)")
async def vod_playlist(t: str = Query(description="The signed token from /playback")):
    payload = _vod_token(t)
    segments, nodes, s, e, video_only, mode, node_token = await _vod_segments(payload)
    playlist = build_vod_playlist(segments, nodes, s, e, mode, video_only, False, False, node_token)
    if playlist is None:
        raise ExtError(404, "no_recordings", "No playable recording in this range (now)")
    return PlainTextResponse(playlist, media_type=HLS_MEDIA_TYPE, headers={"Cache-Control": "no-cache"})


@router.get("/vod/audio.m3u8", response_class=PlainTextResponse, summary="Signed AAC audio playlist (no API key)")
async def vod_audio(t: str = Query(description="The signed token from /playback")):
    payload = _vod_token(t)
    segments, nodes, s, e, _, mode, node_token = await _vod_segments(payload)
    playlist = build_audio_playlist(segments, nodes, s, e, mode, node_token)
    if playlist is None:
        raise ExtError(404, "no_recordings", "No audio in this range")
    return PlainTextResponse(playlist, media_type=HLS_MEDIA_TYPE, headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------- clips (MP4)

_STATE = {ExportState.QUEUED: "queued", ExportState.CLAIMED: "queued", ExportState.PROCESSING: "running",
          ExportState.FINALIZING: "running", ExportState.READY: "completed", ExportState.FAILED: "failed",
          ExportState.CANCELLED: "failed", ExportState.EXPIRED: "expired"}


async def _clip_out(job: ExportJob) -> ExtClip:
    client = _client()
    await job.fetch_related("node", "camera")
    download = None
    if job.state == ExportState.READY and job.node is not None:
        ttl = client.link_ttl_seconds
        if job.expires_at is not None:
            ttl = max(60, min(ttl, int((job.expires_at - utcnow()).total_seconds())))
        token, _ = media.make(client.subject, "clip", job.camera_id, ttl, x=str(job.id))
        download = media.with_token(
            f"{job.node.api_url_for(client.access).rstrip('/')}/api/v1/exports/{job.id}/file", token)
    return ExtClip(id=str(job.id), external_ref=job.external_ref, status=_STATE.get(job.state, "queued"),
                   camera=_ref(job.camera), start=job.start_time, end=job.end_time,
                   progress=round(job.progress_percent or 0, 1), download_url=download, expires_at=job.expires_at,
                   error=job.error_message if job.state in (ExportState.FAILED, ExportState.CANCELLED) else None,
                   metadata=(job.options or {}).get("metadata"), created_at=job.created_at)


async def _own_clip(**filters) -> ExportJob:
    job = await ExportJob.get_or_none(api_client_id=_client().id, **filters)
    if job is None:
        raise ExtError(404, "clip_not_found", "No such clip for this API client")
    return job


@router.post("/clips", response_model=ExtClip, summary="Make an MP4 clip (idempotent per external_ref)")
async def create_clip(request: Request, body: ExtClipIn):
    client = _client()
    require_protocol(client, "clip")
    if body.external_ref:
        existing = await ExportJob.get_or_none(api_client_id=client.id, external_ref=body.external_ref)
        if existing is not None:
            return await _clip_out(existing)
    camera = await resolve_camera(body.camera)
    s, e = time_window(body.start, body.end, body.timestamp, body.pre_seconds, body.post_seconds, 10, 10)
    if (e - s).total_seconds() > settings.EXT_CLIP_MAX_SECONDS:
        raise ExtError(400, "range_too_long", f"At most {settings.EXT_CLIP_MAX_SECONDS} s per clip")
    now = utcnow()
    if e > now:  # a clip around "now": cut at now rather than refuse
        e = now
        if e <= s:
            raise ExtError(400, "bad_request", "The clip starts in the future")
    export = ExportCreate(camera_id=camera.id, profile=body.profile, start_time=s, end_time=e)
    try:
        job = await queue_export(camera, export, api_client_id=client.id, external_ref=body.external_ref)
    except IntegrityError:  # the same external_ref raced in: return that one
        job = await _own_clip(external_ref=body.external_ref)
        return await _clip_out(job)
    if body.metadata:
        job.options = {**(job.options or {}), "metadata": body.metadata}
        await job.save(update_fields=["options", "updated_at"])
    await _audit(request, "ext.clip", camera.id, {"start": s.isoformat(), "end": e.isoformat(),
                                                  "external_ref": body.external_ref})
    return await _clip_out(job)


@router.get("/clips/by-ref/{external_ref}", response_model=ExtClip, summary="A clip by your own reference")
async def get_clip_by_ref(external_ref: str):
    return await _clip_out(await _own_clip(external_ref=external_ref))


@router.get("/clips/{clip_id}", response_model=ExtClip, summary="A clip's state and download link")
async def get_clip(clip_id: UUID):
    from app.exports.router import _expire

    await _expire()
    return await _clip_out(await _own_clip(id=clip_id))
