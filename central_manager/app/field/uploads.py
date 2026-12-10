"""Field Streams clip uploads (docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md §6).

The bytes always end on a media node in its External Video Store folder; central only keeps the catalog.
* native clients get a signed node URL and send the chunks there themselves (byte resume with Content-Range);
* the Satark adapter's relay sends everything to central, so central streams each chunk straight on to the node
  (nothing is written on central). The relay strips Content-Range: chunks are then appended in order and the size
  is checked at complete; a repeated Idempotency-Key is answered without appending again.
The node finishes the file (probe, faststart, MKV -> MP4) and reports back to /internal/v1/field/uploads/...
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from pathlib import PurePath

import httpx
from fastapi import HTTPException, Request

from app.extapi import media
from app.extapi.models import ApiClient
from app.extvideo.models import ExtVideoItem, ItemStatus
from app.extvideo.services import new_id as new_item_id
from app.field import services
from app.field.models import FieldBroadcast, FieldReport, FieldUpload, UploadState
from app.nodes.models import MediaNode, NodeState
from settings.settings import settings
from utilities.common import utcnow

logger = logging.getLogger("central.field.uploads")

RANGE_RE = re.compile(r"^bytes (\d+)-(\d+)/(\d+|\*)$")
_relaying = 0  # chunks passing through central right now


def _safe_filename(name: str | None) -> str:
    base = PurePath(str(name or "clip.mp4").replace("\\", "/")).name.strip()
    base = re.sub(r"[^A-Za-z0-9._ -]+", "_", base)[:200].strip(" .")
    return base or "clip.mp4"


async def _node_for(b: FieldBroadcast | None) -> MediaNode:
    """The broadcast's node when it is up (its recording is there too), else any node storing external videos."""
    if b is not None and b.node_id:
        node = await MediaNode.get_or_none(id=b.node_id)
        if node is not None and node.state in (NodeState.READY, NodeState.ACTIVE):
            return node
    from app.extvideo.services import node_extvideo

    for node in await MediaNode.filter(state__in=(NodeState.READY, NodeState.ACTIVE)).order_by("id"):
        report = node_extvideo(node)
        if report and report.get("enabled"):
            return node
    raise HTTPException(503, "No media node can store the clip now")


async def init_upload(b: FieldBroadcast | None, client: ApiClient | None, filename: str | None, total_bytes,
                      mode: str = "node") -> FieldUpload:
    try:
        total = int(total_bytes or 0)
    except (TypeError, ValueError):
        raise HTTPException(422, "total_bytes must be a number") from None
    if total < 0 or total > settings.FIELD_MAX_UPLOAD_BYTES:
        raise HTTPException(413, f"The clip may be at most {settings.FIELD_MAX_UPLOAD_BYTES} bytes")
    name = _safe_filename(filename)
    node = await _node_for(b)
    now = utcnow()
    if b is None:
        raise HTTPException(422, "An upload needs a broadcast")
    collection = await services.ensure_collection(b)
    # a fresh init replaces the open upload of the same file (the app restarts from init on any retry)
    for old in await FieldUpload.filter(broadcast_id=b.id, filename=name, state=UploadState.OPEN):
        old.state, old.error = UploadState.EXPIRED, "replaced by a new upload"
        await old.save(update_fields=["state", "error", "updated_at"])
    item = await ExtVideoItem.get_or_none(collection_id=collection.id, original_filename=name)
    if item is not None and item.status in (ItemStatus.COMPLETED, ItemStatus.DELETING):
        stem, dot, ext = name.rpartition(".")
        n = await ExtVideoItem.filter(collection_id=collection.id).count() + 1
        name = f"{stem or ext} ({n}){dot}{ext if stem else ''}"[:255]
        item = None
    values = {"status": ItemStatus.RECEIVING, "node_id": node.id, "size_expected": total, "received_bytes": 0,
              "content_type": "video/mp4", "scope": "field_clip", "last_error": None, "attempts": 0,
              "source_url": None, "relpath": None, "deleted_at": None,
              "participant": {"display_name": b.username or b.label, "identity": b.user_ref}}
    if item is None:
        item = await ExtVideoItem.create(id=new_item_id(), collection_id=collection.id, original_filename=name,
                                         metadata={"broadcast": b.public_id}, **values)
    else:
        await item.update_from_dict(values).save()
    upload = await FieldUpload.create(
        id=services.new_id("fu"), broadcast=b, item=item, node=node, filename=name, total_bytes=total, mode=mode,
        expires_at=now + timedelta(hours=settings.FIELD_UPLOAD_IDLE_HOURS))
    logger.info("Field upload %s (%s, %s bytes, %s) -> node %s", upload.id, name, total, mode, node.name)
    return upload


