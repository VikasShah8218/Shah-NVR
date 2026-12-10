"""Field Streams core (docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md §4-§5).

* create_session(): join-or-create a broadcast (§4.1), its node (§4.2) and its temporary mobile camera (§4.3);
* the state machine (§4.4): video up / down comes from the node's stream-status report (every 10 s), timeouts from
  sweep_tick(); the camera's field_state mirrors the broadcast so the Live page can show LIVE / RECONNECTING / ENDED;
* save_report() (§5): stores the report, names the broadcast for analytics, queues the GIS registration.
Generic: the Satark adapter (app/satark) and the native API (/api/field/v1) both call these.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from datetime import datetime, timedelta

from fastapi import HTTPException
from tortoise.transactions import in_transaction

from app.assignments.models import CameraAssignment
from app.assignments.services import assign_camera, pick_node
from app.cameras.models import Camera, CameraStream
from app.extapi import media
from app.extapi.models import ApiClient
from app.extvideo.models import ExtVideoCollection, ExtVideoItem, ItemStatus
from app.field.models import (
    OPEN_STATES, BroadcastState, FieldBroadcast, FieldReport, FieldSession, FieldUpload, UploadState,
)
from app.groups.models import CameraGroup
from app.nodes.models import MediaNode
from app.runtime import service as rt
from settings.settings import settings
from utilities.common import utcnow

logger = logging.getLogger("central.field")

PROFILE = "main"
PUBLISHER = "publisher"  # CameraStream.source_url marker: MediaMTX waits for a publisher instead of pulling
SOURCE = "field"  # ExtVideoCollection.source
CAMERA_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,127}$")
# node stream states in which the publisher's video is up (app/node/services.py stream_status_tick)
UP_STATES = {"STREAMING", "RECORDING", "NOT_RECORDING", "SCHEDULED_OFF", "EVENT_STANDBY"}


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:24]}"


def options(client: ApiClient | None) -> dict:
    from app.extapi.schemas import ApiClientFieldOptions

    return ApiClientFieldOptions(**((client.field_options if client else None) or {})).model_dump()


def label_of(client: ApiClient | None) -> str:
    if client is None:
        return "Field"
    return options(client)["source_label"] or client.name


def retention_days(client: ApiClient | None) -> int:
    return int(options(client).get("retention_days") or rt.value("FIELD_RETENTION_DAYS"))


def require_publisher(client: ApiClient | None) -> ApiClient:
    if not rt.on("FIELD_ENABLED"):
        raise HTTPException(404, "Field Streams is not enabled")
    if client is None or "publish" not in (client.capabilities or []):
        raise HTTPException(403, "This API client may not publish video")
    return client


async def _set_state(b: FieldBroadcast, state: BroadcastState, now: datetime | None = None) -> None:
    now = now or utcnow()
    if b.state == state:
        return
    old, b.state, b.state_changed_at = b.state, state, now
    if state == BroadcastState.ENDED and b.ended_at is None:
        b.ended_at = now
    if state == BroadcastState.CLOSED:
        b.closed_at = now
        b.ended_at = b.ended_at or now
    await b.save(update_fields=["state", "state_changed_at", "ended_at", "closed_at", "updated_at"])
    # plan 56: a reused camera belongs to the phone's newest live; an older broadcast closing later leaves it alone
    if b.camera_id and not await FieldBroadcast.filter(camera_id=b.camera_id, id__gt=b.id).exists():
        fields = {"field_state": state.value}
        if state in (BroadcastState.ENDED, BroadcastState.CLOSED):
            # plan 55: ended = no more live, so no operations; the scheduler releases it, the node drops the path,
            # its recordings stay until retention and a clip upload still attaches to the broadcast
            fields["enabled"] = False
        await Camera.filter(id=b.camera_id).update(**fields)
    logger.info("Field broadcast %s: %s -> %s", b.public_id, old, state)


# ---------------------------------------------------------------- sessions (§4.1)

def _clean(value, limit: int = 128) -> str | None:
    if value is None:
        return None
    text = str(value).strip()[:limit]
    return text or None


async def create_session(client: ApiClient, label=None, device_id=None, device_name=None) -> FieldSession:
    """A new session; it joins the device's open broadcast when that one is not live (a reconnect), else a new
    broadcast. A live broadcast is never joined: two phones may share Android's Build.ID (Satark M2)."""
    label, device_id, device_name = _clean(label), _clean(device_id), _clean(device_name)
    now = utcnow()
    since = now - timedelta(seconds=int(rt.value("FIELD_JOIN_SECONDS")))
    broadcast = None
    if device_id or label or device_name:
        broadcast = await FieldBroadcast.filter(
            client_id=client.id, label=label, device_id=device_id, device_name=device_name, released=False,
            state__in=(BroadcastState.WAITING, BroadcastState.RECONNECTING), updated_at__gte=since,
        ).order_by("-updated_at").first()
    if broadcast is None:
        broadcast = await _new_broadcast(client, label, device_id, device_name)
    else:
        await FieldSession.filter(broadcast_id=broadcast.id, released_at=None).update(
            released_at=now, release_reason="replaced")
        logger.info("Field broadcast %s: reconnect joined", broadcast.public_id)
    session = await FieldSession.create(id=new_id("ms"), broadcast=broadcast, last_heartbeat_at=now)
    await FieldBroadcast.filter(id=broadcast.id).update(updated_at=now)
    if broadcast.node_id:
        asyncio.get_running_loop().create_task(_poke_node(broadcast.node_id))
    return session


