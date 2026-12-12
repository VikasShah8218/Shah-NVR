"""Real-time event bus for API clients (docs/ESSI-Service-doc/42_EXTERNAL_EVENTS_SSE_PLAN.md §4).

Producers (the existing code) call `publish()` after their own save. It never blocks and never raises: the event is
put on an in-memory queue, and one background task saves it (the row id becomes the SSE event id), keeps it in the
replay ring buffer and hands it to every open SSE connection that wants it.

Noise control happens in `publish()`: motion starts closer than SSE_MOTION_MIN_GAP_SECONDS per camera are dropped
(with their update / end), and a camera whose online / recording state flaps faster than SSE_STATUS_MIN_GAP_SECONDS
sends only its latest state.

Central runs in one process (main.py `uvicorn.run`), so the bus is in process. Several workers would need
PostgreSQL LISTEN/NOTIFY on the log table (plan §4); not built.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.eventstream.models import EventLog
from settings.settings import settings
from utilities.common import utcnow

logger = logging.getLogger("central.eventstream")

GROUPS = ("events", "status", "system", "integrations")
CAMERA_GROUPS = ("events", "status")  # every event has a camera; the client sees only its own cameras
QUEUE_MAX = 20000  # publish backlog before the worker; beyond it events are dropped (logged)
REPLAY_DB_MAX = 5000  # events sent from the log table on one reconnect
SUPPRESSED_MAX = 10000

SEVERITY = {
    "tamper": "high", "video_loss": "high", "intrusion": "high", "line_crossing": "high", "digital_input": "high",
    "object_left": "high", "audio_alarm": "medium", "loitering": "medium", "person": "medium", "counting": "low",
    "manual": "medium", "api": "medium", "motion": "low", "video_restored": "info",
    "camera.offline": "high", "camera.online": "info", "recording.stopped": "high", "recording.started": "info",
    "recording.scheduled_off": "info", "recording.event_standby": "info", "camera.unassigned": "high",
    "camera.moved": "medium", "camera.assigned": "info", "camera.removed": "medium", "camera.disabled": "medium",
}
# status types that describe one state of the camera; a flapping camera sends only its latest one
_STATE_PAIRS = {"camera.online": "online", "camera.offline": "online",
                "recording.started": "recording", "recording.stopped": "recording",
                "recording.scheduled_off": "recording", "recording.event_standby": "recording"}


@dataclass(eq=False)
class Subscriber:
    """One open SSE connection."""

    client_id: int
    groups: frozenset[str]
    scope: set[int] | None  # cameras this client may see; None = all
    cameras: set[int] | None = None  # ?cameras= filter
    types: set[str] | None = None  # ?types= filter
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(settings.SSE_QUEUE_MAX))
    overflow: bool = False
    sent: int = 0

    def wants(self, ev: dict) -> bool:
        if ev["group"] not in self.groups:
            return False
        if self.types and ev["type"] not in self.types:
            return False
        cam = ev.get("camera")
        cid = cam["id"] if cam else None
        if cid is None:
            return ev["group"] not in CAMERA_GROUPS and not self.cameras
        if self.scope is not None and cid not in self.scope:
            return False
        return self.cameras is None or cid in self.cameras


# ---------------------------------------------------------------- state

_queue: asyncio.Queue | None = None
_worker: asyncio.Task | None = None
_buffer: deque = deque(maxlen=max(100, settings.SSE_REPLAY_EVENTS))
_subs: set[Subscriber] = set()
_names: dict[int, tuple[float, dict | None]] = {}  # camera id -> (cached at, camera dict)
_motion_last: dict[tuple[int, str], float] = {}
_suppressed: OrderedDict[int, None] = OrderedDict()  # event ids whose start was debounced
_state_last: dict[tuple[int, str], tuple[float, str]] = {}  # (camera, pair) -> (sent at, type)
_state_pending: dict[tuple[int, str], dict] = {}
stats = {"published": 0, "dropped": 0, "debounced": 0, "collapsed": 0, "failed": 0}


def camera_ref(camera: Any) -> dict | None:
    """{id, name} from a Camera, a dict or None. The ESSI name is the camera name (external key until #189)."""
    if camera is None:
        return None
    if isinstance(camera, dict):
        return {"id": camera["id"], "name": camera.get("name")}
    if isinstance(camera, int):
        return {"id": camera, "name": None}
    return {"id": camera.id, "name": camera.name}


def publish(group: str, type_: str, camera: Any = None, data: dict | None = None, *, state: str | None = None,
            event_id: int | None = None, at: datetime | None = None, severity: str | None = None) -> None:
    """Queue one event. Never blocks, never raises."""
    try:
        if not settings.SSE_ENABLED or _queue is None:
            return
        ev = {"group": group, "type": type_, "time": (at or utcnow()).isoformat(), "camera": camera_ref(camera),
              "state": state, "event_id": event_id, "severity": severity or SEVERITY.get(type_, "info"),
              "data": data or {}}
        if _debounced(ev) or _collapsed(ev):
            return
        _put(ev)
    except Exception:  # noqa: BLE001 - publishing must never break the producer
        logger.exception("Event publish failed (%s %s)", group, type_)


def _put(ev: dict) -> None:
    assert _queue is not None
    try:
        _queue.put_nowait(ev)
        stats["published"] += 1
    except asyncio.QueueFull:
        stats["dropped"] += 1
        logger.warning("Event bus full: %s %s dropped", ev["group"], ev["type"])


def _debounced(ev: dict) -> bool:
    if ev["group"] != "events" or ev["camera"] is None:
        return False
    eid = ev["event_id"]
    if eid is not None and eid in _suppressed:
        if ev["state"] == "end":
            _suppressed.pop(eid, None)
        stats["debounced"] += 1
        return True
    if ev["type"] != "motion" or ev["state"] != "start":
        return False
    key, now = (ev["camera"]["id"], ev["type"]), time.monotonic()
    last = _motion_last.get(key)
    if last is not None and now - last < settings.SSE_MOTION_MIN_GAP_SECONDS:
        if eid is not None:
            _suppressed[eid] = None
            while len(_suppressed) > SUPPRESSED_MAX:
                _suppressed.popitem(last=False)
        stats["debounced"] += 1
        return True
    _motion_last[key] = now
    return False


def _collapsed(ev: dict) -> bool:
    pair = _STATE_PAIRS.get(ev["type"])
    if ev["group"] != "status" or pair is None or ev["camera"] is None:
        return False
    key, now = (ev["camera"]["id"], pair), time.monotonic()
    last = _state_last.get(key)
    if last is not None and now - last[0] < settings.SSE_STATUS_MIN_GAP_SECONDS:
        _state_pending[key] = ev  # sent later if it is still the latest state
        stats["collapsed"] += 1
        return True
    _state_pending.pop(key, None)
    _state_last[key] = (now, ev["type"])
    return False


def flush_pending(now: float | None = None) -> None:
    """Send held status states whose quiet time is over (only when they differ from the last one sent)."""
    now = now if now is not None else time.monotonic()
    for key in list(_state_pending):
        last = _state_last.get(key)
        if last is not None and now - last[0] < settings.SSE_STATUS_MIN_GAP_SECONDS:
            continue
        ev = _state_pending.pop(key)
        if last is not None and last[1] == ev["type"]:
            continue  # flapped back to what the clients already have
        _state_last[key] = (now, ev["type"])
        _put(ev)


# ---------------------------------------------------------------- worker

async def _camera(ev: dict) -> None:
    cam = ev["camera"]
    if cam is None or cam.get("name"):
        return
    hit = _names.get(cam["id"])
    if hit is None or time.monotonic() - hit[0] > 60:
        from app.cameras.models import Camera

        row = await Camera.get_or_none(id=cam["id"]).values("id", "name")
        hit = (time.monotonic(), row)
        _names[cam["id"]] = hit
    if hit[1]:
        cam["name"] = hit[1]["name"]


def frame(ev: dict) -> str:
    """The SSE frame of an event: built once, shared by every connection."""
    text = ev.get("_frame")
    if text is None:
        body = {k: v for k, v in ev.items() if not k.startswith("_")}
        text = f"id: {ev['id']}\nevent: {ev['type']}\ndata: {json.dumps(body, separators=(',', ':'))}\n\n"
        ev["_frame"] = text
    return text


async def deliver(ev: dict) -> None:
    """Save, buffer and fan out one event (the worker; tests call it directly)."""
    await _camera(ev)
    stored = {k: v for k, v in ev.items() if not k.startswith("_")}
    row = await EventLog.create(group=ev["group"], type=ev["type"], camera_id=(ev["camera"] or {}).get("id"),
                                time=datetime.fromisoformat(ev["time"]), payload=stored)
    ev = {"id": row.id, **stored}
    _buffer.append(ev)
    for sub in list(_subs):
        if sub.overflow or not sub.wants(ev):
            continue
        try:
            sub.queue.put_nowait(ev)
        except asyncio.QueueFull:
            sub.overflow = True  # the connection closes; the client reconnects with Last-Event-ID


async def _run() -> None:
    assert _queue is not None
    while True:
        try:
            ev = await asyncio.wait_for(_queue.get(), timeout=1.0)
        except TimeoutError:
            flush_pending()
            continue
        try:
            await deliver(ev)
        except asyncio.CancelledError:
            raise
        except Exception:
            stats["failed"] += 1
            logger.exception("Event %s %s not delivered", ev.get("group"), ev.get("type"))
        if _state_pending:
            flush_pending()


async def start() -> None:
    """Start the worker and refill the replay buffer from the log (after a restart)."""
    global _queue, _worker
    _queue = asyncio.Queue(QUEUE_MAX)
    if not settings.SSE_ENABLED:
        return
    try:
        rows = await EventLog.all().order_by("-id").limit(_buffer.maxlen or 0)
        for r in reversed(rows):
            _buffer.append({"id": r.id, **r.payload})
    except Exception:  # noqa: BLE001 - a missing table must not stop central
        logger.exception("Event log not readable; replay starts empty")
    _worker = asyncio.create_task(_run(), name="eventstream")


async def stop() -> None:
    global _worker, _queue
    if _worker is not None:
        _worker.cancel()
        try:
            await _worker
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
    _worker, _queue = None, None


def reset_state() -> None:
    """Tests: forget everything kept in memory."""
    _buffer.clear()
    _subs.clear()
    _names.clear()
    _motion_last.clear()
    _suppressed.clear()
    _state_last.clear()
    _state_pending.clear()
    for k in stats:
        stats[k] = 0


# ---------------------------------------------------------------- connections

def subscribe(sub: Subscriber) -> None:
    _subs.add(sub)


def unsubscribe(sub: Subscriber) -> None:
    _subs.discard(sub)


def connections() -> list[Subscriber]:
    return list(_subs)


def latest_id() -> int:
    return _buffer[-1]["id"] if _buffer else 0


async def replay(sub: Subscriber, after: int) -> tuple[list[dict], bool]:
    """Events after id `after` that this connection wants, and whether some were lost (older than the history,
    or an id from another database): the client then reads the history endpoint or starts fresh."""
    newest = latest_id()
    if newest and after > newest:
        return [], True
    if _buffer and after >= _buffer[0]["id"] - 1:
        return [ev for ev in _buffer if ev["id"] > after and sub.wants(ev)], False
    oldest = await EventLog.all().order_by("id").first()
    if oldest is None:
        return [], after > 0
    if after > (await EventLog.all().order_by("-id").first()).id:  # type: ignore[union-attr]
        return [], True
    rows = await EventLog.filter(id__gt=after, group__in=list(sub.groups)).order_by("id").limit(REPLAY_DB_MAX)
    out = [ev for ev in ({"id": r.id, **r.payload} for r in rows) if sub.wants(ev)]
    return out, after < oldest.id - 1 or len(rows) >= REPLAY_DB_MAX


async def prune_tick(now: datetime | None = None) -> None:
    cut = (now or utcnow()) - timedelta(hours=settings.SSE_HISTORY_HOURS)
    removed = await EventLog.filter(time__lt=cut).delete()
    if removed:
        logger.info("Deleted %s real-time event(s) older than %s h", removed, settings.SSE_HISTORY_HOURS)
