"""External Video Store API for our own users (web / desktop) and for the media nodes.

/api/v1/extvideo/...        signed-in users: EXTVIDEO_VIEW reads and plays, EXTVIDEO_MANAGE deletes / retries
/internal/v1/extvideo/...   media nodes: claim a download, report progress / complete / fail, pick up deletions
"""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException, Query
from tortoise.expressions import Q, Subquery
from tortoise.functions import Count, Sum

from app.auth.principal import current
from app.extapi import media
from app.extvideo import ens_auth, services
from app.extvideo.models import ExtVideoCollection, ExtVideoItem, ItemStatus
from app.field import hooks as va_hooks
from app.field.models import FieldHookJob
from app.extvideo.schemas import (
    ClaimIn, ClaimOut, CollectionDetail, CollectionPage, CollectionSummary, CompleteIn, DeletedIn, DeletionOut, FailIn,
    FailOut, ItemOut, LinkOut, ProgressIn, StatusOut, VaJobOut, VaMeetingIn, VaRequestIn, VaStatusOut,
)
from app.nodes.models import MediaNode
from app.runtime import service as rt
from settings.settings import settings
from utilities.common import utcnow

router = APIRouter(prefix="/api/v1/extvideo", tags=["External videos"])
internal_router = APIRouter(prefix="/internal/v1/extvideo", tags=["Internal: External videos"])

ACTIVE = (ItemStatus.PENDING, ItemStatus.DOWNLOADING, ItemStatus.RECEIVING)
HIDDEN = (ItemStatus.DELETED,)
# a meeting is listed while at least one of its files is not on its way out (a user delete hides it at once)
LISTED = (ItemStatus.PENDING, ItemStatus.DOWNLOADING, ItemStatus.RECEIVING, ItemStatus.COMPLETED, ItemStatus.ERROR)


def _time(value: str | None, field: str) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(422, f"{field} must be an ISO 8601 time") from None
    if dt.tzinfo is None:
        raise HTTPException(422, f"{field} needs a time zone")
    return dt


def _summary(c: ExtVideoCollection, items: list[ExtVideoItem]) -> dict:
    shown = [i for i in items if i.status not in HIDDEN]
    return {
        "id": c.id, "source": c.source, "source_system": c.source_system, "external_ref": c.external_ref,
        "title": c.title, "started_at": c.started_at, "ended_at": c.ended_at, "created_at": c.created_at,
        "participant_count": len(c.participants) if isinstance(c.participants, list) else 0,
        "items_total": len(shown), "items_ready": sum(i.status == ItemStatus.COMPLETED for i in shown),
        "items_failed": sum(i.status == ItemStatus.ERROR for i in shown),
        "items_active": sum(i.status in ACTIVE for i in shown),
        "total_bytes": sum(i.size_bytes for i in shown if i.status == ItemStatus.COMPLETED),
    }


def _item(i: ExtVideoItem, nodes: dict[int, str]) -> ItemOut:
    person = i.participant if isinstance(i.participant, dict) else {}
    return ItemOut(
        id=i.id, original_filename=i.original_filename, scope=i.scope,
        participant_name=person.get("display_name") or person.get("username"),
        participant_identity=person.get("identity"), status=i.status.value, content_type=i.content_type,
        size_bytes=i.size_bytes, size_expected=i.size_expected, received_bytes=i.received_bytes,
        duration_seconds=i.duration_seconds, attempts=i.attempts, last_error=i.last_error, node_id=i.node_id,
        node_name=nodes.get(i.node_id) if i.node_id else None, created_at=i.created_at, completed_at=i.completed_at,
        expires_at=i.expires_at)


async def _collection(collection_id: int) -> ExtVideoCollection:
    c = await ExtVideoCollection.get_or_none(id=collection_id)
    if c is None:
        raise HTTPException(404, "Collection not found")
    return c


async def _get_item(item_id: str) -> ExtVideoItem:
    item = await ExtVideoItem.get_or_none(id=item_id)
    if item is None or item.status == ItemStatus.DELETED:
        raise HTTPException(404, "External video not found")
    return item


# ---------------------------------------------------------------- users

@router.get("/status", response_model=StatusOut, summary="Module switch, ENS key, storing nodes, counts")
async def status():
    counts = {s.value: 0 for s in ItemStatus}
    stored = 0
    rows = await ExtVideoItem.annotate(n=Count("id"), total=Sum("size_bytes")).group_by("status") \
        .values("status", "n", "total")
    for row in rows:
        status_value = getattr(row["status"], "value", row["status"])
        counts[str(status_value)] = int(row["n"] or 0)
        if status_value == ItemStatus.COMPLETED.value:
            stored = int(row["total"] or 0)
    return StatusOut(enabled=rt.on("EXTVIDEO_ENABLED"), ens_key_set=bool(ens_auth.secrets()),
                     ens_key_fingerprint=ens_auth.fingerprint(), ens_origins=rt.ens_origins(),
                     ttl_days=settings.EXTVIDEO_TTL_DAYS, fixed_node_id=settings.EXTVIDEO_NODE_ID,
                     nodes=await services.storage_nodes(), counts=counts, stored_bytes=stored)