async def _group_for(client: ApiClient) -> int | None:
    opts = options(client)
    if opts.get("group_id") and await CameraGroup.exists(id=opts["group_id"]):
        return opts["group_id"]
    from app.groups.services import create_group

    name = f"Mobile · {label_of(client)}"[:128]
    group = await CameraGroup.get_or_none(parent_id=None, name=name)
    if group is None:
        try:
            group = await create_group(name, "Field Streams broadcasts (temporary mobile cameras)", None)
        except HTTPException:
            group = await CameraGroup.get_or_none(parent_id=None, name=name)
    return group.id if group else None


async def _pick() -> MediaNode:
    now = utcnow()
    load: dict[int, int] = {}
    for node_id in await CameraAssignment.filter(node_id__isnull=False).values_list("node_id", flat=True):
        load[node_id] = load.get(node_id, 0) + 1
    node = pick_node(await MediaNode.all(), load, now)
    if node is None:
        raise HTTPException(503, "No media node can take a live stream now")
    return node


async def _new_broadcast(client: ApiClient, label, device_id, device_name) -> FieldBroadcast:
    if client.max_streams:
        live = await FieldBroadcast.filter(client_id=client.id, state__in=OPEN_STATES).count()
        if live >= client.max_streams:
            raise HTTPException(429, f"This client already has {live} live broadcasts (limit {client.max_streams})")
    node = await _pick()
    group_id = await _group_for(client)
    name = f"{label_of(client)} · {label or device_name or 'phone'}"[:128]
    camera = await _phone_camera(client, label, device_id, device_name) if rt.on("FIELD_REUSE_CAMERAS") else None
    if camera is not None:
        await Camera.filter(id=camera.id).update(
            name=name, enabled=True, field_state=BroadcastState.WAITING.value, group_id=group_id,
            retention_days=retention_days(client))
        broadcast = await FieldBroadcast.create(
            public_id=new_id("fb"), client=client, label=label, device_id=device_id, device_name=device_name,
            camera_id=camera.id, node=node, state_changed_at=utcnow())
        await assign_camera(camera.id, node, "field_broadcast")
        logger.info("Field broadcast %s: new, reusing camera %s on node %s", broadcast.public_id, camera.id, node.name)
        return broadcast
    async with in_transaction():
        camera = await Camera.create(
            name=name, description="Field Streams broadcast", enabled=True, expose_via_onvif=False,
            retention_days=retention_days(client), recording_mode="always", group_id=group_id, kind="mobile",
            field_state=BroadcastState.WAITING.value)
        await CameraStream.create(camera=camera, profile=PROFILE, source_url=PUBLISHER, record=True)
        broadcast = await FieldBroadcast.create(
            public_id=new_id("fb"), client=client, label=label, device_id=device_id, device_name=device_name,
            camera=camera, node=node, state_changed_at=utcnow())
    await assign_camera(camera.id, node, "field_broadcast")
    logger.info("Field broadcast %s: new, camera %s on node %s", broadcast.public_id, camera.id, node.name)
    return broadcast


