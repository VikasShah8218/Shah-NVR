"""Evidence export packages: API (docs/EVIDENCE_EXPORT_PLAN.md E1). Logic in packages.py."""

from __future__ import annotations

from datetime import timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse

from app.audit.services import record
from app.auth import scope
from app.auth.principal import current, local_admin
from app.exports import evidence, packages
from app.exports.package_schemas import (EstimateOut, EvidenceKeyOut, PackageClaimIn, PackageClaimOut, PackageCompleteIn,
                                         PackageCreate, PackageDetailOut, PackageFailIn, PackageOut,
                                         PackageProgressIn)
from app.extapi import media
from app.nodes.models import MediaNode
from app.recordings.models import ExportJob, ExportPackage, ExportState, PackageState
from settings.settings import settings
from utilities.common import utcnow
from utilities.pagination import Page, PageParams

router = APIRouter(prefix="/api/v1/export-packages", tags=["Evidence export"])
internal_router = APIRouter(prefix="/internal/v1/export-packages", tags=["Internal: Exports"])
VERSION = "Shah-NVR"


async def _visible(package: ExportPackage) -> bool:
    """Every camera of the package must be in the caller's scope (the same 404 as other reads)."""
    allowed = await scope.visible_camera_ids(package.camera_ids)
    return set(allowed) >= set(package.camera_ids)


async def _get(package_id: UUID) -> ExportPackage:
    package = await ExportPackage.get_or_none(id=package_id)
    if package is None or not await _visible(package):
        raise HTTPException(404, "Package not found")
    return package


async def _parts(package: ExportPackage) -> list[dict]:
    return await ExportJob.filter(package_id=package.id).order_by("camera_id", "start_time").values(
        "id", "camera_id", "part_path", "start_time", "end_time", "node_id", "state", "progress_percent",
        "output_size_bytes", "output_sha256", "error_message", "gap_seconds", "finished_at", "encoder")


def _out(package: ExportPackage, parts: list[dict]) -> dict:
    prog = packages.progress(parts, package)
    return {**{k: getattr(package, k) for k in (
        "id", "reference", "created_by", "camera_ids", "profile", "start_time", "end_time", "mode", "state",
        "zip_name", "zip_size_bytes", "zip_sha256", "assembler_node_id", "error_message", "created_at",
        "finished_at", "expires_at")},
        "percent": prog["percent"], "parts_total": prog["parts_total"], "parts_done": prog["parts_done"],
        "parts_failed": prog["parts_failed"], "estimated_bytes": int(package.summary.get("bytes") or 0)}


def _detail(package: ExportPackage, parts: list[dict]) -> dict:
    prog = packages.progress(parts, package)
    cameras = []
    for cam in package.summary.get("cameras") or []:
        row = prog["per_camera"].get(cam["camera_id"], {"done": 0, "failed": 0, "total": 0})
        cameras.append({"camera_id": cam["camera_id"], "name": cam["name"], "folder": cam["folder"],
                        "parts_total": row["total"], "parts_done": row["done"], "parts_failed": row["failed"],
                        "recorded_seconds": cam.get("recorded_seconds") or 0, "bytes": cam.get("bytes") or 0,
                        "gap_seconds": sum(g["seconds"] for g in cam.get("gaps") or [])})
    failed = [{"id": p["id"], "camera_id": p["camera_id"], "path": p["part_path"] or "",
               "start_time": p["start_time"], "end_time": p["end_time"], "node_id": p["node_id"],
               "state": p["state"], "progress_percent": p["progress_percent"],
               "size_bytes": p["output_size_bytes"], "sha256": p["output_sha256"],
               "error_message": p["error_message"]}
              for p in parts if p["state"] in packages.PART_BAD]
    return {**_out(package, parts), "cameras": cameras, "failed_parts": failed[:200]}


# ---------------------------------------------------------------- operators

@router.get("/public-key", response_model=EvidenceKeyOut)
async def public_key():
    """The key evidence packages are signed with: receivers compare its fingerprint with the one in a package."""
    return {"algorithm": evidence.ALGORITHM, "public_key_pem": evidence.public_key_pem(),
            "fingerprint": evidence.fingerprint()}


