"""Field Streams outbound work: GIS registration and Video Analytics jobs, one queue with retry
(docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md §5, §7).

Every analytics trigger (report flag on upload, finalize_submission, operator button, native API, the Satark
server's own call) goes through request_analysis(): one job per process_id, a repeat returns the same job.
hook_tick() sends due jobs with a lease (two central workers never send the same one), backs off 30 s .. 1 h, and
polls VA until its job is final. The signed clip link VA fetches is made fresh for every send and never stored.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from fastapi import HTTPException
from tortoise.expressions import Q

from app.extapi import media
from app.extapi.models import ApiClient
from app.extvideo.models import ExtVideoCollection, ExtVideoItem, ItemStatus
from app.field import services
from app.field.models import FieldBroadcast, FieldHookJob, FieldReport, HookStatus
from app.nodes.models import MediaNode
from app.runtime import service as rt
from settings.settings import settings
from utilities.common import utcnow

logger = logging.getLogger("central.field.hooks")

BACKOFF = (30, 120, 600, 1800, 3600)
LEASE_SECONDS = 120
VA_TERMINAL = {"done": HookStatus.DONE, "failed": HookStatus.FAILED, "expired": HookStatus.FAILED}
MODE_ALIASES = {"face": "frs", "frs": "frs", "anpr": "anpr", "crowd": "crowd", "abandoned": "abandoned"}


class HookError(Exception):
    def __init__(self, message: str, retry: bool = True):
        super().__init__(message)
        self.retry = retry


def _backoff(attempts: int) -> int:
    return BACKOFF[min(max(attempts - 1, 0), len(BACKOFF) - 1)]


# ---------------------------------------------------------------- GIS (10_GIS_STUDY.md §3)

async def enqueue_gis(b: FieldBroadcast, report: FieldReport, client: ApiClient | None) -> FieldHookJob:
    """Frigate's body exactly (mobile_stream_submissions._register_gis_camera); upsert on (source, process_id)."""
    district = report.district or report.district_name
    raw = report.body or {}
    payload = {
        "process_id": b.camera_name,
        "pole_location": b.username or report.landmark or report.location_text or b.camera_name,
        "component_type": "Mobile Camera", "source": settings.FIELD_GIS_SOURCE,
        "device_type": (services.options(client).get("generated_by") or "SATARK").upper(),
        "latitude": report.latitude, "longitude": report.longitude,
        "landmark": report.landmark or report.location_text, "district": district, "region": district,
        "captured_at": int(report.start_time) if report.start_time else int(time.time()),
    }
    if raw.get("pole_location"):
        payload["pole_location"] = str(raw["pole_location"])[:255]
    job = await FieldHookJob.filter(kind="gis", broadcast_id=b.id).first()
    if job is None:
        job = await FieldHookJob.create(kind="gis", broadcast_id=b.id, process_id=b.camera_name, trigger="report",
                                        payload=payload, next_try_at=utcnow())
    else:  # a second report re-registers with the new values
        await job.update_from_dict({"payload": payload, "process_id": b.camera_name, "status": HookStatus.PENDING,
                                    "attempts": 0, "next_try_at": utcnow(), "last_error": None}).save()
    return job


async def _send_gis(job: FieldHookJob) -> None:
    if not rt.on("GIS_ENABLED") or not rt.value("GIS_BASE_URL"):
        raise HookError("GIS is not enabled on this server", retry=False)
    headers = {"Content-Type": "application/json"}
    if settings.GIS_API_KEY:
        headers["X-API-Key"] = settings.GIS_API_KEY
    url = f"{str(rt.value('GIS_BASE_URL')).rstrip('/')}/api/v1/cameras"
    try:
        async with httpx.AsyncClient(timeout=float(rt.value("GIS_TIMEOUT_SECONDS")), follow_redirects=False) as http:
            r = await http.post(url, json=job.payload, headers=headers)
    except httpx.HTTPError as exc:
        raise HookError(f"GIS not reachable ({type(exc).__name__})") from None
    if r.status_code >= 300:
        raise HookError(f"GIS answered HTTP {r.status_code}", retry=r.status_code >= 500 or r.status_code in (408, 429))
    job.status, job.finished_at = HookStatus.DONE, utcnow()
    try:
        job.remote_status = r.json() if isinstance(r.json(), dict) else None
    except ValueError:
        job.remote_status = None