async def _phone_camera(client: ApiClient, label, device_id, device_name) -> Camera | None:
    """The camera of this phone's last live (plan 56 §4): same client and device fields, that live over. A camera
    still live is never shared: two phones may report the same Android Build.ID."""
    if not (device_id or label or device_name):
        return None
    last = await FieldBroadcast.filter(
        client_id=client.id, label=label, device_id=device_id, device_name=device_name, camera_id__isnull=False,
    ).order_by("-id").first()
    if last is None or last.state in OPEN_STATES:
        return None
    if await FieldBroadcast.filter(camera_id=last.camera_id, state__in=OPEN_STATES).exists():
        return None
    camera = await Camera.get_or_none(id=last.camera_id, kind="mobile")
    if camera is None or not await CameraStream.exists(camera_id=camera.id, profile=PROFILE, source_url=PUBLISHER):
        return None
    return camera


async def _poke_node(node_id: int) -> None:
    """Ask the node to add the new path now (it would within RECONCILE_INTERVAL anyway): the phone's WHIP offer
    follows the create call within a second or two."""
    from app.nodes.client import call_node

    node = await MediaNode.get_or_none(id=node_id)
    if node is None:
        return
    try:
        await call_node(node, "/api/v1/field/sync", timeout=5)
    except HTTPException as exc:
        logger.debug("Field: node %s sync poke failed: %s", node.name, exc.detail)


async def get_session(session_id: str, client: ApiClient | None = None) -> FieldSession:
    session = await FieldSession.get_or_none(id=session_id).prefetch_related("broadcast")
    if session is None or (client is not None and session.broadcast.client_id != client.id):
        raise HTTPException(404, "Session not found")
    return session


async def heartbeat(session: FieldSession) -> None:
    now = utcnow()
    await FieldSession.filter(id=session.id).update(last_heartbeat_at=now)
    if session.broadcast.state in OPEN_STATES:
        await FieldBroadcast.filter(id=session.broadcast_id).update(updated_at=now)


async def release_session(session: FieldSession) -> None:
    """DELETE: without a report the phone is reconnecting (it drops the old session before making a new one),
    so the broadcast stays open. After a report it is the end: ended now, closed when the clip is in."""
    now = utcnow()
    await FieldSession.filter(id=session.id, released_at=None).update(released_at=now, release_reason="client")
    b = await FieldBroadcast.get(id=session.broadcast_id)
    if not await FieldReport.exists(broadcast_id=b.id):
        return
    b.released = True
    await b.save(update_fields=["released", "updated_at"])
    await stop_live(b, "released", now)
    await maybe_close(b)


async def stop_live(b: FieldBroadcast, reason: str, now: datetime | None = None) -> bool:
    """End the live now (docs/ESSI-Service-doc/55_FIELD_LIVE_STOP_PLAN.md): report, phone silent, sessions deleted,
    operator, or a timeout. The reason is kept in metadata["end_reason"]. False when it was not open."""
    if b.state not in OPEN_STATES:
        return False
    now = now or utcnow()
    if b.state == BroadcastState.LIVE and b.last_live_at:
        b.live_seconds += max((now - b.last_live_at).total_seconds(), 0)
        b.last_live_at = now
    b.metadata = {**(b.metadata or {}), "end_reason": reason}
    await b.save(update_fields=["metadata", "live_seconds", "last_live_at", "updated_at"])
    await _set_state(b, BroadcastState.ENDED, now)
    logger.info("Field broadcast %s: live stopped (%s)", b.public_id, reason)
    return True


async def maybe_close(b: FieldBroadcast) -> None:
    """Released and no upload still running -> closed."""
    if b.state == BroadcastState.CLOSED or not b.released or b.state in OPEN_STATES:
        return
    busy = await FieldUpload.filter(broadcast_id=b.id, state__in=(UploadState.OPEN, UploadState.PROCESSING)).exists()
    if not busy:
        await _set_state(b, BroadcastState.CLOSED)