def upload_token(upload: FieldUpload, ttl: int | None = None) -> str:
    created = upload.created_at or utcnow()
    return media.make("field", "fu", "*", ttl or settings.FIELD_UPLOAD_LINK_TTL, x=upload.id, v=upload.item_id,
                      n=upload.total_bytes, f=upload.filename, d=created.strftime("%Y-%m-%d"))[0]


async def node_upload_url(upload: FieldUpload, access: str = "public") -> str:
    node = await MediaNode.get(id=upload.node_id)
    base = node.api_url_for(access).rstrip("/") if access != "internal" else node.api_url.rstrip("/")
    return media.with_token(f"{base}/api/v1/field/uploads/{upload.id}", upload_token(upload))


async def get_upload(upload_id: str, client: ApiClient | None = None) -> FieldUpload:
    upload = await FieldUpload.get_or_none(id=upload_id).prefetch_related("broadcast")
    if upload is None or (client is not None and upload.broadcast and upload.broadcast.client_id != client.id):
        raise HTTPException(404, "Upload not found")
    return upload


def _offset_from_range(header: str | None, total: int) -> tuple[int | None, int | None]:
    if not header:
        return None, None
    m = RANGE_RE.match(header.strip())
    if not m:
        raise HTTPException(400, "Bad Content-Range")
    start, end = int(m.group(1)), int(m.group(2))
    if end < start:
        raise HTTPException(400, "Bad Content-Range")
    return start, end - start + 1


async def relay_chunk(upload: FieldUpload, request: Request) -> dict:
    """Stream one chunk on to the node. Never buffered to disk; at most FIELD_MAX_CHUNK_BYTES."""
    global _relaying
    if upload.state != UploadState.OPEN:
        raise HTTPException(409, f"This upload is {upload.state.value}")
    key = (request.headers.get("idempotency-key") or "")[:128] or None
    if key and key == upload.last_chunk_key:
        return {"success": True, "upload_id": upload.id, "received_bytes": upload.received_bytes}
    start, length = _offset_from_range(request.headers.get("content-range"), upload.total_bytes)
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > settings.FIELD_MAX_CHUNK_BYTES:
        raise HTTPException(413, f"A chunk may be at most {settings.FIELD_MAX_CHUNK_BYTES} bytes")
    offset = start if start is not None else upload.received_bytes
    if _relaying >= settings.FIELD_MAX_RELAY_UPLOADS:
        raise HTTPException(503, "Too many uploads at once; try again", headers={"Retry-After": "2"})
    url = media.with_token(await node_upload_url(upload, "internal"), str(offset), name="offset")

    async def body():
        sent = 0
        async for block in request.stream():
            sent += len(block)
            if sent > settings.FIELD_MAX_CHUNK_BYTES:
                raise HTTPException(413, "Chunk too large")
            yield block

    _relaying += 1
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=10)) as http:
            r = await http.put(url, content=body(), headers={"content-type": "application/octet-stream"})
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"The storing node did not take the chunk ({type(exc).__name__})") from None
    finally:
        _relaying -= 1
    data = _json(r)
    detail = data.get("detail")
    if r.status_code == 409 and isinstance(detail, dict) and isinstance(detail.get("received_bytes"), int):
        raise HTTPException(409, {"message": detail.get("message") or "Chunk out of order",
                                  "received_bytes": detail["received_bytes"]})
    if r.status_code >= 400:
        raise HTTPException(r.status_code if r.status_code < 500 else 502, data.get("detail") or "Node refused the chunk")
    upload.received_bytes = int(data.get("received_bytes") or 0)
    upload.last_chunk_key = key
    upload.expires_at = utcnow() + timedelta(hours=settings.FIELD_UPLOAD_IDLE_HOURS)
    await upload.save(update_fields=["received_bytes", "last_chunk_key", "expires_at", "updated_at"])
    await ExtVideoItem.filter(id=upload.item_id).update(received_bytes=upload.received_bytes)
    return {"success": True, "upload_id": upload.id, "received_bytes": upload.received_bytes}


def _json(r: httpx.Response) -> dict:
    try:
        data = r.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


