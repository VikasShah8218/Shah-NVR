"""External Video Store logic (docs/ESSI-Service-doc/30_EXTERNAL_VIDEO_STORE_PLAN.md).

* save_handoff(): the ENS intake, one transaction, the reference VMS's exact counting rules (§5.1);
* claim / progress / complete / fail: the media node's download jobs (a lease, 5 tries, back-off 60 s doubling to 900 s);
* retention_tick(): files past EXTVIDEO_TTL_DAYS go to "deleting", their node removes them;
* views shared by the UI routes and the ENS admin reads.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta

from fastapi import HTTPException
from tortoise.exceptions import IntegrityError
from tortoise.expressions import Q
from tortoise.transactions import in_transaction

from app.extvideo.models import ExtVideoCollection, ExtVideoItem, ExtVideoReceipt, ItemStatus
from app.extvideo.policy import link_expiry
from app.nodes.models import MediaNode, NodeState
from app.runtime import service as rt
from settings.settings import settings
from utilities.common import utcnow

logger = logging.getLogger("central.extvideo")

ENS = "ens"
RETRY_BASE_SECONDS = 60
RETRY_MAX_SECONDS = 900
COLLECTION_FIELDS = {"title": 255, "description": 20000, "status": 32, "reason": 64, "handoff_type": 64}


def new_id() -> str:
    return f"ev_{uuid.uuid4().hex[:24]}"


def _dt(value) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else None


def _text(value, limit: int) -> str | None:
    return None if value is None else str(value)[:limit]


def _obj(value, default):
    return value if isinstance(value, type(default)) else default


# ---------------------------------------------------------------- ENS intake

async def save_handoff(room_name: str, payload: dict, recordings: list, request_id: str, expires_at: int) -> dict:
    """Store a verified handoff. Counts: new file = accepted; known but unfinished = updated (fresh link, tries
    reset); finished, without filename / url, or a replay of the same signed request = skipped."""
    for _ in range(2):  # a parallel identical request may insert the receipt first: then it is a replay
        try:
            return await _save(room_name, payload, recordings, request_id, expires_at)
        except IntegrityError:
            continue
    raise HTTPException(503, "ENS handoff intake is busy")


async def _save(room_name: str, payload: dict, recordings: list, request_id: str, expires_at: int) -> dict:
    now = utcnow()
    accepted = updated = skipped = 0
    video_ids: list[str] = []
    async with in_transaction() as conn:
        if expires_at < now.timestamp():
            raise HTTPException(401, "timestamp outside allowed skew")
        await ExtVideoReceipt.filter(expires_at__lt=int(now.timestamp())).using_db(conn).delete()
        received = await ExtVideoReceipt.filter(request_id=request_id).using_db(conn).exists()
        if not received and await ExtVideoReceipt.all().using_db(conn).count() >= settings.ENS_MAX_RECEIPTS:
            raise HTTPException(503, "ENS handoff intake is busy")
        if not recordings:  # ENS's live connection test (§11.6): "VMS stores nothing"
            if not received:
                await ExtVideoReceipt.create(request_id=request_id, expires_at=expires_at, using_db=conn)
            return {"success": True, "room_name": room_name, "accepted": 0, "updated": 0, "skipped": 0, "video_ids": []}

        fields ={k: _text(payload.get(k), limit) for k, limit in COLLECTION_FIELDS.items()}
        fields.update(
            source_system=_text(payload.get("source_system"), 32),
            started_at=_dt(payload.get("started_at")), ended_at=_dt(payload.get("ended_at")),
            source_created_at=_dt(payload.get("created_at")),
            participants=_obj(payload.get("participants"), []), alert=_obj(payload.get("alert"), {}),
            created_by=_obj(payload.get("created_by"), {}),
            target_user_ids=_obj(payload.get("target_satark_user_ids"), []),
            metadata={"meet_id": payload.get("meet_id"), "source_app": payload.get("source_app"),
                      "meeting_metadata": payload.get("metadata")},
        )
        collection = await ExtVideoCollection.get_or_none(source=ENS, external_ref=room_name).using_db(conn)
        if collection is None:
            collection = await ExtVideoCollection.create(source=ENS, external_ref=room_name, using_db=conn, **fields)
        elif not received:
            await ExtVideoCollection.filter(id=collection.id).using_db(conn).update(updated_at=now, **fields)

        for rec in recordings:
            if not isinstance(rec, dict) or not rec.get("filename") or not rec.get("url"):
                skipped += 1
                continue
            filename = str(rec["filename"])[:255]
            existing = await ExtVideoItem.get_or_none(collection_id=collection.id,
                                                      original_filename=filename).using_db(conn)
            if received or (existing and existing.status in (ItemStatus.COMPLETED, ItemStatus.DELETING,
                                                             ItemStatus.DELETED)):
                skipped += 1
                if existing:
                    video_ids.append(existing.id)
                continue
            try:
                size = int(rec.get("size_bytes") or 0)
            except (OverflowError, TypeError, ValueError):
                raise HTTPException(400, "invalid recording size") from None
            values = {
                "source_url": rec["url"], "link_expires_at": link_expiry(rec["url"]),
                "scope": _text(rec.get("scope"), 32), "participant": rec.get("participant"),
                "content_type": _text(rec.get("content_type"), 64) or "video/mp4", "size_expected": max(size, 0),
                "metadata": {"recording_metadata": rec.get("metadata"), "ens_created_at": rec.get("created_at"),
                             "ens_duration_seconds": rec.get("duration_seconds")},
                "status": ItemStatus.PENDING, "attempts": 0, "next_try_at": None, "last_error": None,
            }
            if existing:
                await ExtVideoItem.filter(id=existing.id).using_db(conn).update(updated_at=now, **values)
                updated += 1
                video_ids.append(existing.id)
            else:
                item = await ExtVideoItem.create(id=new_id(), collection_id=collection.id, original_filename=filename,
                                                 using_db=conn, **values)
                accepted += 1
                video_ids.append(item.id)

        if not received:
            await ExtVideoReceipt.create(request_id=request_id, expires_at=expires_at, using_db=conn)

    logger.info("ENS handoff room=%s accepted=%d updated=%d skipped=%d", room_name, accepted, updated, skipped)
    return {"success": True, "room_name": room_name, "accepted": accepted, "updated": updated, "skipped": skipped,
            "video_ids": video_ids}


# ---------------------------------------------------------------- node jobs

def _backoff(attempts: int) -> int:
    return min(RETRY_BASE_SECONDS * (2 ** max(min(attempts - 1, 10), 0)), RETRY_MAX_SECONDS)


async def _requeue_stale(now: datetime) -> None:
    await ExtVideoItem.filter(status=ItemStatus.DOWNLOADING, lease_expires_at__lt=now).update(
        status=ItemStatus.PENDING, lease_expires_at=None)
    await ExtVideoItem.filter(status=ItemStatus.PENDING, link_expires_at__lt=now).update(
        status=ItemStatus.ERROR, last_error="Download link expired; ENS must send the meeting again", source_url=None)


async def claim(node_id: int, free_bytes: int | None) -> dict | None:
    if not rt.on("EXTVIDEO_ENABLED"):
        return None
    if settings.EXTVIDEO_NODE_ID and node_id != settings.EXTVIDEO_NODE_ID:
        return None
    now = utcnow()
    await _requeue_stale(now)
    query = ExtVideoItem.filter(status=ItemStatus.PENDING).filter(Q(next_try_at__isnull=True) | Q(next_try_at__lte=now))
    if free_bytes is not None:
        query = query.filter(size_expected__lte=max(free_bytes, 0))
    for item in await query.order_by("created_at").limit(10).prefetch_related("collection"):
        claimed = await ExtVideoItem.filter(id=item.id, status=ItemStatus.PENDING).update(
            status=ItemStatus.DOWNLOADING, node_id=node_id, attempts=item.attempts + 1, received_bytes=0,
            lease_expires_at=now + timedelta(seconds=settings.EXTVIDEO_LEASE_SECONDS))
        if claimed:
            return {"id": item.id, "url": item.source_url, "filename": item.original_filename,
                    "size_expected": item.size_expected, "content_type": item.content_type,
                    "link_expires_at": int(item.link_expires_at.timestamp()) if item.link_expires_at else None,
                    "attempt": item.attempts + 1, "max_attempts": settings.ENS_MAX_ATTEMPTS,
                    "collection_ref": item.collection.external_ref, "created_date": item.created_at.strftime("%Y-%m-%d")}
    return None


async def _held(item_id: str, node_id: int) -> ExtVideoItem:
    item = await ExtVideoItem.get_or_none(id=item_id)
    if item is None:
        raise HTTPException(404, "External video not found")
    if item.status != ItemStatus.DOWNLOADING or item.node_id != node_id:
        raise HTTPException(409, "This download is no longer held by this node")
    return item


async def progress(item_id: str, node_id: int, received_bytes: int) -> None:
    item = await _held(item_id, node_id)
    item.received_bytes = max(received_bytes, 0)
    item.lease_expires_at = utcnow() + timedelta(seconds=settings.EXTVIDEO_LEASE_SECONDS)
    await item.save(update_fields=["received_bytes", "lease_expires_at", "updated_at"])


async def complete(item_id: str, node_id: int, relpath: str, size_bytes: int, sha256: str | None,
                   duration: float | None, content_type: str | None) -> None:
    item = await _held(item_id, node_id)
    now = utcnow()
    item.status, item.relpath, item.size_bytes, item.sha256 = ItemStatus.COMPLETED, relpath, size_bytes, sha256
    item.duration_seconds, item.completed_at, item.lease_expires_at = duration, now, None
    item.received_bytes, item.source_url, item.last_error = size_bytes, None, None
    if content_type:
        item.content_type = content_type
    item.expires_at = now + timedelta(days=settings.EXTVIDEO_TTL_DAYS) if settings.EXTVIDEO_TTL_DAYS > 0 else None
    await item.save()
    logger.info("External video %s stored on node %s (%s bytes)", item_id, node_id, size_bytes)


async def fail(item_id: str, node_id: int, message: str, retryable: bool) -> str:
    item = await _held(item_id, node_id)
    item.last_error, item.lease_expires_at = (message or "Download failed")[:255], None
    if not retryable or item.attempts >= settings.ENS_MAX_ATTEMPTS:
        item.status, item.next_try_at = ItemStatus.ERROR, None
    else:
        item.status, item.next_try_at = ItemStatus.PENDING, utcnow() + timedelta(seconds=_backoff(item.attempts))
    await item.save()
    logger.warning("External video %s try %d failed: %s -> %s", item_id, item.attempts, item.last_error, item.status)
    return item.status


async def deletions(node_id: int) -> list[dict]:
    rows = await ExtVideoItem.filter(status=ItemStatus.DELETING, node_id=node_id).limit(200)
    return [{"id": r.id, "relpath": r.relpath} for r in rows]


async def deleted(item_id: str, node_id: int) -> None:
    await ExtVideoItem.filter(id=item_id, node_id=node_id, status=ItemStatus.DELETING).update(
        status=ItemStatus.DELETED, deleted_at=utcnow(), relpath=None)


# ---------------------------------------------------------------- admin actions

async def delete_item(item: ExtVideoItem) -> None:
    if item.status in (ItemStatus.DELETING, ItemStatus.DELETED):
        return
    if item.status == ItemStatus.COMPLETED and item.node_id:
        await ExtVideoItem.filter(id=item.id).update(status=ItemStatus.DELETING, source_url=None)
    else:  # nothing stored (a running download learns it at its next report and drops the file)
        await ExtVideoItem.filter(id=item.id).update(status=ItemStatus.DELETED, deleted_at=utcnow(), source_url=None,
                                                     lease_expires_at=None)


async def retry_item(item: ExtVideoItem) -> None:
    if item.status != ItemStatus.ERROR:
        raise HTTPException(409, "Only a failed download can be retried")
    if not item.source_url or (item.link_expires_at and item.link_expires_at <= utcnow()):
        raise HTTPException(409, "The download link has expired; ENS must send the meeting again")
    await ExtVideoItem.filter(id=item.id).update(status=ItemStatus.PENDING, attempts=0, next_try_at=None,
                                                 last_error=None)


async def retention_tick() -> None:
    now = utcnow()
    await ExtVideoItem.filter(status=ItemStatus.COMPLETED, expires_at__lt=now).update(status=ItemStatus.DELETING)
    await ExtVideoItem.filter(status=ItemStatus.DELETING, node_id__isnull=True).update(
        status=ItemStatus.DELETED, deleted_at=now, relpath=None)
    await ExtVideoReceipt.filter(expires_at__lt=int(now.timestamp())).delete()
    await _requeue_stale(now)


# ---------------------------------------------------------------- storing nodes

def node_extvideo(node: MediaNode) -> dict | None:
    report = (node.metrics or {}).get("extvideo")
    return report if isinstance(report, dict) else None


async def storage_nodes() -> list[dict]:
    out = []
    for node in await MediaNode.all().order_by("name"):
        report = node_extvideo(node)
        if not report:
            continue
        out.append({"node_id": node.id, "name": node.name, "online": node.state not in (NodeState.UNREACHABLE,
                                                                                        NodeState.OFFLINE),
                    "enabled": bool(report.get("enabled")), "free_bytes": report.get("free_bytes"),
                    "used_bytes": report.get("used_bytes"), "busy": bool(report.get("busy")),
                    "chosen": settings.EXTVIDEO_NODE_ID in (None, node.id)})
    return out


# ---------------------------------------------------------------- views

def _person(person) -> dict | None:
    if not isinstance(person, dict):
        return None
    return {k: person.get(k) for k in ("display_name", "identity")}


def ens_meeting_view(c: ExtVideoCollection) -> dict:
    alert = c.alert if isinstance(c.alert, dict) else {}
    return {"room_name": c.external_ref, "title": c.title,
            "alert": {k: alert.get(k) for k in ("message", "event_type")}, "created_by": _person(c.created_by),
            "participant_count": len(c.participants) if isinstance(c.participants, list) else 0,
            "created_at": c.created_at.isoformat() if c.created_at else None}


def ens_recording_view(v: ExtVideoItem) -> dict:
    ready = v.status == ItemStatus.COMPLETED
    return {"id": v.id, "scope": v.scope, "participant": _person(v.participant), "status": v.status.value,
            "error": v.last_error if v.status == ItemStatus.ERROR else None, "duration_seconds": v.duration_seconds,
            "total_bytes": v.size_bytes or v.size_expected, "original_filename": v.original_filename,
            "play_url": f"/api/v1/extvideo/items/{v.id}/link" if ready else None,
            "download_url": f"/api/v1/extvideo/items/{v.id}/link?download=true" if ready else None,
            "created_at": v.created_at.isoformat() if v.created_at else None}


SCOPE_ORDER = {"room_composite": 0, "participant": 1, "screen_share": 2}


def sort_items(items: list[ExtVideoItem]) -> list[ExtVideoItem]:
    return sorted(items, key=lambda i: (SCOPE_ORDER.get(i.scope or "", 3), i.original_filename))