async def end_broadcast(b: FieldBroadcast) -> None:
    """Operator: stop treating it as live (a running publisher is dropped when the node removes the path)."""
    await stop_live(b, "operator")
    b.released = True
    await b.save(update_fields=["released", "updated_at"])
    await maybe_close(b)


# ---------------------------------------------------------------- publishing

def publish_token(b: FieldBroadcast, session: FieldSession) -> str:
    """Path-bound start token (the node's MediaMTX hook checks it when MEDIA_AUTH is on)."""
    subject = f"a:{b.client_id}" if b.client_id else "a:0"
    return media.make(subject, "pub", b.camera_id, settings.FIELD_PUBLISH_TOKEN_TTL, PROFILE, x=session.id)[0]


def path_of(b: FieldBroadcast) -> str:
    return f"cam-{b.camera_id}/{PROFILE}"


async def publish_urls(b: FieldBroadcast, session: FieldSession, access: str = "public") -> dict:
    node = await MediaNode.get_or_none(id=b.node_id) if b.node_id else None
    if node is None:
        return {}
    token = publish_token(b, session)
    host = node.media_host_for(access)
    scheme = node.media_scheme_for(access)
    path = path_of(b)
    out = {
        "whip": media.with_token(f"{scheme}://{host}:{node.webrtc_port_for(access)}/{path}/whip", token),
        "rtsp": f"rtsp://t:{token}@{host}:{node.rtsp_port_for(access)}/{path}",
    }
    caps = (node.metrics or {}).get("field") or {}
    if caps.get("rtmp_port"):
        out["rtmp"] = f"rtmp://{host}:{caps['rtmp_port']}/{path}?t={token}"
    if caps.get("srt_port"):
        out["srt"] = f"srt://{host}:{caps['srt_port']}?streamid=publish:{path}:t:{token}"
    return out


async def node_whip_url(b: FieldBroadcast) -> str:
    """Where central forwards a relayed WHIP offer (the node's own address, central -> node)."""
    node = await MediaNode.get_or_none(id=b.node_id) if b.node_id else None
    if node is None:
        raise HTTPException(503, "The broadcast has no media node")
    return f"{node.media_scheme_for('lan')}://{node.media_host_for('lan')}:{node.webrtc_port_for('lan')}/{path_of(b)}/whip"


# ---------------------------------------------------------------- liveness (§4.4)

async def on_stream_status(node_id: int, items: list) -> None:
    """Called with every node stream-status report: video up / down for mobile cameras."""
    ids = {i.camera_id: i.status for i in items if getattr(i, "profile", PROFILE) == PROFILE}
    if not ids:
        return
    broadcasts = await FieldBroadcast.filter(camera_id__in=list(ids), state__in=OPEN_STATES)
    now = utcnow()
    for b in broadcasts:
        status = ids.get(b.camera_id)
        up = str(getattr(status, "value", status) or "").upper() in UP_STATES
        await _video(b, up, now)


async def _video(b: FieldBroadcast, up: bool, now: datetime) -> None:
    if up:
        if b.state == BroadcastState.LIVE and b.last_live_at:
            b.live_seconds += max((now - b.last_live_at).total_seconds(), 0)
        b.first_live_at = b.first_live_at or now
        b.last_live_at = now
        await b.save(update_fields=["first_live_at", "last_live_at", "live_seconds", "updated_at"])
        if b.state != BroadcastState.LIVE:
            await _set_state(b, BroadcastState.LIVE, now)
    elif b.state == BroadcastState.LIVE:
        if b.last_live_at:
            b.live_seconds += max((now - b.last_live_at).total_seconds(), 0)
        b.drops += 1
        b.last_live_at = now
        await b.save(update_fields=["drops", "live_seconds", "last_live_at", "updated_at"])
        await _set_state(b, BroadcastState.RECONNECTING, now)


