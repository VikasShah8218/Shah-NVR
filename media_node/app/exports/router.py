import json
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from app.exports.service import EXPORT_DIR, capabilities
from app.mediaauth import service as mediaauth

router = APIRouter(prefix="/api/v1/exports", tags=["Exports"])


@router.get("/capabilities")
async def export_capabilities():
    return await capabilities()


@router.get("/packages/{package_id}/zip")
async def package_zip(package_id: UUID, request: Request):
    """An evidence export package (docs/EVIDENCE_EXPORT_PLAN.md E1). Range requests resume a big download."""
    mediaauth.require("clip", export_id=str(package_id), request=request)
    folder = EXPORT_DIR / f"pkg-{package_id}"
    path = folder / "package.zip"
    if not path.is_file():
        raise HTTPException(404, "Package not found or expired")
    name = f"evidence-{package_id}.zip"
    try:
        name = str(json.loads((folder / "metadata.json").read_text(encoding="utf-8")).get("name") or name)
    except (OSError, ValueError):
        pass
    return FileResponse(path, media_type="application/zip", filename=name)


@router.get("/{job_id}/file")
async def export_file(job_id: UUID, request: Request):
    mediaauth.require("clip", export_id=str(job_id), request=request)  # MEDIA_AUTH on: ?t= for this export
    folder = EXPORT_DIR / str(job_id)
    path = folder / "output.mp4"
    if not path.is_file():
        raise HTTPException(404, "Export file not found or expired")
    name = f"export-{job_id}.mp4"
    metadata = folder / "metadata.json"
    if metadata.is_file():
        try:
            name = str(json.loads(metadata.read_text(encoding="utf-8")).get("name") or name)
        except (OSError, ValueError):
            pass
    return FileResponse(path, media_type="video/mp4", filename=name)
