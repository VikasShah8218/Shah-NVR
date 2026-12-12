"""Turn existing changes into real-time events (docs/ESSI-Service-doc/42_EXTERNAL_EVENTS_SSE_PLAN.md §3).

Called by the code that already makes the change, after its own save. All of them only call `bus.publish`, which
never blocks and never raises.
"""

from __future__ import annotations

from typing import Any

from app.cameras.models import StreamStatus
from app.eventstream import bus

# a camera is online when one of its streams is in one of these states (same set as the external fleet status)
ONLINE = {StreamStatus.STREAMING, StreamStatus.RECORDING, StreamStatus.NOT_RECORDING, StreamStatus.SCHEDULED_OFF,
          StreamStatus.EVENT_STANDBY, StreamStatus.IDLE}


def _iso(dt) -> str | None:
    return dt.isoformat() if dt is not None else None


def _origin(source: str | None) -> str:
    """user / api / node: never the operator's or node's name."""
    return (source or "").split(":", 1)[0] or "unknown"


# ---------------------------------------------------------------- group "events"

def camera_event(e: Any, state: str, camera: Any = None) -> None:
    """A camera event was created (start), extended / changed (update) or closed (end)."""
    data = {"start": _iso(e.start_time), "end": _iso(e.end_time), "label": e.label, "origin": _origin(e.source)}
    if e.data:
        data["details"] = e.data
    bus.publish("events", e.type, camera if camera is not None else e.camera_id, data, state=state,
                event_id=e.id, at=e.end_time if state == "end" and e.end_time else e.start_time)


# ---------------------------------------------------------------- group "status"

def _camera_state(statuses: list[str]) -> tuple[bool, str]:
    """(online, recording state) of a camera from its streams' states."""
    s = {StreamStatus(x) if not isinstance(x, StreamStatus) else x for x in statuses}
    online = bool(s & ONLINE)
    if StreamStatus.RECORDING in s:
        rec = "recording"
    elif StreamStatus.EVENT_STANDBY in s:
        rec = "event_standby"
    elif StreamStatus.SCHEDULED_OFF in s:
        rec = "scheduled_off"
    else:
        rec = "not_recording" if online else "off"
    return online, rec


def stream_changes(before: dict[int, dict[str, str]], after: dict[int, dict[str, str]],
                   details: dict[int, str | None] | None = None) -> None:
    """Compare each camera's stream states ({camera: {profile: status}}) before and after a node report."""
    details = details or {}
    for cid, now in after.items():
        old = before.get(cid)
        if old is None or old == now:
            continue
        was_online, was_rec = _camera_state(list(old.values()))
        is_online, rec = _camera_state(list(now.values()))
        info = {"streams": {p: str(getattr(v, "value", v)) for p, v in now.items()}}
        if details.get(cid):
            info["detail"] = details[cid]
        if was_online != is_online:
            bus.publish("status", "camera.online" if is_online else "camera.offline", cid, info)
        if was_rec != rec:
            if rec == "recording":
                bus.publish("status", "recording.started", cid, {**info, "previous": was_rec})
            elif rec in ("scheduled_off", "event_standby"):
                bus.publish("status", f"recording.{rec}", cid, {**info, "previous": was_rec})
            elif was_rec == "recording":
                bus.publish("status", "recording.stopped", cid, {**info, "reason": rec})


def assignment_changed(camera_id: int, previous_node_id: int | None, node: Any, reason: str) -> None:
    if node is None:
        if previous_node_id is not None:
            bus.publish("status", "camera.unassigned", camera_id, {"reason": reason})
        return
    kind = "camera.moved" if previous_node_id is not None and previous_node_id != node.id else "camera.assigned"
    bus.publish("status", kind, camera_id, {"node": node.name, "reason": reason})


def camera_changed(camera: Any, kind: str, changed: list[str] | None = None) -> None:
    """kind: added | updated | removed | enabled | disabled. Never sends addresses or logins."""
    data: dict = {"kind": getattr(camera, "kind", None)}
    if changed:
        data["fields"] = sorted(f for f in changed if f not in ("username", "password"))
    bus.publish("status", f"camera.{kind}", camera, data)