async def sweep_tick() -> None:
    """Timeouts: no first video, reconnect grace over, nothing more coming, retention over; stale uploads."""
    if not rt.on("FIELD_ENABLED"):
        return
    now = utcnow()
    first = now - timedelta(seconds=int(rt.value("FIELD_FIRST_MEDIA_SECONDS")))
    grace = now - timedelta(seconds=int(rt.value("FIELD_RECONNECT_GRACE_SECONDS")))
    for b in await FieldBroadcast.filter(state=BroadcastState.WAITING, state_changed_at__lt=first, updated_at__lt=first):
        await stop_live(b, "no_video", now)
    for b in await FieldBroadcast.filter(state=BroadcastState.RECONNECTING, state_changed_at__lt=grace,
                                         updated_at__lt=grace):
        await stop_live(b, "reconnect_timeout", now)
    await _stop_silent(now)
    idle = now - timedelta(hours=settings.FIELD_CLOSE_AFTER_HOURS)
    for b in await FieldBroadcast.filter(state=BroadcastState.ENDED, ended_at__lt=idle):
        await _set_state(b, BroadcastState.CLOSED, now)
    for b in await FieldBroadcast.filter(state=BroadcastState.ENDED, released=True):
        await maybe_close(b)
    await FieldSession.filter(released_at=None, last_heartbeat_at__lt=grace).update(released_at=now,
                                                                                    release_reason="expired")
    from app.field import uploads

    await uploads.expire_tick(now)
    await _retention(now)


async def _stop_silent(now: datetime) -> None:
    """Plan 55 §3: the phone is gone, not reconnecting.
    * every session deleted and no new one for FIELD_RELEASE_REJOIN_SECONDS (a reconnect opens one within seconds);
    * video gone (RECONNECTING) and neither a heartbeat nor a new session for FIELD_HEARTBEAT_LOST_SECONDS
      (Close without the form, app killed). Bad network with heartbeats still coming stays RECONNECTING."""
    rejoin = now - timedelta(seconds=int(rt.value("FIELD_RELEASE_REJOIN_SECONDS")))
    silent = now - timedelta(seconds=int(rt.value("FIELD_HEARTBEAT_LOST_SECONDS")))
    for b in await FieldBroadcast.filter(state__in=OPEN_STATES):
        sessions = await FieldSession.filter(broadcast_id=b.id).values("released_at", "last_heartbeat_at", "created_at")
        if not sessions:
            continue
        if all(s["released_at"] for s in sessions):
            if max(s["released_at"] for s in sessions) < rejoin:
                await stop_live(b, "released", now)
            continue
        if b.state == BroadcastState.RECONNECTING:
            last = max(max(s["last_heartbeat_at"] or s["created_at"], s["created_at"]) for s in sessions)
            if last < silent and (b.state_changed_at or now) < silent:
                await stop_live(b, "heartbeat_lost", now)


_retention_at: datetime | None = None


async def _retention(now: datetime) -> None:
    """A mobile camera goes when its newest broadcast closed more than its retention ago and none is open
    (plan 56: one camera serves many lives of a phone). Its recordings were aged out already. Every 10 minutes."""
    global _retention_at
    if _retention_at is not None and now - _retention_at < timedelta(minutes=10):
        return
    _retention_at = now
    for camera_id in await Camera.filter(kind="mobile").values_list("id", flat=True):
        bs = await FieldBroadcast.filter(camera_id=camera_id).prefetch_related("client").order_by("-id")
        if not bs or any(b.state != BroadcastState.CLOSED for b in bs):
            continue
        newest = max((b.closed_at for b in bs if b.closed_at), default=None)
        if newest and newest < now - timedelta(days=retention_days(bs[0].client) + 1):
            await FieldBroadcast.filter(camera_id=camera_id).update(camera_id=None)
            await Camera.filter(id=camera_id, kind="mobile").delete()
            logger.info("Field: mobile camera %s removed after retention (%s broadcasts)", camera_id, len(bs))


# ---------------------------------------------------------------- report (§5)

def _float(value) -> float | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def resolve_camera_name(body: dict) -> str:
    """The analytics identity: Satark's user_<id>_<unix> when valid, else made the same way (Frigate's rule)."""
    name = str(body.get("camera_name") or "").strip().lower()
    if CAMERA_NAME_RE.fullmatch(name):
        return name
    uid = re.sub(r"[^a-z0-9]+", "", str(body.get("user_id") if body.get("user_id") is not None else "0").lower()) or "0"
    return f"user_{uid}_{int(utcnow().timestamp())}"