@router.post("/estimate", response_model=EstimateOut, summary="What a package would contain (nothing is queued)")
async def estimate(body: PackageCreate):
    if set(await scope.visible_camera_ids(body.camera_ids)) != set(body.camera_ids):
        raise HTTPException(404, "Camera not found")
    planned = await packages.plan(body.camera_ids, body.profile, body.start_time, body.end_time, body.mode)
    return {"cameras": [{"camera_id": c["camera_id"], "name": c["name"], "recorded": c["recorded"],
                         "parts": len(c["parts"]), "bytes": c["bytes"], "recorded_seconds": c["recorded_seconds"],
                         "gaps": c["gaps"]} for c in planned["cameras"]],
            "parts": planned["parts"], "bytes": planned["bytes"], "recorded_seconds": planned["recorded_seconds"]}


@router.post("", response_model=PackageDetailOut, status_code=201, summary="Queue an evidence export package")
async def create_package(body: PackageCreate, request: Request):
    if set(await scope.visible_camera_ids(body.camera_ids)) != set(body.camera_ids):
        raise HTTPException(404, "Camera not found")
    planned = await packages.plan(body.camera_ids, body.profile, body.start_time, body.end_time, body.mode)
    principal = current()
    package = await packages.create(planned, reference=body.reference, principal=principal, profile=body.profile,
                                    start=body.start_time, end=body.end_time, mode=body.mode, options=body.options())
    await record(principal, "export.package.create", method="POST", path=request.url.path,
                 detail={"package": str(package.id), "reference": package.reference, "cameras": package.camera_ids,
                         "start": body.start_time.isoformat(), "end": body.end_time.isoformat(),
                         "parts": planned["parts"]},
                 ip=request.client.host if request.client else None)
    return _detail(package, await _parts(package))


@router.get("", response_model=Page[PackageOut], summary="Evidence export packages, newest first (paged)")
async def list_packages(page: PageParams = Depends()):
    await packages.expire()
    rows = [p for p in await ExportPackage.all().order_by("-created_at") if await _visible(p)]
    chosen = rows[page.offset:page.offset + page.limit]
    parts = await ExportJob.filter(package_id__in=[p.id for p in chosen]).values("package_id", "camera_id", "state")
    by_package: dict = {}
    for part in parts:
        by_package.setdefault(part["package_id"], []).append(part)
    return {"items": [_out(p, by_package.get(p.id, [])) for p in chosen], "total": len(rows),
            "limit": page.limit, "offset": page.offset}


@router.get("/{package_id}", response_model=PackageDetailOut)
async def get_package(package_id: UUID):
    await packages.expire()
    package = await _get(package_id)
    package = await packages.refresh(package.id) or package
    return _detail(package, await _parts(package))


@router.post("/{package_id}/cancel", response_model=PackageDetailOut)
async def cancel_package(package_id: UUID):
    package = await _get(package_id)
    if package.state not in (PackageState.READY, PackageState.EXPIRED, PackageState.CANCELLED, PackageState.FAILED):
        now = utcnow()
        await ExportJob.filter(package_id=package.id, state__in=packages.PART_ACTIVE).update(
            state=ExportState.CANCELLED, finished_at=now, lease_expires_at=None)
        package.state, package.finished_at, package.lease_expires_at = PackageState.CANCELLED, now, None
        await package.save()
    return _detail(package, await _parts(package))


@router.post("/{package_id}/retry", response_model=PackageDetailOut, summary="Queue the failed parts again")
async def retry_package(package_id: UUID):
    package = await _get(package_id)
    if package.state not in (PackageState.PARTIAL, PackageState.FAILED):
        raise HTTPException(409, "Only a package with failed parts can be retried")
    await ExportJob.filter(package_id=package.id, state__in=packages.PART_BAD).update(
        state=ExportState.QUEUED, error_code=None, error_message=None, progress_percent=0, finished_at=None,
        lease_expires_at=None)
    package.state, package.finished_at, package.error_message = PackageState.QUEUED, None, None
    await package.save()
    package = await packages.refresh(package.id) or package
    return _detail(package, await _parts(package))


