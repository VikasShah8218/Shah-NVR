"""Map view data (docs/MAP_PLAN.md §2–3).

The placement rule, one place for it: a camera's point is the placement's own lat/lon, else the lat/lon of the node
it is placed on, else it is not on the map (D4). No fallback up or down the tree. Geo nodes are the nodes of every
level with `has_geo`, so the rule never names "pole".
"""

from __future__ import annotations

from datetime import timedelta

from app.auth import scope
from app.cameras.models import Camera, CameraStream
from app.events.models import Event
from app.license import features as F
from app.license import service as license
from app.eventstream.producers import ONLINE
from app.hierarchy.models import CameraPlacement, HierarchyLevel, HierarchyNode
from app.recordings.models import RecordingSegment, SegmentStatus
from utilities.common import utcnow


def valid_point(lat, lon) -> bool:
    if lat is None or lon is None:
        return False
    return -90 <= lat <= 90 and -180 <= lon <= 180 and not (lat == 0 and lon == 0)


def _ids(path: str) -> list[int]:
    return [int(x) for x in (path or "").strip("/").split("/") if x]


async def features() -> dict:
    visible = await scope.camera_q()
    cam_qs = Camera.all() if visible is None else Camera.filter(visible)
    cameras = {c["id"]: c for c in await cam_qs.values("id", "name", "enabled")}

    online: set[int] = set()
    if cameras:
        rows = await CameraStream.filter(camera_id__in=list(cameras)).values_list("camera_id", "status")
        online = {cid for cid, st in rows if st in ONLINE}

    placements = await CameraPlacement.filter(camera_id__in=list(cameras)).values(
        "camera_id", "node_id", "lat", "lon", "heading") if cameras else []

    levels = await HierarchyLevel.all().order_by("depth")
    geo_level_ids = [lv.id for lv in levels if lv.has_geo]
    geo_nodes = await HierarchyNode.filter(level_id__in=geo_level_ids).order_by("path") if geo_level_ids else []

    # every node the answer needs: geo nodes, the cameras' nodes, and all their ancestors (for paths and filters)
    placed_node_ids = {p["node_id"] for p in placements if p["node_id"] is not None}
    nodes = {n.id: n for n in geo_nodes}
    missing = placed_node_ids - set(nodes)
    if missing:
        nodes.update({n.id: n for n in await HierarchyNode.filter(id__in=list(missing))})
    ancestor_ids = {i for n in nodes.values() for i in _ids(n.path)} - set(nodes)
    names = {n.id: n.name for n in nodes.values()}
    ancestors = {n.id: n for n in await HierarchyNode.filter(id__in=list(ancestor_ids))} if ancestor_ids else {}
    names.update({i: n.name for i, n in ancestors.items()})

    out_cameras, per_node, unplaced, bad = [], {}, 0, 0
    placement_of = {p["camera_id"]: p for p in placements}
    for cid, cam in sorted(cameras.items(), key=lambda kv: (kv[1]["name"].lower(), kv[0])):
        p = placement_of.get(cid)
        node = nodes.get(p["node_id"]) if p and p["node_id"] is not None else None
        if node is not None:
            per_node[node.id] = per_node.get(node.id, 0) + 1
        point, source = None, None
        if p and (p["lat"] is not None or p["lon"] is not None):
            point, source = (p["lat"], p["lon"]), "own"
        elif node is not None and (node.lat is not None or node.lon is not None):
            point, source = (node.lat, node.lon), "node"
        if point is None:
            unplaced += 1
            continue
        if not valid_point(*point):
            unplaced += 1
            bad += 1
            continue
        out_cameras.append({
            "id": cid, "name": cam["name"], "lat": point[0], "lon": point[1],
            "heading": p["heading"] if p else None, "source": source,
            "node_id": node.id if node else None, "ancestors": _ids(node.path) if node else [],
            "state": "disabled" if not cam["enabled"] else ("online" if cid in online else "offline"),
        })

    out_nodes = []
    for n in geo_nodes:
        if not valid_point(n.lat, n.lon):
            continue
        if visible is not None and not per_node.get(n.id):
            continue  # a scoped user sees only the poles holding their cameras
        chain = _ids(n.path)
        out_nodes.append({
            "id": n.id, "level_id": n.level_id, "name": n.name, "code": n.code, "lat": n.lat, "lon": n.lon,
            "path": " / ".join(names.get(i, "?") for i in chain), "ancestors": chain[:-1],
            "cameras": per_node.get(n.id, 0),
        })

    # filter places: the non-geo nodes above what this answer shows
    shown_chain = {i for n in out_nodes for i in n["ancestors"]} | {i for c in out_cameras for i in c["ancestors"]}
    geo = set(geo_level_ids)
    every = {**nodes, **ancestors}
    places = sorted(
        ({"id": n.id, "level_id": n.level_id, "name": n.name, "code": n.code, "parent_id": n.parent_id}
         for i in shown_chain if (n := every.get(i)) is not None and n.level_id not in geo),
        key=lambda p: (p["name"].lower(), p["id"]))

    return {
        "levels": [{"id": lv.id, "key": lv.key, "name": lv.name, "depth": lv.depth, "has_geo": lv.has_geo}
                   for lv in levels],
        "places": places,
        "nodes": out_nodes, "cameras": out_cameras, "unplaced": unplaced, "bad_points": bad,
        "generated_at": utcnow(),
    }


PREFERRED_PROFILES = ("sub", "main")  # a small picture: the sub stream's frame is enough and cheaper to decode