async def ensure_collection(b: FieldBroadcast) -> ExtVideoCollection:
    """The External Video Store collection that holds this broadcast's clip(s)."""
    if b.collection_id:
        c = await ExtVideoCollection.get_or_none(id=b.collection_id)
        if c is not None:
            return c
    client = await ApiClient.get_or_none(id=b.client_id) if b.client_id else None
    c, _ = await ExtVideoCollection.get_or_create(
        source=SOURCE, external_ref=b.public_id,
        defaults={"source_system": label_of(client).lower()[:32], "title": _title(b, client),
                  "started_at": b.started_at, "participants": [], "alert": {}, "created_by": {},
                  "target_user_ids": [], "metadata": {}})
    b.collection_id = c.id
    await FieldBroadcast.filter(id=b.id).update(collection_id=c.id)
    return c


def _title(b: FieldBroadcast, client: ApiClient | None) -> str:
    who = b.username or b.label or b.device_name or "phone"
    return f"{label_of(client)} · {who}"[:255]


async def save_report(b: FieldBroadcast, body: dict) -> FieldReport:
    lat, lon = _float(body.get("location_lat", body.get("latitude"))), _float(body.get("location_lon", body.get("longitude")))
    if lat is not None and not -90 <= lat <= 90:
        raise HTTPException(422, "location_lat must be between -90 and 90")
    if lon is not None and not -180 <= lon <= 180:
        raise HTTPException(422, "location_lon must be between -180 and 180")
    types = body.get("analytics_types") or []
    fields = {
        "purpose": _clean(body.get("purpose"), 255), "require_analytics": bool(body.get("require_analytics")),
        "latitude": lat, "longitude": lon, "location_text": _clean(body.get("location_text"), 512),
        "district": _clean(body.get("district"), 64), "district_name": _clean(body.get("district_name"), 128),
        "landmark": _clean(body.get("landmark"), 255),
        "analytics_types": [str(t)[:16] for t in types][:10] if isinstance(types, list) else [],
        "notes": _clean(body.get("notes"), 20000), "start_time": _float(body.get("start_time")), "body": body,
    }
    report = await FieldReport.get_or_none(broadcast_id=b.id)
    if report is None:
        report = await FieldReport.create(broadcast_id=b.id, **fields)
    else:
        await report.update_from_dict(fields).save()
    camera_name = resolve_camera_name(body)
    clash = await FieldBroadcast.filter(camera_name=camera_name).exclude(id=b.id).exists()
    if clash:
        camera_name = f"{camera_name}-{b.id}"[:128]
    b.camera_name = camera_name
    b.user_ref = _clean(body.get("user_id"), 64)
    b.username = _clean(body.get("username"), 128)
    await b.save(update_fields=["camera_name", "user_ref", "username", "updated_at"])
    client = await ApiClient.get_or_none(id=b.client_id) if b.client_id else None
    if b.camera_id and b.username:
        await Camera.filter(id=b.camera_id).update(name=f"{label_of(client)} · {b.username}"[:128])
    c = await ensure_collection(b)
    c.title = _title(b, client)
    c.description = fields["notes"] or fields["purpose"]
    c.participants = [{"identity": b.user_ref, "display_name": b.username or b.user_ref, "role": "officer"}] \
        if (b.user_ref or b.username) else []
    c.metadata = {"report": _public_report(report), "camera_name": camera_name, "broadcast": b.public_id}
    await c.save()
    from app.field import hooks

    if lat is not None and lon is not None and options(client).get("gis"):
        await hooks.enqueue_gis(b, report, client)
    if rt.on("FIELD_STOP_ON_REPORT"):  # plan 55: the app sends the report when the officer presses Stop
        await stop_live(b, "report")
    return report


def _public_report(r: FieldReport) -> dict:
    return {"purpose": r.purpose, "require_analytics": r.require_analytics, "latitude": r.latitude,
            "longitude": r.longitude, "location_text": r.location_text, "district": r.district,
            "district_name": r.district_name, "landmark": r.landmark, "analytics_types": r.analytics_types,
            "notes": r.notes, "start_time": r.start_time}


public_report = _public_report


async def clip_items(b: FieldBroadcast) -> list[ExtVideoItem]:
    if not b.collection_id:
        return []
    return await ExtVideoItem.filter(collection_id=b.collection_id).exclude(status=ItemStatus.DELETED).order_by(
        "created_at")
