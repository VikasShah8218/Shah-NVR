"""Field Streams on the media node (docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md §6).

Clip uploads land here, never on central: PUT /api/v1/field/uploads/{fu}?t=... appends a chunk (Content-Range or
?offset=, else at the end), POST .../complete checks the size, moves the file into the External Video Store folder
and finishes it in the background (probe, faststart, MKV -> MP4; app/extvideo/service.finish), then reports to
central. The signed "fu" token names the upload, its external video id, total size, file name and date folder, so
this node needs no lookup. MEDIA_AUTH off: the token is read without checking its signature (open install).

POST /api/v1/field/sync: central asks for the assignments now (a new broadcast's path), instead of within 5 s.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request

from app.extvideo import service as store
from app.mediaauth import service as mediaauth
from app.mediaauth import tokens
from app.nodeauth import service as nodeauth
from app.node.utils import CentralError, central, runtime
from settings.settings import settings

logger = logging.getLogger("node.field")

router = APIRouter(prefix="/api/v1/field", tags=["Field Streams"])

UPLOAD_RE = re.compile(r"^fu_[0-9a-f]{24}$")
RANGE_RE = re.compile(r"^bytes (\d+)-(\d+)/(\d+|\*)$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_locks: dict[str, asyncio.Lock] = {}
_finishing: set[str] = set()


def _peek(token: str) -> dict:
    """MEDIA_AUTH off: the payload without a signature check (central signs with a per-run secret then)."""
    try:
        body = token.split(".")[1]
        return json.loads(tokens._b64d(body))
    except (IndexError, ValueError, UnicodeDecodeError):
        raise HTTPException(401, "A valid upload link is required") from None


def _job(upload_id: str, request: Request) -> dict:
    if not settings.FIELD_ENABLED:
        raise HTTPException(404, "Field Streams is off on this node")
    if not UPLOAD_RE.match(upload_id):
        raise HTTPException(404, "Upload not found")
    token = request.query_params.get("t") or ""
    if mediaauth.enabled():
        try:
            payload = tokens.verify(token, mediaauth.secrets())
        except tokens.TokenError:
            raise HTTPException(401, "A valid upload link is required") from None
    else:
        payload = _peek(token)
    if payload.get("k") != "fu" or payload.get("x") != upload_id:
        raise HTTPException(401, "The link is for another upload")
    if not store.ID_RE.match(str(payload.get("v") or "")) or not DATE_RE.match(str(payload.get("d") or "")):
        raise HTTPException(400, "Bad upload link")
    return payload


def _part(upload_id: str) -> Path:
    return store.root() / "_tmp" / f"{upload_id}.part"


def _final(job: dict) -> Path:
    return store.root() / job["d"] / job["v"] / store.safe_name(job.get("f") or "clip.mp4")


def _offset(request: Request) -> int | None:
    header = request.headers.get("content-range")
    if header:
        m = RANGE_RE.match(header.strip())
        if not m or int(m.group(2)) < int(m.group(1)):
            raise HTTPException(400, "Invalid Content-Range format")
        return int(m.group(1))
    raw = request.query_params.get("offset")
    if raw is not None:
        if not raw.isdigit():
            raise HTTPException(400, "offset must be a number")
        return int(raw)
    return None


@router.put("/uploads/{upload_id}", summary="Append one chunk (Content-Range / ?offset=)")
async def put_chunk(upload_id: str, request: Request):
    job = _job(upload_id, request)
    total = int(job.get("n") or 0)
    lock = _locks.setdefault(upload_id, asyncio.Lock())
    async with lock:
        part = _part(upload_id)
        if not part.exists() and (upload_id in _finishing or _final(job).exists()):
            raise HTTPException(409, {"message": "Upload already completed", "received_bytes": total})
        part.parent.mkdir(parents=True, exist_ok=True)
        current = part.stat().st_size if part.exists() else 0
        start = _offset(request)
        if start is not None and start != current:
            raise HTTPException(409, {"message": f"Invalid range: expected offset {current}", "received_bytes": current})
        free = store.free_bytes()
        if current == 0 and free is not None and total and total > free:
            raise HTTPException(507, "Not enough free disk space on the storing node")
        written = current
        with part.open("ab") as f:
            async for block in request.stream():
                written += len(block)
                if total and written > total:
                    f.truncate(current)
                    raise HTTPException(413, f"More bytes than the declared total ({total})")
                f.write(block)
    return {"success": True, "received_bytes": written}


@router.get("/uploads/{upload_id}", summary="Bytes received so far (resume)")
async def upload_status(upload_id: str, request: Request):
    job = _job(upload_id, request)
    part = _part(upload_id)
    done = upload_id in _finishing or (not part.exists() and _final(job).exists())
    return {"success": True, "received_bytes": part.stat().st_size if part.exists() else (int(job.get("n") or 0)
                                                                                          if done else 0),
            "total_bytes": int(job.get("n") or 0), "status": "processing" if done else "open"}


@router.post("/uploads/{upload_id}/complete", summary="All bytes sent: check the size and store the clip")
async def complete(upload_id: str, request: Request):
    job = _job(upload_id, request)
    total = int(job.get("n") or 0)
    async with _locks.setdefault(upload_id, asyncio.Lock()):
        part = _part(upload_id)
        if not part.exists():
            if upload_id in _finishing or _final(job).exists():
                return {"success": True, "status": "processing", "received_bytes": total}
            raise HTTPException(400, "Nothing was uploaded")
        size = part.stat().st_size
        if size == 0:
            raise HTTPException(400, "Empty file")
        if total and size != total:
            raise HTTPException(400, f"Size mismatch ({size} of {total} bytes)")
        final = _final(job)
        final.parent.mkdir(parents=True, exist_ok=True)
        part.replace(final)
        _finishing.add(upload_id)
    _locks.pop(upload_id, None)
    asyncio.get_running_loop().create_task(_finish(upload_id, job, final, size))
    return {"success": True, "status": "processing", "received_bytes": size}


async def _finish(upload_id: str, job: dict, path: Path, size: int) -> None:
    node_id = runtime.node_id or 0
    try:
        try:
            await central.field_received(upload_id, node_id, size)
        except CentralError as exc:
            logger.debug("Field upload %s: received report failed: %s", upload_id, exc)
        path, duration, content_type = await store.finish(path)
        stored = path.stat().st_size
        digest = await asyncio.to_thread(store._sha256, path)
        relpath = path.relative_to(store.root()).as_posix()
        await central.field_complete(upload_id, node_id, relpath=relpath, size_bytes=stored, sha256=digest,
                                     duration_seconds=duration, content_type=content_type)
        logger.info("Field upload %s stored as %s (%s bytes, %.1f s)", upload_id, relpath, stored, duration or 0)
    except store.DownloadError as exc:
        logger.warning("Field upload %s refused: %s", upload_id, exc)
        shutil.rmtree(path.parent, ignore_errors=True)
        await _fail(upload_id, node_id, str(exc))
    except CentralError as exc:
        logger.warning("Field upload %s: central did not take the result (%s); file removed", upload_id, exc)
        shutil.rmtree(path.parent, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Field upload %s failed", upload_id)
        shutil.rmtree(path.parent, ignore_errors=True)
        await _fail(upload_id, node_id, f"Could not store the clip ({type(exc).__name__})")
    finally:
        _finishing.discard(upload_id)


async def _fail(upload_id: str, node_id: int, message: str) -> None:
    try:
        await central.field_fail(upload_id, node_id, message)
    except CentralError:
        pass


@router.post("/sync", dependencies=[Depends(nodeauth.require_central)], summary="Fetch assignments and apply MediaMTX paths now (a new broadcast)")
async def sync():
    from app.mediamtx.services import reconcile_tick

    await reconcile_tick()
    return {"success": True, "paths": sum(len(c["streams"]) for c in runtime.assignments.values())}