@router.get("/collections", response_model=CollectionPage, summary="Meetings (collections), newest first")
async def list_collections(q: str | None = None, source_system: str | None = None,
                           state: str | None = Query(None, pattern="^(ready|failed|active)$"),
                           start: str | None = None, end: str | None = None,
                           limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    def having(*statuses):  # meetings with a file in one of these states (a join would count files, not meetings)
        return Subquery(ExtVideoItem.filter(status__in=statuses).values("collection_id"))

    query = ExtVideoCollection.filter(id__in=having(*LISTED))
    if q and q.strip():
        text = q.strip()
        query = query.filter(Q(title__icontains=text) | Q(external_ref__icontains=text) |
                             Q(description__icontains=text))
    if source_system:
        query = query.filter(source_system=source_system)
    if (t := _time(start, "start")) is not None:
        query = query.filter(created_at__gte=t)
    if (t := _time(end, "end")) is not None:
        query = query.filter(created_at__lt=t)
    if state == "ready":
        query = query.filter(id__in=having(ItemStatus.COMPLETED))
    elif state == "failed":
        query = query.filter(id__in=having(ItemStatus.ERROR))
    elif state == "active":
        query = query.filter(id__in=having(*ACTIVE))
    total = await query.count()
    page = await query.order_by("-created_at").offset(offset).limit(limit)
    items: dict[int, list[ExtVideoItem]] = {c.id: [] for c in page}
    for i in await ExtVideoItem.filter(collection_id__in=list(items)):
        items[i.collection_id].append(i)  # type: ignore[attr-defined]
    return CollectionPage(total=total, items=[CollectionSummary(**_summary(c, items[c.id])) for c in page])


@router.get("/collections/{collection_id}", response_model=CollectionDetail, summary="One meeting with its files")
async def get_collection(collection_id: int):
    c = await _collection(collection_id)
    items = services.sort_items(await ExtVideoItem.filter(collection_id=c.id).exclude(status=ItemStatus.DELETED))
    nodes = {n.id: n.name for n in await MediaNode.filter(id__in={i.node_id for i in items if i.node_id})}
    return CollectionDetail(**_summary(c, items), description=c.description, status=c.status, reason=c.reason,
                            handoff_type=c.handoff_type, alert=c.alert if isinstance(c.alert, dict) else {},
                            created_by=c.created_by if isinstance(c.created_by, dict) else {},
                            participants=[p for p in (c.participants or []) if isinstance(p, dict)],
                            files=[_item(i, nodes) for i in items])


@router.delete("/collections/{collection_id}", status_code=204, summary="Delete every file of a meeting")
async def delete_collection(collection_id: int):
    c = await _collection(collection_id)
    items = await ExtVideoItem.filter(collection_id=c.id)
    if not items:  # nothing was ever stored: the row itself can go
        await c.delete()
        return
    for item in items:
        await services.delete_item(item)


@router.get("/items/{item_id}/link", response_model=LinkOut, summary="Signed play / download address on the node")
async def item_link(item_id: str, download: bool = False, access: str = Query("lan", pattern="^(lan|public)$")):
    item = await _get_item(item_id)
    if item.status != ItemStatus.COMPLETED or not item.node_id:
        raise HTTPException(409, "This file is not stored yet")
    node = await MediaNode.get_or_none(id=item.node_id)
    if node is None:
        raise HTTPException(409, "The node that stores this file is gone")
    ttl = settings.EXTVIDEO_LINK_TTL_SECONDS
    token = media.internal_token(current(), "xv", "*", ttl=ttl, x=item.id)
    url = f"{node.api_url_for(access).rstrip('/')}/api/v1/extvideo/{item.id}/file"
    if download:
        url += "?download=1"
    return LinkOut(url=media.with_token(url, token), expires_at=utcnow() + timedelta(seconds=ttl) if token else None)


@router.post("/items/{item_id}/retry", response_model=ItemOut, summary="Try a failed download again")
async def retry_item(item_id: str):
    await services.retry_item(await _get_item(item_id))
    return _item(await _get_item(item_id), {})


@router.delete("/items/{item_id}", status_code=204, summary="Delete one file")
async def delete_item(item_id: str):
    await services.delete_item(await _get_item(item_id))


# ---------------------------------------------------------------- Video Analytics (57_ENS_VA_ANALYTICS_PLAN.md)


def _va_on() -> bool:
    return bool(rt.on("VA_ENABLED") and rt.value("VA_BASE_URL"))


def _va_job(job, names: dict[str, str]) -> VaJobOut:
    v = va_hooks.job_view(job)
    return VaJobOut(id=job.id, item_id=job.item_id, filename=names.get(job.item_id or ""), process_id=job.process_id,
                    modes=job.modes or [], status=v["status"], remote_status=v["remote_status"],
                    detections=job.detections, last_error=job.last_error, created_at=job.created_at,
                    finished_at=job.finished_at, created_by=job.created_by)


async def _va_send(items: list[ExtVideoItem], body: VaRequestIn) -> list[VaJobOut]:
    if not _va_on():
        raise HTTPException(409, "Video Analytics is not enabled (Settings -> Integrations)")
    overrides = body.model_dump(exclude={"modes", "rerun", "item_ids"}, exclude_none=True)
    who = current().username[:128]
    jobs = [await va_hooks.request_analysis(i, "operator", modes=body.modes, overrides=overrides, rerun=body.rerun,
                                            created_by=who) for i in items]
    return [_va_job(j, {i.id: i.original_filename for i in items}) for j in jobs]


def main_recording(items: list[ExtVideoItem]) -> ExtVideoItem | None:
    """The file sent by default: the room composite (it already holds every participant), else the longest file.
    Sending every track would analyse the same scene several times (duplicate plate alerts on VA)."""
    stored = [i for i in items if i.status == ItemStatus.COMPLETED]
    composite = [i for i in stored if i.scope == "room_composite"]
    pool = composite or stored
    return max(pool, key=lambda i: (i.duration_seconds or 0, i.size_bytes or 0)) if pool else None


@router.post("/items/{item_id}/analytics", response_model=VaJobOut, summary="Send one stored file to Video Analytics")
async def item_analytics(item_id: str, body: VaRequestIn):
    item = await _get_item(item_id)
    if item.status != ItemStatus.COMPLETED:
        raise HTTPException(409, "This file is not stored yet")
    return (await _va_send([item], body))[0]


@router.post("/collections/{collection_id}/analytics", response_model=list[VaJobOut],
             summary="Send a meeting's recordings to Video Analytics (default: the main recording only)")
async def collection_analytics(collection_id: int, body: VaMeetingIn):
    c = await _collection(collection_id)
    items = await ExtVideoItem.filter(collection_id=c.id).exclude(status=ItemStatus.DELETED)
    if body.item_ids:
        wanted = set(body.item_ids)
        chosen = [i for i in items if i.id in wanted]
        if len(chosen) != len(wanted):
            raise HTTPException(404, "A chosen file is not part of this meeting")
        if any(i.status != ItemStatus.COMPLETED for i in chosen):
            raise HTTPException(409, "A chosen file is not stored yet")
    else:
        main = main_recording(items)
        if main is None:
            raise HTTPException(409, "No stored recording in this meeting yet")
        chosen = [main]
    return await _va_send(chosen, body)


@router.get("/collections/{collection_id}/analytics", response_model=VaStatusOut,
            summary="Video Analytics jobs of a meeting's files, newest first")
async def collection_analytics_jobs(collection_id: int):
    c = await _collection(collection_id)
    items = await ExtVideoItem.filter(collection_id=c.id)
    names = {i.id: i.original_filename for i in items}
    jobs = await FieldHookJob.filter(kind="va", item_id__in=list(names)).order_by("-created_at")
    return VaStatusOut(enabled=_va_on(), jobs=[_va_job(j, names) for j in jobs])


async def _ens_job(job_id: int) -> FieldHookJob:
    job = await FieldHookJob.get_or_none(id=job_id, kind="va")
    if job is None or not job.item_id or not await ExtVideoItem.filter(
            id=job.item_id, collection__source="ens").exists():
        raise HTTPException(404, "Job not found")
    return job


@router.post("/analytics/{job_id}/retry", response_model=VaJobOut, summary="Send a failed / stopped job again")
async def retry_analytics(job_id: int):
    return _va_job(await va_hooks.retry_job(await _ens_job(job_id)), {})


@router.post("/analytics/{job_id}/stop", response_model=VaJobOut, summary="Stop following a job (VA has no cancel)")
async def stop_analytics(job_id: int):
    return _va_job(await va_hooks.stop_va(await _ens_job(job_id)), {})


# ---------------------------------------------------------------- media nodes

@internal_router.post("/claim", response_model=ClaimOut | None)
async def claim(body: ClaimIn):
    if not await MediaNode.exists(id=body.node_id):
        raise HTTPException(404, "Node not found")
    return await services.claim(body.node_id, body.free_bytes)


@internal_router.post("/{item_id}/progress", status_code=204)
async def progress(item_id: str, body: ProgressIn):
    await services.progress(item_id, body.node_id, body.received_bytes)


@internal_router.post("/{item_id}/complete", status_code=204)
async def complete(item_id: str, body: CompleteIn):
    await services.complete(item_id, body.node_id, body.relpath, body.size_bytes, body.sha256, body.duration_seconds,
                            body.content_type)


@internal_router.post("/{item_id}/fail", response_model=FailOut)
async def fail(item_id: str, body: FailIn):
    return FailOut(status=await services.fail(item_id, body.node_id, body.message, body.retryable))


@internal_router.get("/deletions", response_model=list[DeletionOut])
async def deletions(node_id: int):
    return await services.deletions(node_id)


@internal_router.post("/{item_id}/deleted", status_code=204)
async def deleted(item_id: str, body: DeletedIn):
    await services.deleted(item_id, body.node_id)
