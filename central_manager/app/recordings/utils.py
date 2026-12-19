from datetime import datetime, timedelta

from app.recordings.models import RecordingSegment, SegmentStatus
from settings.settings import settings


async def offline_volume_ids() -> list[int]:
    """Storage volumes whose disk / share is unavailable right now (the node reports it)."""
    from app.nodes.models import StorageVolume, VolumeState

    return list(await StorageVolume.filter(state=VolumeState.UNAVAILABLE).values_list("id", flat=True))


async def find_segments(camera_id: int, profile: str, start: datetime, end: datetime,
                        playable_only: bool = True) -> list[RecordingSegment]:
    """Available segments overlapping [start, end), oldest first. playable_only (default): without the ones on an
    unavailable volume, which the node can't serve (503 "Storage offline"); they come back when the volume does
    (docs/TEST_REPORT_FIX_PLAN.md D, test report F-032). Backfill passes False: that footage exists, don't re-fetch it."""
    qs = RecordingSegment.filter(
        camera_id=camera_id,
        profile=profile,
        status=SegmentStatus.AVAILABLE,
        start_time__lt=end,
        end_time__gt=start,
    )
    if playable_only and (offline := await offline_volume_ids()):
        qs = qs.exclude(volume_id__in=offline)
    return await qs.order_by("start_time", "-generation")


def merge_ranges(segments: list[RecordingSegment], start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    """The time [start, end) covered by these segments, as merged ranges (same tolerance as the gaps)."""
    tolerance = timedelta(seconds=settings.PLAYBACK_GAP_TOLERANCE_SECONDS)
    out: list[list[datetime]] = []
    for seg in sorted(segments, key=lambda s: s.start_time):
        a, b = max(seg.start_time, start), min(seg.end_time, end)
        if b <= a:
            continue
        if out and a <= out[-1][1] + tolerance:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def compute_gaps(
    segments: list[RecordingSegment], start: datetime, end: datetime
) -> list[tuple[datetime, datetime]]:
    """Intervals inside [start, end) not covered by any segment (overlaps from failover are merged)."""
    tolerance = timedelta(seconds=settings.PLAYBACK_GAP_TOLERANCE_SECONDS)
    gaps = []
    cursor = start
    for seg in segments:
        if seg.start_time > cursor + tolerance:
            gaps.append((cursor, min(seg.start_time, end)))
        cursor = max(cursor, seg.end_time)
        if cursor >= end:
            break
    if cursor + tolerance < end:
        gaps.append((cursor, end))
    return gaps