# ---------------------------------------------------------------- Video Analytics (§7)

class _VaToken:
    value: str | None = None
    expires: float = 0.0


_va_token = _VaToken()


def _va_password() -> str:
    if settings.VA_PASSWORD:
        return settings.VA_PASSWORD
    if settings.VA_PASSWORD_FILE:
        try:
            return Path(settings.VA_PASSWORD_FILE).read_text(encoding="utf-8").strip()
        except OSError:
            return ""
    return ""


async def _va_login(http: httpx.AsyncClient, force: bool = False) -> str | None:
    if not rt.value("VA_AUTH_URL") or not settings.VA_USERNAME:
        return None
    if not force and _va_token.value and time.time() < _va_token.expires - 60:
        return _va_token.value
    try:
        r = await http.post(f"{str(rt.value('VA_AUTH_URL')).rstrip('/')}/login/", json={
            "username": settings.VA_USERNAME, "password": _va_password(), "app_key": settings.VA_APP_KEY})
    except httpx.HTTPError as exc:
        raise HookError(f"VA login not reachable ({type(exc).__name__})") from None
    if r.status_code >= 300:  # the body may quote the credentials: never logged
        raise HookError(f"VA login refused (HTTP {r.status_code})", retry=r.status_code >= 500)
    try:
        data = r.json()
        token, expires_in = data.get("access_token"), int(data.get("expires_in") or 0)
    except (ValueError, TypeError, AttributeError):
        token, expires_in = None, 0
    if not token or expires_in <= 0:
        raise HookError("VA login gave no usable token")
    _va_token.value, _va_token.expires = token, time.time() + expires_in
    return token


async def _va_call(method: str, path: str, json: dict | None = None) -> dict:
    if not rt.on("VA_ENABLED") or not rt.value("VA_BASE_URL"):
        raise HookError("Video analytics is not enabled on this server", retry=False)
    url = f"{str(rt.value('VA_BASE_URL')).rstrip('/')}{path}"
    async with httpx.AsyncClient(timeout=settings.VA_TIMEOUT_SECONDS, follow_redirects=False) as http:
        token = await _va_login(http)
        for attempt in range(2):
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            try:
                r = await http.request(method, url, json=json, headers=headers)
            except httpx.HTTPError as exc:
                raise HookError(f"Video analytics not reachable ({type(exc).__name__})") from None
            if r.status_code == 401 and token and attempt == 0:
                token = await _va_login(http, force=True)
                continue
            break
    if r.status_code >= 300:
        raise HookError(f"Video analytics rejected the request, HTTP {r.status_code}",
                        retry=r.status_code >= 500 or r.status_code in (408, 429))
    try:
        data = r.json()
    except ValueError:
        raise HookError("Video analytics answered something unreadable") from None
    return data if isinstance(data, dict) else {}


async def clip_link(item: ExtVideoItem, access: str | None = None, ttl: int | None = None) -> str | None:
    """Signed node address of a stored clip (VA and the Satark server fetch it over http(s))."""
    if item.status != ItemStatus.COMPLETED or not item.node_id:
        return None
    node = await MediaNode.get_or_none(id=item.node_id)
    if node is None:
        return None
    access = access or rt.value("VA_LINK_ACCESS")
    token = media.make("field:va", "xv", "*", ttl or settings.FIELD_VA_LINK_TTL, x=item.id)[0]
    return media.with_token(f"{node.api_url_for(access).rstrip('/')}/api/v1/extvideo/{item.id}/file", token)


def normalize_modes(modes, client: ApiClient | None = None) -> list[str]:
    out = [MODE_ALIASES[m] for m in (str(x).lower() for x in (modes or [])) if m in MODE_ALIASES]
    return list(dict.fromkeys(out)) or list(services.options(client).get("va_modes") or ["anpr"])


async def _context(item: ExtVideoItem) -> tuple[FieldBroadcast | None, FieldReport | None, ApiClient | None]:
    b = await FieldBroadcast.filter(collection_id=item.collection_id).first()
    report = await FieldReport.get_or_none(broadcast_id=b.id) if b else None
    client = await ApiClient.get_or_none(id=b.client_id) if b and b.client_id else None
    return b, report, client