async def relay_complete(upload: FieldUpload) -> dict:
    if upload.state in (UploadState.PROCESSING, UploadState.COMPLETE):
        return status_view(upload)
    if upload.state != UploadState.OPEN:
        raise HTTPException(409, f"This upload is {upload.state.value}")
    url = await node_upload_url(upload, "internal")
    base, _, query = url.partition("?")
    try:
        async with httpx.AsyncClient(timeout=30) as http:
            r = await http.post(f"{base}/complete?{query}")
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"The storing node did not answer ({type(exc).__name__})") from None
    data = _json(r)
    if r.status_code >= 400:
        raise HTTPException(r.status_code if r.status_code < 500 else 502, data.get("detail") or "Node refused")
    if upload.state == UploadState.OPEN:  # the node's report may already have arrived
        upload.state = UploadState.PROCESSING
        upload.received_bytes = int(data.get("received_bytes") or upload.received_bytes)
        await upload.save(update_fields=["state", "received_bytes", "updated_at"])
    return status_view(upload)


def status_view(upload: FieldUpload) -> dict:
    return {"success": True, "upload_id": upload.id, "id": upload.id, "status": upload.state.value,
            "received_bytes": upload.received_bytes, "total_bytes": upload.total_bytes,
            "video_id": upload.item_id, "filename": upload.filename}


# ---------------------------------------------------------------- node reports

async def node_received(upload_id: str, node_id: int, received_bytes: int) -> None:
    """Native uploads: the node tells central that all bytes are in and it is finishing the file."""
    upload = await FieldUpload.get_or_none(id=upload_id)
    if upload is None or upload.node_id != node_id:
        raise HTTPException(404, "Upload not found")
    if upload.state == UploadState.OPEN:
        upload.state, upload.received_bytes = UploadState.PROCESSING, received_bytes
        await upload.save(update_fields=["state", "received_bytes", "updated_at"])
        await ExtVideoItem.filter(id=upload.item_id).update(received_bytes=received_bytes)


async def node_complete(upload_id: str, node_id: int, relpath: str, size_bytes: int, sha256: str | None,
                        duration: float | None, content_type: str | None) -> None:
    upload = await FieldUpload.get_or_none(id=upload_id).prefetch_related("broadcast", "broadcast__client")
    if upload is None or upload.node_id != node_id:
        raise HTTPException(404, "Upload not found")
    if upload.state not in (UploadState.OPEN, UploadState.PROCESSING):
        raise HTTPException(409, f"This upload is {upload.state.value}")
    item = await ExtVideoItem.get_or_none(id=upload.item_id)
    if item is None or item.status != ItemStatus.RECEIVING:
        raise HTTPException(409, "The clip was deleted")
    now = utcnow()
    days = services.retention_days(upload.broadcast.client if upload.broadcast else None)
    await ExtVideoItem.filter(id=item.id).update(
        status=ItemStatus.COMPLETED, relpath=relpath, size_bytes=size_bytes, received_bytes=size_bytes,
        sha256=sha256, duration_seconds=duration, content_type=content_type or item.content_type, completed_at=now,
        expires_at=now + timedelta(days=days), last_error=None)
    upload.state, upload.received_bytes = UploadState.COMPLETE, size_bytes
    await upload.save(update_fields=["state", "received_bytes", "updated_at"])
    logger.info("Field upload %s stored (%s bytes, %.1f s)", upload_id, size_bytes, duration or 0)
    b = upload.broadcast
    if b is not None:
        report = await FieldReport.get_or_none(broadcast_id=b.id)
        if report is not None and report.require_analytics:
            from app.field import hooks

            try:
                await hooks.request_analysis(await ExtVideoItem.get(id=item.id), trigger="report_flag")
            except HTTPException as exc:
                logger.info("Field upload %s: analytics not queued: %s", upload_id, exc.detail)
        await services.maybe_close(await FieldBroadcast.get(id=b.id))


async def node_failed(upload_id: str, node_id: int, message: str) -> None:
    upload = await FieldUpload.get_or_none(id=upload_id)
    if upload is None or upload.node_id != node_id:
        raise HTTPException(404, "Upload not found")
    upload.state, upload.error = UploadState.FAILED, (message or "Upload failed")[:255]
    await upload.save(update_fields=["state", "error", "updated_at"])
    await ExtVideoItem.filter(id=upload.item_id, status=ItemStatus.RECEIVING).update(
        status=ItemStatus.ERROR, last_error=upload.error)
    logger.warning("Field upload %s failed: %s", upload_id, upload.error)


async def expire_tick(now: datetime) -> None:
    for upload in await FieldUpload.filter(state=UploadState.OPEN, expires_at__lt=now):
        upload.state, upload.error = UploadState.EXPIRED, "no data for too long"
        await upload.save(update_fields=["state", "error", "updated_at"])
        await ExtVideoItem.filter(id=upload.item_id, status=ItemStatus.RECEIVING).update(
            status=ItemStatus.DELETED, deleted_at=now)
