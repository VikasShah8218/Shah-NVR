"""Serves recorded video. The central manager's HLS playlist points straight at these URLs:

  /api/v1/media/{segment_id}/init.mp4      -> ftyp+moov of the chunk (EXT-X-MAP)
  /api/v1/media/{segment_id}/part/{n}.m4s  -> n-th part (byte slice of the file,
                                              timestamps rebased to the absolute timeline)
  /api/v1/media/{segment_id}/file.mp4      -> whole chunk (download / export)
  /api/v1/media/{segment_id}/thumb.jpg     -> timeline hover preview (see recordings/thumbnails.py)

`?video_only=true` on init/part drops every non-video track: browsers refuse a whole stream when one
track is unplayable (see recordings/utils.py), and they get audio from the AAC playlist instead.
"""

import asyncio
import logging
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import FileResponse

from app.mediaauth import service as mediaauth
from app.nodeauth import service as nodeauth
from app.recordings.models import LocalSegment
from app.recordings.schemas import LocalSegmentOut, LocalSegmentPage
from app.recordings.services import file_exists, read_slice
from utilities.common import inside
from app.recordings.thumbnails import ThumbnailError, clamp_width, thumb_slot, thumbnails
from app.recordings.utils import (
    Mp4IndexError,
    keyframe_segment,
    rebase_timestamps,
    video_only_init,
    video_only_part,
    video_track_ids,
)
from app.storage.services import storage
from settings.settings import settings

# MEDIA_AUTH on: every media request needs ?t= (checked in _segment once the camera is known; 40_EXTERNAL_STREAM_API_PLAN §6.2)
router = APIRouter(prefix="/api/v1", tags=["Recorded media"], dependencies=[Depends(mediaauth.capture_request)])
logger = logging.getLogger("node.recordings")
_audio_jobs = asyncio.Semaphore(4)

CACHE_HEADERS = {"Cache-Control": "public, max-age=86400, immutable"}


async def _segment(segment_id: UUID) -> tuple[LocalSegment, Path]:
    """The chunk and the folder of the volume that holds it."""
    seg = await LocalSegment.get_or_none(id=segment_id)
    if seg is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recording not found on this node")
    mediaauth.require("rec", seg.camera_id, sticky=True)
    volume = storage.get(seg.volume_id)
    if volume is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "The storage holding this recording was removed")
    if not volume.usable:  # e.g. network share offline: answer at once instead of hanging on the path
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, f"Storage offline: {volume.path}")
    if not await asyncio.to_thread(file_exists, volume.path, seg.rel_path):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recording not found on this node")
    return seg, volume.path


@router.get("/media/{segment_id}/init.mp4")
async def media_init(segment_id: UUID, video_only: bool = False):
    seg, root = await _segment(segment_id)
    data = await asyncio.to_thread(read_slice, root, seg.rel_path, 0, seg.init_size)
    if video_only:
        video_ids = video_track_ids(data)
        if video_ids:
            data = video_only_init(data, video_ids)
    return Response(data, media_type="video/mp4", headers=CACHE_HEADERS)


@router.get("/media/{segment_id}/part/{index}.m4s")
async def media_part(segment_id: UUID, index: int, video_only: bool = False):
    seg, root = await _segment(segment_id)
    if not 0 <= index < len(seg.parts):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Part not found")
    part = seg.parts[index]
    data = bytearray(await asyncio.to_thread(read_slice, root, seg.rel_path, part["o"], part["s"]))
    if seg.tracks:
        rebase_timestamps(data, seg.tracks, seg.start_time)
    if video_only:
        init = await asyncio.to_thread(read_slice, root, seg.rel_path, 0, seg.init_size)
        video_ids = video_track_ids(init)
        if video_ids:
            try:
                data = video_only_part(bytes(data), video_ids)
            except Mp4IndexError as exc:  # not MediaMTX's layout: the original part is still correct
                logger.warning("Serving segment %s part %d with all tracks: %s", segment_id, index, exc)
    return Response(bytes(data), media_type="video/mp4", headers=CACHE_HEADERS)


KEYFRAME_MAX_PARTS = 8


@router.get(
    "/media/{segment_id}/keyframes/{index}.m4s",
    summary="Keyframes only of parts index..index+count-1 (fast playback / scrubbing; pair with init.mp4?video_only)",
)
async def media_keyframes(segment_id: UUID, index: int, count: int = Query(default=1, ge=1, le=KEYFRAME_MAX_PARTS)):
    """Each keyframe lasts until the next one, so the segment plays as long as the parts it replaces."""
    seg, root = await _segment(segment_id)
    if not 0 <= index < len(seg.parts):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Part not found")
    last = seg.parts[min(len(seg.parts), index + count) - 1]
    start, end = seg.parts[index]["o"], last["o"] + last["s"]
    try:
        data = await asyncio.to_thread(
            keyframe_segment, inside(root, seg.rel_path), seg.init_size, start, end, seg.tracks, seg.start_time, index + 1,
        )
    except Mp4IndexError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No keyframes: {exc}") from exc
    return Response(data, media_type="video/mp4", headers=CACHE_HEADERS)