def district_fields(district, name) -> dict:
    """VA's district is the numeric district id; the Satark app's District box is free text (VA 422 on "delhi").
    A number goes in district, text goes in district_name (VA looks the name up itself, like ESSI-VMS)."""
    d, n = str(district or "").strip(), str(name or "").strip()
    out: dict = {}
    if d.isdigit():
        out["district"] = int(d)
    elif d and not n:
        n = d
    if n:
        out["district_name"] = n[:128]
    return out


# ---------------------------------------------------------------- ENS meeting recordings (plan 57)

VA_GENERATED_BY = ("SATARK", "ERSS", "EXTERNAL")
VA_BACKFILL_TYPES = ("match", "blacklist")


def _slug(text: str, limit: int) -> str:
    import re

    return re.sub(r"[^a-z0-9_-]+", "-", str(text or "").lower()).strip("-_")[:limit]


def _first(*values):
    return next((v for v in values if v not in (None, "")), None)


def _epoch(value) -> float | None:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, datetime):
        return value.timestamp()
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def ens_alert_id(col: ExtVideoCollection) -> str | None:
    alert = col.alert if isinstance(col.alert, dict) else {}
    meta = col.metadata if isinstance(col.metadata, dict) else {}
    card = meta.get("alert_card") if isinstance(meta.get("alert_card"), dict) else {}
    value = _first(meta.get("anpr_alert_id"), card.get("alert_id"), alert.get("anpr_alert_id"), alert.get("alert_id"),
                   alert.get("id"))
    return _slug(str(value), 40) if value is not None else None


def ens_process_id(item: ExtVideoItem, col: ExtVideoCollection) -> str:
    """meeting_<alert id>_<hex8> (or meeting_<room slug>_<hex8>): VA uses it as the camera id of every detection."""
    hex8 = item.id.removeprefix("ev_")[:8]
    key = ens_alert_id(col) or _slug(col.external_ref, 48) or "ens"
    return f"meeting_{key}_{hex8}"[:128]


def _ens_intent(item: ExtVideoItem, col: ExtVideoCollection, wanted: list[str], o: dict) -> dict:
    alert = col.alert if isinstance(col.alert, dict) else {}
    meta = col.metadata if isinstance(col.metadata, dict) else {}
    place = {**meta, **alert}
    start = _first(o.get("start_time"), _epoch(col.started_at), _epoch(meta.get("start_time")),
                   _epoch(meta.get("capture_start_time")), _epoch(item.created_at), time.time())
    alert_id = ens_alert_id(col)
    details = "; ".join(x for x in (f"ENS room {col.external_ref}", f"meeting {col.title}" if col.title else "",
                                     f"alert {alert_id}" if alert_id else "", item.original_filename) if x)
    generated = str(o.get("generated_by") or "SATARK").upper()
    return {
        "start_time": start, "modes": wanted, "process_id": str(o.get("process_id") or ens_process_id(item, col))[:128],
        **district_fields(_first(o.get("district"), place.get("district")),
                          _first(o.get("district_name"), place.get("district_name"))),
        "latitude": _first(o.get("latitude"), place.get("latitude"), place.get("lat")),
        "longitude": _first(o.get("longitude"), place.get("longitude"), place.get("lon"), place.get("lng")),
        "landmark": _first(o.get("landmark"), place.get("landmark"), place.get("location_text"), place.get("location")),
        "details": str(o.get("details") or details)[:2000],
        "generated_by": generated if generated in VA_GENERATED_BY else "SATARK",
        # never blacklist by default: it would add every plate of the meeting to VA's live watchlist
        "backfill_type": o.get("backfill_type") if o.get("backfill_type") in VA_BACKFILL_TYPES else "match",
    }


async def retain_for_va(item: ExtVideoItem) -> None:
    """Evidence: a file sent to VA stays at least EXTVIDEO_VA_RETAIN_DAYS (the normal clean-up uses expires_at)."""
    keep = utcnow() + timedelta(days=settings.EXTVIDEO_VA_RETAIN_DAYS)
    if item.expires_at is not None and item.expires_at < keep:
        await ExtVideoItem.filter(id=item.id).update(expires_at=keep)