@router.post("/{package_id}/accept", response_model=PackageDetailOut,
             summary="Build the ZIP from the parts that worked (the failed ones are listed in the manifest)")
async def accept_package(package_id: UUID):
    package = await _get(package_id)
    if package.state != PackageState.PARTIAL:
        raise HTTPException(409, "Only a package with failed parts can be accepted as it is")
    package.accept_partial = True
    await package.save()
    package = await packages.refresh(package.id) or package
    return _detail(package, await _parts(package))


@router.get("/{package_id}/download", summary="The ZIP, from the node that built it (signed link)")
async def download_package(package_id: UUID, access: str = Query("lan", pattern="^(lan|public)$")):
    await packages.expire()
    package = await _get(package_id)
    if package.state != PackageState.READY or package.assembler_node_id is None:
        raise HTTPException(409, "The package is not ready for download")
    node = await MediaNode.get(id=package.assembler_node_id)
    token = media.internal_token(current(), "clip", package.camera_ids, x=str(package.id),
                                 ttl=max(settings.MEDIA_TOKEN_TTL_SECONDS, 6 * 3600))
    return RedirectResponse(media.with_token(
        f"{node.api_url_for(access).rstrip('/')}/api/v1/exports/packages/{package.id}/zip", token))


# ---------------------------------------------------------------- nodes (assembly)

def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _custody(package: ExportPackage, ready: list[dict], node: MediaNode, node_names: dict[int, str], now) -> list[dict]:
    """Who / what handled the footage, in time order: created, each part exported (node), assembly started."""
    steps = [{"step": "created", "at": _iso(package.created_at), "by": package.created_by,
              "detail": f"reference: {package.reference or '-'}"}]
    steps += [{"step": "part_exported", "at": _iso(p["finished_at"]), "by": f"node {node_names.get(p['node_id'], '?')}",
               "detail": p["part_path"]} for p in sorted(ready, key=lambda p: (p["finished_at"] is None, p["finished_at"] or now))]
    steps.append({"step": "assembly_started", "at": _iso(now), "by": f"node {node.name}",
                  "detail": "files copied into one ZIP; SHA-256 of every file checked against this manifest"})
    return steps


def _manifest(package: ExportPackage, parts: list[dict], node: MediaNode,
              node_names: dict[int, str] | None = None) -> dict:
    """manifest.json: the facts, signed by central (E2). Times in UTC ISO 8601; the server's time zone is noted."""
    ready = [p for p in parts if p["state"] == ExportState.READY]
    failed = [p for p in parts if p["state"] in packages.PART_BAD]
    now = utcnow()
    tz = now.astimezone().strftime("%z")
    return {
        "format": "shah-nvr-evidence-export/1",
        "package": {"id": str(package.id), "reference": package.reference, "created_by": package.created_by,
                    "created_at": package.created_at.isoformat(), "assembled_at": now.isoformat(),
                    "assembled_by_node": node.name, "product": VERSION, "server_utc_offset": tz,
                    "profile": package.profile, "mode": package.mode.value, "options": package.options,
                    "requested_start": package.start_time.isoformat(),
                    "requested_end": package.end_time.isoformat()},
        "cameras": [{k: c.get(k) for k in ("camera_id", "name", "folder", "recorded_seconds", "bytes",
                                            "clock_offset_seconds", "clock_checked_at", "gaps")}
                    for c in package.summary.get("cameras") or []],
        "files": [{"path": p["part_path"], "camera_id": p["camera_id"], "start": p["start_time"].isoformat(),
                   "end": p["end_time"].isoformat(), "size_bytes": p["output_size_bytes"],
                   "sha256": p["output_sha256"], "gap_seconds": p["gap_seconds"],
                   "encoder": p.get("encoder") or ("copy" if package.mode.value == "original" else None)} for p in ready],
        "missing_parts": [{"path": p["part_path"], "camera_id": p["camera_id"], "start": p["start_time"].isoformat(),
                           "end": p["end_time"].isoformat(), "state": p["state"],
                           "error": p["error_message"]} for p in failed],
        "custody": _custody(package, ready, node, node_names or {}, now),
        "signature": {"algorithm": evidence.ALGORITHM, "key_fingerprint": evidence.fingerprint(),
                      "signed_by": "central", "files": ["manifest.sig", "public_key.pem"]},
    }


