from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import PlainTextResponse

from app.auth.principal import current
from app.cameras.models import Camera
from app.extapi import media
from app.nodes.models import MediaNode
from app.playback.utils import build_audio_playlist, build_vod_playlist
from app.recordings.router import resolve_range
from app.recordings.utils import find_segments
from settings.settings import settings

router = APIRouter(prefix="/api/v1/playback", tags=["Playback"])

HLS_MEDIA_TYPE = "application/vnd.apple.mpegurl"


def rec_ttl(start: datetime, end: datetime) -> int:
    """Recorded links: at least the normal lifetime, else the range length + 1 h, capped (plan D-E2)."""
    span = int((end - start).total_seconds()) + 3600
    return min(settings.EXT_VOD_TTL_MAX, max(settings.MEDIA_TOKEN_TTL_SECONDS, span))


@router.get(
    "/{camera_id}/index.m3u8",
    response_class=PlainTextResponse,
    summary="HLS VOD playlist for a time range (open this URL in VLC)",
)
async def vod_playlist(
    camera_id: int,
    profile: str = "main",
    start: datetime | None = Query(default=None, examples=["2026-10-11T10:00:00Z"]),
    end: datetime | None = Query(default=None, examples=["2026-10-11T11:00:00Z"]),
    minutes: int | None = Query(default=None, ge=1, description="Shortcut: the last N minutes"),
    access: Literal["lan", "public"] = Query(default="lan", description="Node addresses embedded in the playlist"),
    video_only: bool = Query(default=False, description="Video track alone, for browsers (audio: audio.m3u8)"),
    trick: bool = Query(default=False, description="Keyframes only (fast playback above 4x / scrubbing); video only"),
    fill_gaps: bool = Query(default=False, description="EXTINF covers recording gaps (playlist time = real time): "
                            "seeks in FFmpeg-based players (libmpv) land right after a gap"),
):
    if not await Camera.exists(id=camera_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Camera not found")
    start, end = resolve_range(start, end, minutes)

    segments = await find_segments(camera_id, profile, start, end)
    nodes = {n.id: n for n in await MediaNode.filter(id__in={s.node_id for s in segments})}
    token = media.internal_token(current(), "rec", camera_id, ttl=rec_ttl(start, end))
    playlist = build_vod_playlist(segments, nodes, start, end, access, video_only, trick, fill_gaps, token)
    if playlist is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No playable recordings in this range")
    return PlainTextResponse(playlist, media_type=HLS_MEDIA_TYPE, headers={"Cache-Control": "no-cache"})


@router.get(
    "/{camera_id}/audio.m3u8",
    response_class=PlainTextResponse,
    summary="Browser-compatible AAC audio playlist for a recorded time range",
)
async def audio_playlist(
    camera_id: int,
    profile: str = "main",
    start: datetime | None = Query(default=None),
    end: datetime | None = Query(default=None),
    minutes: int | None = Query(default=None, ge=1),
    access: Literal["lan", "public"] = Query(default="lan", description="Node addresses embedded in the playlist"),
):
    if not await Camera.exists(id=camera_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Camera not found")
    start, end = resolve_range(start, end, minutes)
    segments = await find_segments(camera_id, profile, start, end)
    nodes = {n.id: n for n in await MediaNode.filter(id__in={s.node_id for s in segments})}
    token = media.internal_token(current(), "rec", camera_id, ttl=rec_ttl(start, end))
    playlist = build_audio_playlist(segments, nodes, start, end, access, token)
    if playlist is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No audio recordings in this range")
    return PlainTextResponse(playlist, media_type=HLS_MEDIA_TYPE, headers={"Cache-Control": "no-cache"})