async def request_analysis(item: ExtVideoItem, trigger: str, modes=None, overrides: dict | None = None,
                           rerun: bool = False, created_by: str | None = None) -> FieldHookJob:
    """The one entry for every trigger. Same process_id + same intent = the existing job (no double analysis);
    another intent on a used process_id = 409; rerun = a new pass as <process_id>-r2, -r3 ..."""
    if item.status != ItemStatus.COMPLETED:
        raise HTTPException(409, "The clip is not stored yet")
    col = await ExtVideoCollection.get_or_none(id=item.collection_id)
    if col is not None and col.source == "ens":
        return await _queue(item, _ens_intent(item, col, normalize_modes(modes), overrides or {}), trigger, rerun,
                            created_by, broadcast_id=None)
    b, report, client = await _context(item)
    overrides = overrides or {}
    raw = (report.body if report else None) or {}
    process_id = str(overrides.get("process_id") or (b.camera_name if b else None) or item.id)[:128]
    wanted = normalize_modes(modes if modes is not None else (report.analytics_types if report else None), client)
    start = overrides.get("start_time") or (report.start_time if report else None) or (
        item.created_at.timestamp() if item.created_at else time.time())
    intent = {
        "start_time": start, "modes": wanted, "process_id": process_id,
        **district_fields(overrides.get("district") or (report.district if report else None),
                          overrides.get("district_name") or (report.district_name if report else None)),
        "latitude": overrides.get("latitude") if overrides.get("latitude") is not None else (report.latitude if report else None),
        "longitude": overrides.get("longitude") if overrides.get("longitude") is not None else (report.longitude if report else None),
        "landmark": overrides.get("landmark") or (report.landmark if report else None) or (report.location_text if report else None),
        "details": overrides.get("details") or (report.notes if report else None) or (report.purpose if report else None)
        or f"Field clip {item.original_filename}",
        "generated_by": str(overrides.get("generated_by") or services.options(client).get("generated_by") or "SATARK")[:32],
        "backfill_type": overrides.get("backfill_type") or rt.value("VA_BACKFILL_TYPE"),
    }
    if raw.get("blacklisted_vehicle_number") and "anpr" in wanted:
        intent["details"] = f"{intent['details']} (watch: {raw['blacklisted_vehicle_number']})"[:2000]
    if not services.options(client).get("va") and b is not None and client is not None and trigger == "report_flag":
        raise HTTPException(409, "Video analytics is off for this client")
    return await _queue(item, intent, trigger, rerun, created_by, broadcast_id=b.id if b else None)


async def _queue(item: ExtVideoItem, intent: dict, trigger: str, rerun: bool, created_by: str | None,
                 broadcast_id: int | None) -> FieldHookJob:
    intent = {k: v for k, v in intent.items() if v is not None}
    process_id, wanted = intent["process_id"], intent["modes"]
    existing = await FieldHookJob.filter(kind="va", process_id=process_id).order_by("-created_at").first()
    if existing is not None:
        if existing.item_id != item.id:
            raise HTTPException(409, "process_id is already used")
        if not rerun and existing.status not in (HookStatus.FAILED, HookStatus.CANCELLED):
            return existing
        if not rerun and existing.status == HookStatus.FAILED:  # a repeat of a failed one: send it again
            await existing.update_from_dict({"status": HookStatus.PENDING, "attempts": 0, "next_try_at": utcnow(),
                                             "last_error": None, "payload": intent, "modes": wanted}).save()
            return await _unless_va_off(existing)
        n = await FieldHookJob.filter(kind="va", item_id=item.id).count() + 1
        import re

        process_id = intent["process_id"] = f"{re.sub(r'-r[0-9]+$', '', process_id)}-r{n}"[:140]
    if process_id.startswith("meeting_"):
        await retain_for_va(item)
    job = await FieldHookJob.create(kind="va", broadcast_id=broadcast_id, item_id=item.id,
                                    process_id=process_id, trigger=trigger, modes=wanted, payload=intent,
                                    next_try_at=utcnow(), created_by=created_by)
    logger.info("VA job %s queued (%s, %s)", process_id, trigger, ",".join(wanted))
    return await _unless_va_off(job)