@router.get("/media/{segment_id}/file.mp4")
async def media_file(segment_id: UUID):
    seg, root = await _segment(segment_id)
    filename = f"cam{seg.camera_id}_{seg.profile}_{seg.start_time:%Y%m%dT%H%M%SZ}.mp4"
    return FileResponse(inside(root, seg.rel_path), media_type="video/mp4", filename=filename)


@router.get("/media/{segment_id}/audio.aac", summary="AAC rendition of a recording's first audio track")
async def media_audio(segment_id: UUID, start_ms: int = 0, duration_ms: int | None = None):
    """Transcode audio only; the original recording and video track are never modified or decoded."""
    seg, root = await _segment(segment_id)
    if start_ms < 0 or start_ms >= max(seg.duration_ms, 1):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "start_ms is outside the recording")
    remaining = max(seg.duration_ms - start_ms, 1)
    duration_ms = remaining if duration_ms is None else min(max(duration_ms, 1), remaining)
    command = [
        settings.FFMPEG_BIN, "-hide_banner", "-loglevel", "error",
        "-ss", f"{start_ms / 1000:.3f}", "-i", str(inside(root, seg.rel_path)),
        "-t", f"{duration_ms / 1000:.3f}", "-map", "0:a:0", "-vn",
        "-c:a", "aac", "-b:a", "128k", "-f", "adts", "pipe:1",
    ]
    try:
        async with _audio_jobs:
            process = await asyncio.create_subprocess_exec(
                *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=45)
    except FileNotFoundError as exc:
        logger.error("FFmpeg is unavailable at %s", settings.FFMPEG_BIN)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Recorded audio converter is not installed") from exc
    except asyncio.TimeoutError as exc:
        process.kill()
        await process.wait()
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, "Recorded audio conversion timed out") from exc
    if process.returncode or not stdout:
        detail = stderr.decode("utf-8", "replace")[-300:]
        logger.warning("No playable audio for segment %s: %s", segment_id, detail)
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This recording has no playable audio track")
    return Response(
        stdout,
        media_type="audio/aac",
        headers={"Cache-Control": "public, max-age=86400, immutable"},
    )


@router.get("/media/{segment_id}/thumb.jpg", summary="Small preview frame for the playback timeline")
async def media_thumb(segment_id: UUID, at_ms: int = 0, w: int | None = None):
    """`at_ms` (offset in the chunk) snaps to THUMBNAIL_GRID_SECONDS; every time in a slot gets the same
    cached JPEG. A miss decodes one keyframe with ffmpeg; the video itself is never re-encoded."""
    seg, root = await _segment(segment_id)
    try:
        slot, slot_ms = thumb_slot(at_ms, seg.duration_ms, settings.THUMBNAIL_GRID_SECONDS * 1000)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    try:
        data = await thumbnails.get(seg.id, inside(root, seg.rel_path), slot, slot_ms, clamp_width(w))
    except FileNotFoundError as exc:
        logger.error("FFmpeg is unavailable at %s", settings.FFMPEG_BIN)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Thumbnail generator is not installed") from exc
    except asyncio.TimeoutError as exc:
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, "Thumbnail timed out") from exc
    except ThumbnailError as exc:
        logger.warning("No thumbnail for segment %s @%dms: %s", segment_id, slot_ms, exc)
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No picture at this time") from exc
    return Response(data, media_type="image/jpeg", headers=CACHE_HEADERS)


@router.get("/segments", dependencies=[Depends(nodeauth.require_reader)], response_model=LocalSegmentPage, summary="Chunks stored on this node, newest first (paged)")
async def list_local_segments(
    camera_id: int | None = None,
    limit: int = Query(50, ge=1, le=1000),
    offset: int = Query(0, ge=0),
):
    qs = LocalSegment.all()
    if camera_id is not None:
        qs = qs.filter(camera_id=camera_id)
    total = await qs.count()
    rows = await qs.order_by("-start_time", "-id").offset(offset).limit(limit)
    items = [
        LocalSegmentOut(**{k: getattr(s, k) for k in LocalSegmentOut.model_fields if k != "part_count"},
                        part_count=len(s.parts))
        for s in rows
    ]
    return LocalSegmentPage(items=items, total=total, limit=limit, offset=offset)