async def thumbnails(camera_ids: list[int]) -> dict:
    """The newest recorded chunk of each visible camera (sub before main, then any profile) and an offset near its
    end. The node's preview-frame route turns that into a JPEG (the same frames as the playback timeline)."""
    visible = await scope.camera_q()
    wanted = sorted(set(camera_ids))
    qs = Camera.filter(id__in=wanted)
    ok = set(await (qs if visible is None else qs.filter(visible)).values_list("id", flat=True))
    items: dict[str, dict | None] = {}
    for cid in wanted:
        seg = None
        if cid in ok:
            for profile in PREFERRED_PROFILES:
                seg = await RecordingSegment.filter(
                    camera_id=cid, profile=profile, status=SegmentStatus.AVAILABLE).order_by("-start_time").first()
                if seg is not None:
                    break
            if seg is None:
                seg = await RecordingSegment.filter(
                    camera_id=cid, status=SegmentStatus.AVAILABLE).order_by("-start_time").first()
            if seg is not None:
                await seg.fetch_related("node")
        if seg is None:
            items[str(cid)] = None
            continue
        at_ms = max(0, seg.duration_ms - 2000)
        node = seg.node
        public = node.public_api_url if node.public_enabled and node.public_api_url else None
        items[str(cid)] = {"segment_id": str(seg.id), "node_id": seg.node_id, "node_url": node.api_url,
                           "node_public_url": public, "profile": seg.profile, "at_ms": at_ms,
                           "at": seg.start_time + timedelta(milliseconds=at_ms)}
    return {"items": items}


# ---------------------------------------------------------------- live status + events (docs/MAP_M2B_PLAN.md §2.1)
SNAPSHOT_SECONDS = 2.0  # many open maps polling at once share one read of the stream table
EVENT_MAX_AGE = timedelta(minutes=10)  # an event uploaded late (node backlog) is history, not a pulse
_snapshot: dict | None = None


async def _states() -> dict:
    """{at, state: {camera: online|offline|disabled}, since: {camera: last status change}} for every camera."""
    global _snapshot
    import time

    if _snapshot is not None and time.monotonic() - _snapshot["mono"] < SNAPSHOT_SECONDS:
        return _snapshot
    at = utcnow()
    enabled = dict(await Camera.all().values_list("id", "enabled"))
    online: set[int] = set()
    since: dict[int, object] = {}
    for cid, st, changed in await CameraStream.all().values_list("camera_id", "status", "status_changed_at"):
        if st in ONLINE:
            online.add(cid)
        if changed is not None and (since.get(cid) is None or changed > since[cid]):
            since[cid] = changed
    state = {cid: "disabled" if not on else ("online" if cid in online else "offline") for cid, on in enabled.items()}
    _snapshot = {"mono": time.monotonic(), "at": at, "state": state, "since": since}
    return _snapshot


async def activity(since) -> dict:
    snap = await _states()
    visible_q = await scope.camera_q()
    visible = None if visible_q is None else set(await Camera.filter(visible_q).values_list("id", flat=True))
    state = snap["state"] if visible is None else {c: s for c, s in snap["state"].items() if c in visible}
    offline = sorted(c for c, s in state.items() if s == "offline")
    disabled = sorted(c for c, s in state.items() if s == "disabled")
    if since is None:
        changed = [{"id": c, "state": state[c], "since": snap["since"].get(c)} for c in offline + disabled]
    else:
        changed = [{"id": c, "state": state[c], "since": t} for c, t in sorted(snap["since"].items())
                   if t > since and c in state]
    events = []
    if since is not None and license.entitlements().has(F.EVENTS):
        q = Event.filter(created_at__gt=since, start_time__gte=snap["at"] - EVENT_MAX_AGE)
        if visible is not None:
            q = q.filter(camera_id__in=list(visible) or [0])
        events = [{"id": e["id"], "camera_id": e["camera_id"], "type": e["type"], "label": e["label"],
                   "start": e["start_time"]}
                  for e in await q.order_by("-created_at").limit(200).values(
                      "id", "camera_id", "type", "label", "start_time")]
    # the snapshot's time, not now: a change made between the snapshot and now is reported on the next call
    return {"cursor": snap["at"], "states": {"offline": offline, "disabled": disabled}, "changed": changed,
            "events": events}


# ---------------------------------------------------------------- India state outlines (docs/MAP_M2D_PLAN.md §2.2)
_boundaries: dict = {"key": None, "data": None}


def _boundaries_path():
    from pathlib import Path

    from settings.settings import BASE_DIR, settings

    p = Path(settings.MAP_BOUNDARIES_FILE)
    return p if p.is_absolute() else BASE_DIR / p


def boundaries() -> dict | None:
    """{version, states, body, gz} of the installed outlines file, re-read when it changes; None = not installed."""
    import gzip
    import hashlib
    import json as _json

    path = _boundaries_path()
    try:
        st = path.stat()
    except OSError:
        return None
    key = (str(path), st.st_mtime_ns, st.st_size)
    if _boundaries["key"] != key:
        body = path.read_bytes()
        try:
            states = int(_json.loads(body).get("states") or 0)
        except ValueError:
            return None  # half-written / broken file: as if not installed
        _boundaries.update(key=key, data={"version": hashlib.sha1(body).hexdigest()[:12], "states": states,
                                          "body": body, "gz": gzip.compress(body, 6)})
    return _boundaries["data"]