async def _unless_va_off(job: FieldHookJob) -> FieldHookJob:
    """VA off on this server: the job is kept (failed) so the Satark server can still read the clip address."""
    if not rt.on("VA_ENABLED") or not rt.value("VA_BASE_URL"):
        job.status, job.last_error = HookStatus.FAILED, "Video analytics is not enabled on this server"
        await job.save(update_fields=["status", "last_error", "updated_at"])
    return job


async def _send_va(job: FieldHookJob) -> None:
    item = await ExtVideoItem.get_or_none(id=job.item_id) if job.item_id else None
    if item is None or item.status != ItemStatus.COMPLETED:
        raise HookError("The clip is no longer stored", retry=False)
    if job.remote_id or job.status == HookStatus.RUNNING:
        return await _poll_va(job)
    ens = str(job.process_id or "").startswith("meeting_")
    link = await clip_link(item, ttl=settings.EXTVIDEO_VA_LINK_TTL if ens else None)
    if link is None:
        raise HookError("No address for the clip", retry=False)
    data = await _va_call("POST", "/api/anpr/external-backfill", {"rtsp_url": link, **job.payload})
    remote = next((data.get(k) for k in ("job_id", "id", "legacy_id") if data.get(k) is not None), None)
    job.remote_id = str(remote) if remote is not None else None
    job.remote_status = _without_secrets(data)
    job.status = HookStatus.RUNNING
    job.next_try_at = utcnow() + timedelta(seconds=int(rt.value("VA_POLL_SECONDS")))


async def _poll_va(job: FieldHookJob) -> None:
    data = await _va_call("GET", f"/api/anpr/external-backfill/{job.process_id}")
    job.remote_status = _without_secrets(data)
    remote = str(data.get("status") or "")
    if isinstance(data.get("detections"), int):
        job.detections = data["detections"]
    if remote in VA_TERMINAL:
        job.status, job.finished_at = VA_TERMINAL[remote], utcnow()
        if job.status == HookStatus.FAILED:
            job.last_error = str(data.get("error_message") or data.get("error") or f"VA job {remote}")[:255]
    else:
        job.status = HookStatus.RUNNING
        job.next_try_at = utcnow() + timedelta(seconds=int(rt.value("VA_POLL_SECONDS")))


def _without_secrets(data: dict) -> dict:
    return {k: v for k, v in data.items() if k not in ("rtsp_url", "access_token", "token", "password")}


async def stop_va(job: FieldHookJob) -> FieldHookJob:
    if job.kind != "va":
        raise HTTPException(409, "Only analytics jobs can be stopped")
    if job.status in (HookStatus.DONE, HookStatus.FAILED, HookStatus.CANCELLED):
        return job
    if job.remote_id or job.status == HookStatus.RUNNING:
        try:
            await _va_call("POST", f"/api/anpr/external-backfill/{job.process_id}/stop")
        except HookError as exc:
            raise HTTPException(502, str(exc)) from None
    job.status, job.finished_at, job.lease_until = HookStatus.CANCELLED, utcnow(), None
    await job.save()
    return job


async def retry_job(job: FieldHookJob) -> FieldHookJob:
    if job.status not in (HookStatus.FAILED, HookStatus.CANCELLED):
        raise HTTPException(409, "Only a failed or stopped job can be retried")
    await job.update_from_dict({"status": HookStatus.PENDING, "attempts": 0, "next_try_at": utcnow(),
                                "last_error": None, "remote_id": None, "lease_until": None}).save()
    return job


# ---------------------------------------------------------------- worker

async def hook_tick() -> None:
    if not rt.on("FIELD_ENABLED") and not rt.on("VA_ENABLED"):  # ENS recordings use the queue without Field Streams
        return
    now = utcnow()
    await FieldHookJob.filter(status=HookStatus.SENDING, lease_until__lt=now).update(status=HookStatus.PENDING,
                                                                                    lease_until=None)
    due = await FieldHookJob.filter(status__in=(HookStatus.PENDING, HookStatus.RUNNING)).filter(
        Q(next_try_at__isnull=True) | Q(next_try_at__lte=now)).order_by("next_try_at").limit(20)
    for job in due:
        was = job.status
        took = await FieldHookJob.filter(id=job.id, status=was).update(
            status=HookStatus.SENDING, lease_until=now + timedelta(seconds=LEASE_SECONDS))
        if not took:
            continue
        job.status = was
        await _run(job)


