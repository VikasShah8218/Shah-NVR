"""How long a node's storage really keeps recordings (docs/TEST_REPORT_FIX_PLAN.md D, test report F-032).

The node overwrites its oldest recordings once every accepting volume is full, whatever `retention_days` says. On the
test server one 100 GiB volume took ~95 GB a day, so 7 configured days were ~1 day in practice, and nothing said so.
Here central estimates the days the usable space holds at the last 24 hours' write rate and compares that with the
longest retention of the node's recording cameras; the clients raise the node alert. Also: how much indexed footage sits
on a volume that is unavailable right now (it can't be played until the disk / share is back).
Cached per node for CACHE_SECONDS: the sums read a day of segment rows.
"""

from __future__ import annotations

import time
from datetime import timedelta

from tortoise.functions import Sum

from app.assignments.models import CameraAssignment
from app.nodes.models import StorageVolume, VolumeState
from app.recordings.models import RecordingSegment, SegmentStatus
from utilities.common import utcnow

CACHE_SECONDS = 600
KEEP_FRACTION = 0.9  # the node frees space down to ~90 % of a full volume (media_node storage rules)
USABLE = (VolumeState.OK, VolumeState.FULL, VolumeState.PENDING)

FIELDS = ("storage_write_bytes_per_day", "storage_days_estimate", "storage_retention_days", "offline_recordings_bytes")

_cache: dict[int, tuple[float, dict]] = {}


def usable_bytes(volumes: list[StorageVolume]) -> int | None:
    """Space the node may fill with recordings: accepting volumes that work, cap or (recordings + free) each."""
    total = 0
    for v in volumes:
        if not v.accepting or v.state not in USABLE:
            continue
        cap = v.quota_bytes
        if cap is None:
            if v.free_bytes is None:
                return None  # not reported yet
            cap = (v.recordings_bytes or 0) + v.free_bytes
        total += cap
    return int(total * KEEP_FRACTION)


def days_estimate(usable: int | None, per_day: int) -> float | None:
    if not usable or per_day <= 0:
        return None
    return round(usable / per_day, 1)


async def _sum(qs) -> int:
    row = await qs.annotate(total=Sum("size_bytes")).first().values("total")
    return int((row or {}).get("total") or 0)


async def outlook(node_id: int, volumes: list[StorageVolume]) -> dict:
    hit = _cache.get(node_id)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    since = utcnow() - timedelta(hours=24)
    per_day = await _sum(RecordingSegment.filter(node_id=node_id, status=SegmentStatus.AVAILABLE, end_time__gte=since))
    offline_ids = [v.id for v in volumes if v.state == VolumeState.UNAVAILABLE]
    offline_bytes = await _sum(RecordingSegment.filter(volume_id__in=offline_ids, status=SegmentStatus.AVAILABLE)) \
        if offline_ids else 0
    retention = [d for d, mode in await CameraAssignment.filter(node_id=node_id).values_list(
        "camera__retention_days", "camera__recording_mode") if d and mode != "never"]
    out = {
        "storage_write_bytes_per_day": per_day,
        "storage_days_estimate": days_estimate(usable_bytes(volumes), per_day),
        "storage_retention_days": max(retention) if retention else None,
        "offline_recordings_bytes": offline_bytes,
    }
    _cache[node_id] = (time.monotonic(), out)
    return out


def forget(node_id: int | None = None) -> None:
    if node_id is None:
        _cache.clear()
    else:
        _cache.pop(node_id, None)
