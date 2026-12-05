"""Play / download a stored external video (30_EXTERNAL_VIDEO_STORE_PLAN.md §6). MEDIA_AUTH on: ?t= of kind "xv"
for exactly this id (central's /api/v1/extvideo/items/{id}/link signs it). HTTP Range works, so players can seek."""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from app.extvideo.service import ID_RE, find_file
from app.mediaauth import service as mediaauth

router = APIRouter(prefix="/api/v1/extvideo", tags=["External videos"])

MEDIA_TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".mkv": "video/x-matroska",
               ".webm": "video/webm"}


@router.get("/{item_id}/file")
async def extvideo_file(item_id: str, request: Request, download: bool = False):
    if not ID_RE.match(item_id):
        raise HTTPException(404, "External video not found")
    mediaauth.require("xv", export_id=item_id, request=request)
    path = find_file(item_id)
    if path is None:
        raise HTTPException(404, "External video not found")
    return FileResponse(path, media_type=MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream"),
                        filename=path.name, content_disposition_type="attachment" if download else "inline")