async def _run(job: FieldHookJob) -> None:
    polling = job.status == HookStatus.RUNNING
    try:
        if job.kind == "gis":
            await _send_gis(job)
        else:
            await _send_va(job)
        job.last_error = None if job.status != HookStatus.FAILED else job.last_error
    except HookError as exc:
        if not polling:
            job.attempts += 1
        job.last_error = str(exc)[:255]
        if exc.retry and job.attempts < settings.FIELD_HOOK_MAX_ATTEMPTS:
            job.status = HookStatus.RUNNING if polling else HookStatus.PENDING
            job.next_try_at = utcnow() + timedelta(seconds=_backoff(max(job.attempts, 1)))
        else:
            job.status, job.finished_at = HookStatus.FAILED, utcnow()
        logger.warning("%s job %s: %s (try %d) -> %s", job.kind.upper(), job.process_id, exc, job.attempts,
                       job.status.value)
    except Exception:  # never let one job stop the loop
        logger.exception("%s job %s crashed", job.kind, job.process_id)
        job.status, job.next_try_at = HookStatus.PENDING, utcnow() + timedelta(seconds=300)
    job.lease_until = None
    await job.save()


# ---------------------------------------------------------------- views

def job_view(job: FieldHookJob) -> dict:
    return {"id": job.id, "kind": job.kind, "process_id": job.process_id, "trigger": job.trigger, "modes": job.modes,
            "status": job.status.value, "attempts": job.attempts, "last_error": job.last_error,
            "remote_id": job.remote_id, "remote_status": (job.remote_status or {}).get("status")
            if isinstance(job.remote_status, dict) else None, "detections": job.detections,
            "next_try_at": job.next_try_at, "created_at": job.created_at, "finished_at": job.finished_at,
            "created_by": job.created_by}


def frigate_status(job: FieldHookJob) -> str:
    """The reference VMS's job status words: submitted / running / done / failed / expired / stopped."""
    remote = (job.remote_status or {}).get("status") if isinstance(job.remote_status, dict) else None
    if job.status in (HookStatus.PENDING, HookStatus.SENDING):
        return "pending"
    if job.status == HookStatus.CANCELLED:
        return "stopped"
    if job.status == HookStatus.FAILED:
        return "failed" if remote not in ("expired",) else "expired"
    if job.status == HookStatus.DONE:
        return "done"
    return str(remote or "submitted")


async def frigate_job(job: FieldHookJob) -> dict:
    """GET /api/external_video_analytics/{process_id}: Frigate's serialize_analytics_job shape, plus a fresh
    signed clip address in rtsp_url (the Satark server submits to VA itself when finalize failed)."""
    item = await ExtVideoItem.get_or_none(id=job.item_id) if job.item_id else None
    p = job.payload or {}
    link = await clip_link(item) if item else None
    download = media.with_token(link, "1", name="download") if link else None
    return {
        "success": True, "video_id": job.item_id, "process_id": job.process_id, "camera_name": job.process_id,
        "status": frigate_status(job), "detections": job.detections, "va_job_id": job.remote_id,
        "modes": job.modes, "backfill_type": p.get("backfill_type"), "start_time": p.get("start_time"),
        "generated_by": p.get("generated_by"), "district": p.get("district"),
        "district_name": p.get("district_name"), "latitude": p.get("latitude"), "longitude": p.get("longitude"),
        "landmark": p.get("landmark"), "details": p.get("details"), "error_message": job.last_error,
        "status_url": f"/api/external_video_analytics/{job.process_id}", "rtsp_url": link,
        "source": {"type": "external_video", "video_id": job.item_id, "process_id": job.process_id,
                   "va_job_id": job.remote_id, "source_available": link is not None, "manifest_url": None,
                   "play_url": link, "download_url": download, "hls_url": None,
                   "evidence_retained_until": item.expires_at.isoformat() if item and item.expires_at else None},
    }


def due_soon(now: datetime) -> Q:
    return Q(next_try_at__isnull=True) | Q(next_try_at__lte=now)
