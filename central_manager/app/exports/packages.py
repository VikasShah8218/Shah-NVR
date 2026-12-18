"""Evidence export packages (docs/EVIDENCE_EXPORT_PLAN.md E1).

A package is N cameras x a long range. It is cut into parts of EXPORT_PART_MINUTES (hour-aligned), each a normal
ExportJob, so the node queue, lease, retry and FFmpeg work are reused. A part with no recording is not a job: it
is a gap in the summary (and later the manifest). In original mode a part is also cut where the codec / encoder
changes (instead of refusing it with 409 like a single export). When all parts are done, the node holding most of
the bytes zips them (ASSEMBLING -> READY); central never touches video.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi import HTTPException

from app.cameras.models import Camera, CameraStream
from app.nodes.models import MediaNode, NodeState
from app.recordings.models import (ExportJob, ExportMode, ExportPackage, ExportState, PackageState,
                                   RecordingSegment)
from app.recordings.utils import compute_gaps, find_segments
from settings.settings import settings
from utilities.common import utcnow

ELIGIBLE = (NodeState.READY, NodeState.ACTIVE, NodeState.CORDONED, NodeState.DRAINING)
PART_ACTIVE = (ExportState.QUEUED, ExportState.CLAIMED, ExportState.PROCESSING, ExportState.FINALIZING)
PART_BAD = (ExportState.FAILED, ExportState.CANCELLED, ExportState.EXPIRED)
LEASE = timedelta(minutes=5)


def safe_name(text: str, fallback: str = "camera") -> str:
    """A folder / file name that is the same on Windows, Linux and inside a ZIP."""
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", text or "").strip("._")[:80]
    return name or fallback


def _local(t: datetime) -> datetime:
    return t.astimezone()  # names in the server's local time, like the single export's file name


def part_windows(start: datetime, end: datetime, minutes: int) -> list[tuple[datetime, datetime]]:
    """[start, end) cut at whole `minutes` boundaries (local clock): 13:20-16:00 -> 13:20-14:00, 14-15, 15-16."""
    step = timedelta(minutes=max(1, minutes))
    out, cursor = [], start
    while cursor < end:
        local = _local(cursor)
        midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
        boundary = midnight + ((local - midnight) // step + 1) * step
        nxt = min(end, boundary.astimezone(timezone.utc))
        out.append((cursor, nxt))
        cursor = nxt
    return out


def _signature(segment: RecordingSegment) -> tuple[str, str]:
    return segment.codec or "unknown", segment.config_signature or ""


def _runs(segments: list[RecordingSegment], start: datetime, end: datetime, split: bool):
    """The part [start, end) as one run, or (original mode) one run per codec / encoder setting, in time order."""
    inside = [s for s in segments if s.end_time > start and s.start_time < end]
    if not inside:
        return []
    if not split:
        return [(start, end, inside)]
    runs, current = [], [inside[0]]
    for segment in inside[1:]:
        if _signature(segment) == _signature(current[-1]):
            current.append(segment)
        else:
            runs.append(current)
            current = [segment]
    runs.append(current)
    out = []
    for i, run in enumerate(runs):
        run_start = start if i == 0 else max(start, run[0].start_time)
        run_end = end if i == len(runs) - 1 else min(end, runs[i + 1][0].start_time)
        if run_end > run_start:
            out.append((run_start, run_end, run))
    return out


def _part_name(folder: str, start: datetime, end: datetime) -> str:
    a, b = _local(start), _local(end)
    tail = b.strftime("%H%M%S") if (b.second or b.microsecond) else b.strftime("%H%M")
    head = a.strftime("%Y-%m-%d_%H%M%S") if a.second else a.strftime("%Y-%m-%d_%H%M")
    return f"{folder}/{head}-{tail}.mp4"


async def plan(camera_ids: list[int], profile: str, start: datetime, end: datetime, mode: ExportMode) -> dict:
    """What a package would contain: per camera its parts (node, range, bytes) and gaps. No database writes."""
    if end <= start:
        raise HTTPException(422, "Export end must be after start")
    if end > utcnow() + timedelta(seconds=5):
        raise HTTPException(422, "Export end cannot be in the future")
    if end - start > timedelta(hours=settings.EXPORT_PACKAGE_MAX_HOURS):
        raise HTTPException(422, f"A package covers at most {settings.EXPORT_PACKAGE_MAX_HOURS} hours")
    ids = list(dict.fromkeys(camera_ids))
    if not ids:
        raise HTTPException(422, "Choose at least one camera")
    if len(ids) > settings.EXPORT_PACKAGE_MAX_CAMERAS:
        raise HTTPException(422, f"A package holds at most {settings.EXPORT_PACKAGE_MAX_CAMERAS} cameras")
    cameras = {c.id: c for c in await Camera.filter(id__in=ids)}
    nodes = {n.id: n for n in await MediaNode.all()}
    folders: set[str] = set()
    result = {"cameras": [], "parts": 0, "bytes": 0, "recorded_seconds": 0.0}
    for cid in ids:
        camera = cameras.get(cid)
        if camera is None:
            raise HTTPException(404, "Camera not found")
        folder = safe_name(camera.name)
        while folder in folders:  # two cameras with the same name: keep both folders apart
            folder = f"{folder}_{cid}"
        folders.add(folder)
        entry = {"camera_id": cid, "name": camera.name, "folder": folder, "parts": [], "gaps": [],
                 "recorded_seconds": 0.0, "bytes": 0, "clock_offset_seconds": camera.clock_offset_seconds,
                 "clock_checked_at": camera.onvif_checked_at.isoformat() if camera.onvif_checked_at else None,
                 "recorded": await CameraStream.exists(camera_id=cid, profile=profile, record=True)}
        segments = [s for s in await find_segments(cid, profile, start, end)
                    if s.node_id in nodes and nodes[s.node_id].state in ELIGIBLE]
        entry["gaps"] = [{"start": a.isoformat(), "end": b.isoformat(), "seconds": (b - a).total_seconds()}
                         for a, b in compute_gaps(segments, start, end)]
        for w_start, w_end in part_windows(start, end, settings.EXPORT_PART_MINUTES):
            for p_start, p_end, run in _runs(segments, w_start, w_end, mode == ExportMode.ORIGINAL):
                weights: dict[int, int] = defaultdict(int)
                for s in run:
                    weights[s.node_id] += s.size_bytes
                gaps = compute_gaps(run, p_start, p_end)
                gap_seconds = sum((b - a).total_seconds() for a, b in gaps)
                size = sum(s.size_bytes for s in run)
                entry["parts"].append({"start": p_start, "end": p_end, "node_id": max(weights, key=weights.get),
                                       "bytes": size, "gap_seconds": gap_seconds,
                                       "path": _part_name(folder, p_start, p_end)})
                entry["bytes"] += size
                entry["recorded_seconds"] += max(0.0, (p_end - p_start).total_seconds() - gap_seconds)
        result["cameras"].append(entry)
        result["parts"] += len(entry["parts"])
        result["bytes"] += entry["bytes"]
        result["recorded_seconds"] += entry["recorded_seconds"]
    return result


def summary_of(planned: dict) -> dict:
    """What the package keeps about each camera (the manifest's camera list)."""
    return {"cameras": [{k: v for k, v in c.items() if k != "parts"} | {"part_count": len(c["parts"])}
                        for c in planned["cameras"]],
            "parts": planned["parts"], "bytes": planned["bytes"], "recorded_seconds": planned["recorded_seconds"]}


async def create(planned: dict, *, reference: str | None, principal, profile: str, start: datetime, end: datetime,
                 mode: ExportMode, options: dict) -> ExportPackage:
    if planned["parts"] == 0:
        raise HTTPException(409, {"code": "no_recording", "message": "No recording exists in this interval"})
    missing = [c["name"] for c in planned["cameras"] if not c["recorded"]]
    if missing:
        raise HTTPException(409, f"The selected profile is not recorded for: {', '.join(missing)}")
    package = await ExportPackage.create(
        id=uuid4(), reference=(reference or "").strip() or None,
        created_by=(principal.display_name or principal.username or "local")[:128],
        created_by_id=(principal.user_id or "local")[:128],
        camera_ids=[c["camera_id"] for c in planned["cameras"]], profile=profile, start_time=start, end_time=end,
        mode=mode, options=options, summary=summary_of(planned),
        zip_name=f"evidence_{_local(start).strftime('%Y%m%d_%H%M')}_{str(uuid4())[:8]}.zip")
    jobs = []
    for camera in planned["cameras"]:
        for part in camera["parts"]:
            jobs.append(ExportJob(
                id=uuid4(), camera_id=camera["camera_id"], node_id=part["node_id"], profile=profile,
                start_time=part["start"], end_time=part["end"], mode=mode,
                options={**options, "estimated_input_bytes": part["bytes"]}, gap_seconds=part["gap_seconds"],
                output_name=part["path"].split("/")[-1], package=package, part_path=part["path"]))
    await ExportJob.bulk_create(jobs, batch_size=500)
    return package


async def refresh(package_id: UUID) -> ExportPackage | None:
    """Package state from its parts. All parts done -> ASSEMBLING on the node holding most of the bytes."""
    package = await ExportPackage.get_or_none(id=package_id)
    if package is None or package.state in (PackageState.ASSEMBLING, PackageState.READY, PackageState.CANCELLED,
                                            PackageState.EXPIRED, PackageState.FAILED):
        return package
    parts = await ExportJob.filter(package_id=package.id).values("state", "node_id", "output_size_bytes")
    active = [p for p in parts if p["state"] in PART_ACTIVE]
    ready = [p for p in parts if p["state"] == ExportState.READY]
    bad = [p for p in parts if p["state"] in PART_BAD]
    if active:
        started = len(active) < len(parts) or any(p["state"] != ExportState.QUEUED for p in active)
        state = PackageState.RUNNING if started else PackageState.QUEUED
    elif not ready:
        state = PackageState.FAILED
    elif bad and not package.accept_partial:
        state = PackageState.PARTIAL
    else:
        weights: dict[int, int] = defaultdict(int)
        for p in ready:
            weights[p["node_id"]] += p["output_size_bytes"]
        package.assembler_node_id = max(weights, key=weights.get)
        package.lease_expires_at, package.progress_percent = None, 0
        state = PackageState.ASSEMBLING
    if state == PackageState.FAILED:
        package.finished_at = utcnow()
        package.error_message = "No part could be exported"
    package.state = state
    await package.save()
    return package


async def expire() -> None:
    await ExportPackage.filter(state=PackageState.READY, expires_at__lt=utcnow()).update(state=PackageState.EXPIRED)


def progress(parts: list[dict], package: ExportPackage) -> dict:
    """Counts for the UI: per camera done / failed / total parts."""
    per: dict[int, dict] = {cid: {"done": 0, "failed": 0, "total": 0} for cid in package.camera_ids}
    for p in parts:
        row = per.setdefault(p["camera_id"], {"done": 0, "failed": 0, "total": 0})
        row["total"] += 1
        if p["state"] == ExportState.READY:
            row["done"] += 1
        elif p["state"] in PART_BAD:
            row["failed"] += 1
    done = sum(r["done"] for r in per.values())
    total = sum(r["total"] for r in per.values()) or 1
    if package.state == PackageState.READY:
        percent = 100.0
    elif package.state == PackageState.ASSEMBLING:
        percent = 90 + package.progress_percent * 0.1
    else:
        percent = done * 90 / total
    return {"per_camera": per, "parts_done": done, "parts_failed": sum(r["failed"] for r in per.values()),
            "parts_total": sum(r["total"] for r in per.values()), "percent": round(percent, 1)}