@internal_router.post("/claim", response_model=PackageClaimOut | None)
async def claim_package(body: PackageClaimIn):
    now = utcnow()
    package = await ExportPackage.filter(state=PackageState.ASSEMBLING, assembler_node_id=body.node_id).filter(
        lease_expires_at=None).order_by("created_at").first()
    if package is None:
        package = await ExportPackage.filter(state=PackageState.ASSEMBLING, assembler_node_id=body.node_id,
                                             lease_expires_at__lt=now).order_by("created_at").first()
    if package is None:
        return None
    node = await MediaNode.get(id=body.node_id)
    parts = await _parts(package)
    nodes = {n.id: n for n in await MediaNode.filter(id__in={p["node_id"] for p in parts if p["node_id"]})}
    manifest = _manifest(package, parts, node, {i: n.name for i, n in nodes.items()})
    files = []
    for p in parts:
        if p["state"] != ExportState.READY:
            continue
        local = p["node_id"] == body.node_id
        url = None
        if not local and p["node_id"] in nodes:
            token = media.internal_token(local_admin(), "clip", p["camera_id"], x=str(p["id"]), ttl=6 * 3600)
            url = media.with_token(f"{nodes[p['node_id']].api_url_for('lan').rstrip('/')}"
                                   f"/api/v1/exports/{p['id']}/file", token)
        files.append({"job_id": p["id"], "path": p["part_path"], "local": local, "url": url,
                      "size_bytes": p["output_size_bytes"], "sha256": p["output_sha256"]})
    package.lease_expires_at, package.attempt_count = now + packages.LEASE, package.attempt_count + 1
    await package.save()
    return {"id": package.id, "zip_name": package.zip_name, "files": files, "manifest": manifest,
            "signature": evidence.sign(manifest), "public_key_pem": evidence.public_key_pem()}


async def _assembling(package_id: UUID, node_id: int) -> ExportPackage:
    package = await ExportPackage.get_or_none(id=package_id, assembler_node_id=node_id)
    if package is None:
        raise HTTPException(404, "Package not found")
    return package


@internal_router.post("/{package_id}/progress")
async def package_progress(package_id: UUID, body: PackageProgressIn):
    package = await _assembling(package_id, body.node_id)
    if package.state != PackageState.ASSEMBLING:
        return {"cancelled": True}
    package.progress_percent, package.lease_expires_at = body.progress_percent, utcnow() + packages.LEASE
    await package.save()
    return {"cancelled": False}


@internal_router.post("/{package_id}/complete", status_code=204)
async def package_complete(package_id: UUID, body: PackageCompleteIn):
    package = await _assembling(package_id, body.node_id)
    if package.state != PackageState.ASSEMBLING:
        raise HTTPException(409, "The package is no longer being assembled")
    now = utcnow()
    package.state, package.progress_percent, package.lease_expires_at = PackageState.READY, 100, None
    package.zip_size_bytes, package.zip_sha256, package.finished_at = body.size_bytes, body.sha256, now
    package.expires_at = now + timedelta(hours=settings.EXPORT_PACKAGE_TTL_HOURS)
    await package.save()


@internal_router.post("/{package_id}/fail", status_code=204)
async def package_fail(package_id: UUID, body: PackageFailIn):
    package = await _assembling(package_id, body.node_id)
    if package.state != PackageState.ASSEMBLING:
        return
    package.state, package.error_message = PackageState.FAILED, body.message
    package.finished_at, package.lease_expires_at = utcnow(), None
    await package.save()
