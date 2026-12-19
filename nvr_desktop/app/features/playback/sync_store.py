"""SyncStore (QML singleton `Sync`): synchronized multi-camera playback, 2-6 cameras on one master clock.

Port of nvr_client useSyncPlayback.ts + SyncTile.tsx + SyncGrid.tsx (docs/SYNC_PLAYBACK_PLAN.md,
docs/DESKTOP_PARITY_IMPLEMENTATION.md step 4). The maths lives in sync_clock.py.

* One master clock T (wall ms) anchored to the monotonic clock: play / pause / speed / seek re-anchor it.
* Every 250 ms on the GUI thread (QTimer, never from an mpv callback) `_tick` steers each visible tile's player:
  in a recording gap -> paused ("No recording · next at ..."); else compare `wallClockMs()` with T: seek, nudge the
  speed +-10 % or play at the clock's speed (drift_action). Right after a start / play / seek / speed change ("armed")
  a loading tile holds the clock up to 3 s; a stall in the middle of playing never holds (web `ea5f226b`: at 8x / 16x
  six keyframe tiles stall often, and holding for each made the clock crawl at ~1x while 16x was shown).
* Keyframes only at 8x / 16x, playing or paused (a pause must not reload six playlists); a frame step switches to
  the full playlist until the next play or speed change. `ended` = stopped by itself at the end of the recordings.
* A tile's playlist is built from T to the end of the day (or now) and rebuilt only on start, a seek outside it, or
  its end (today) - never per tick.
* Tiles that the layout hides are `suspended` (paused, no decoding). The page hidden = all suspended.
* `Playback` stays the single-camera store: the focused (★) camera is `Playback.cameraId`, so markers, events,
  bookmarks, exports and chunks follow ★. A `Playback.seek` (events / bookmarks / chunks) moves the sync clock.
* Back to one camera -> `Playback.openAt(camera, "", T)`: single mode goes on at the same moment.

QML players register per tile slot (`registerTile(index, player)`); slot i shows camera `order[i]`.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import partial

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from app.core.context import AppContext
from app.core.store import BaseStore
from app.features.playback.sync_clock import (
    LAYOUT_TITLES, LAYOUTS, MAX_SYNC_CAMERAS, Arrangement, ClockAnchor, Range, arrange, clock_at, drift_action,
    enlarged, heavy_warning, next_recorded, next_recorded_any, reanchor, recorded_at, trick_drift_action,
)
from app.features.playback.timeline import DAY, local_midnight, merge_ranges
from app.features.playback.transport import RATES, uses_trick

logger = logging.getLogger(__name__)

TICK_MS = 250
HOLD_LIMIT_MS = 3000       # a loading tile holds the others at most this long
HOLD_ARM_MIN_MS = 600      # the arm (holds allowed) ends once no tile has loaded for this long after it
RELOAD_THROTTLE_MS = 3000  # a tile's playlist is rebuilt at most this often
SEEK_SETTLE_MS = 800       # after a seek, let the tile land before judging its drift again
SCRUB_SETTLE_MS = 200      # ... while the playhead is dragged (keyframes-only seeks are cheap: follow the mouse)
PLAYLIST_LEAD_MS = 2000    # playlists start a little before T so the first seek lands inside
END_MARGIN_MS = 1000       # T this close to a playlist's end -> rebuild from T (today)
TIMELINE_POLL_S = 30
SEEK_LEAD_S = 0.4          # a seek while playing lands this late (measured): aim ahead by lead x speed
LIVE_EDGE_MS = 150_000     # today: a camera whose last chunk ended this recently is still recording
EDGE_POLL_MS = 5000        # timeline reload while waiting for the newest chunk
MAX_GOP_MS = 12_000        # keyframes only: a longer step of the keyframe on screen is a jump (seek / drag), not a GOP
STEP_MAX_JUMP_MS = 5000    # a frame step that moves the ★ tile further than this is a bad mpv position
DEFAULT_FRAME_MS = 40.0


def _utc(ms: float) -> datetime:
    return datetime.fromtimestamp(ms / 1000, timezone.utc)


@dataclass
class _Cam:
    ranges: list[Range] | None = None   # None = timeline not loaded (unknown is never a gap)
    profile: str = "main"
    access: str = "lan"
    has_audio: bool = False
    url: str = ""
    trick_url: str = ""                 # the same range, keyframes only (above 4x)
    gop_ms: float = 0.0                 # keyframes-only: smallest keyframe step seen (0 = unknown)
    last_wall: float = 0.0
    play_from: float = 0.0
    play_to: float = 0.0
    built_at: float = -1e18
    eof: bool = False
    seek_at: float = -1e18
    state: str = "idle"                 # idle | loading | playing | gap | error
    edge: bool = False                  # gap = past the newest uploaded chunk, more is coming (today)
    next_at: float = 0.0
    error: str = ""
    extra: dict = field(default_factory=dict)


class SyncStore(BaseStore):
    changed = Signal()          # order / focus / layout / cells / enlarged / listen
    tilesChanged = Signal()
    clockChanged = Signal()     # playing / speed / started / waitingFor
    displayChanged = Signal()   # displayT (4 Hz)
    lanesChanged = Signal()
    heavyChanged = Signal()

    def __init__(self, ctx: AppContext, cameras, nodes, playback, parent=None,
                 mono_ms=None, wall_ms=None):
        super().__init__(ctx, parent)
        self._cameras, self._nodes, self._playback = cameras, nodes, playback
        self._mono = mono_ms or (lambda: time.monotonic() * 1000)
        self._wall = wall_ms or (lambda: time.time() * 1000)
        self._order: list[int] = []
        self._focus = 0
        self._layout = "auto"
        self._enlarged = 0
        self._listen = False
        self._want_playing = False
        self._started = False
        self._scrubbing = False         # the playhead is dragged: tiles show keyframes (paused clock)
        self._scrub_resume = False
        self._anchor = ClockAnchor(wall=0.0, perf=self._mono())
        self._day = playback.day if playback is not None else local_midnight(self._wall())
        self._cams: dict[int, _Cam] = {}
        self._slots: dict[int, QObject] = {}       # tile index -> player
        self._eof_slots: dict[int, object] = {}    # tile index -> connected eof callback
        self._nudging: set[int] = set()
        self._hold_since: float | None = None
        self._ignored: set[int] = set()
        self._armed_at: float | None = None   # set by a start / play / seek / speed change: loading tiles may hold
        self._exact = False                   # full playlists while paused at 8x / 16x (after a frame step)
        self._ended = False                   # stopped by itself at the end of the recordings / now
        self._last_trick = False
        self._waiting_for = ""
        self._display_t = 0.0
        self._heavy = ""
        self._tiles: list[dict] = []
        self._arr = Arrangement(16 / 9, (), ())
        self._page_shown = False
        self._seen_play_from = 0.0
        self._step_from = 0.0
        self._frame_ms = DEFAULT_FRAME_MS
        self._edge_polled = -1e18
        self._new_players = 0
        self._page_refs = 0             # PlaybackPage instances shown (a reload creates the new before deleting the old)

        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._on_timer)
        self._poll = QTimer(self)
        self._poll.setInterval(TIMELINE_POLL_S * 1000)
        self._poll.timeout.connect(self._poll_timelines)
        self._step_timer = QTimer(self)
        self._step_timer.setSingleShot(True)
        self._step_timer.setInterval(250)
        self._step_timer.timeout.connect(self._after_step)

        if playback is not None:
            playback.selectionChanged.connect(self._on_playback_selection)
            playback.playChanged.connect(self._on_playback_play)
        if cameras is not None:
            cameras.camerasChanged.connect(self._refresh_tiles)

    # ================================================================== helpers
    def _is_active(self) -> bool:
        return len(self._order) >= 2

    def _name(self, camera_id: int) -> str:
        row = self._cameras.byId(camera_id) if self._cameras is not None else None
        return (row or {}).get("name") or f"Camera {camera_id}"

    def _profile_for(self, camera_id: int) -> str:
        row = self._cameras.byId(camera_id) if self._cameras is not None else None
        streams = (row or {}).get("streams") or []
        recorded = [s["profile"] for s in streams if s.get("record")]
        if "main" in recorded or not streams:
            return "main"
        return recorded[0] if recorded else streams[0]["profile"]

    def _end_limit(self) -> float:
        return min(self._day + DAY, self._wall())

    def _t(self, now: float | None = None) -> float:
        return clock_at(self._anchor, self._mono() if now is None else now)

    def _set_anchor(self, **change) -> None:
        self._anchor = reanchor(self._anchor, self._mono(), **change)
        self._set_display(self._anchor.wall)

    def _set_display(self, t: float) -> None:
        t = round(t)
        if t != self._display_t:
            self._display_t = t
            self.displayChanged.emit()

    def _compute_arrangement(self) -> None:
        arr = arrange(self._order, self._focus or None, self._layout)
        if self._enlarged and self._enlarged in self._order:
            arr = enlarged(arr, self._enlarged)
        self._arr = arr

    def _layout_changed(self) -> None:
        self._compute_arrangement()
        self.changed.emit()
        self._refresh_tiles()
        self._apply_visibility()

    def _visible_ids(self) -> list[int]:
        return [c.camera_id for c in self._arr.cells]

    def _player_for(self, camera_id: int):
        if camera_id not in self._order:
            return None
        return self._slots.get(self._order.index(camera_id))

    def _start_timers(self) -> None:
        if self._is_active() and self._page_shown:
            if not self._timer.isActive():
                self._timer.start()
            if not self._poll.isActive():
                self._poll.start()
        else:
            self._timer.stop()
            self._poll.stop()

    def _apply_visibility(self) -> None:
        """Hidden tiles (layout / enlarge / page hidden) are suspended: paused, no decoding."""
        visible = set(self._visible_ids()) if self._page_shown else set()
        for index, player in list(self._slots.items()):
            cid = self._order[index] if index < len(self._order) else 0
            want = cid not in visible
            try:
                if bool(player.suspended) != want:
                    player.suspended = want
            except RuntimeError:  # the QML player is gone
                self._slots.pop(index, None)

    # ================================================================== cameras
    def _reset(self) -> None:
        self._timer.stop()
        self._poll.stop()
        self._order, self._focus, self._enlarged = [], 0, 0
        self._cams.clear()
        self._nudging.clear()
        self._ignored.clear()
        self._hold_since = None
        self._armed_at = None
        self._exact = self._ended = False
        self._started = self._want_playing = self._scrubbing = False
        self._waiting_for, self._heavy = "", ""
        self._anchor = ClockAnchor(wall=0.0, perf=self._mono())
        if self._cameras is not None:
            self._cameras.track("sync", [])
        self._compute_arrangement()

    def _begin(self, ids: list[int], focus: int) -> None:
        self._order = ids
        self._focus = focus
        self._day = self._playback.day if self._playback is not None else self._day
        self._seen_play_from = self._playback.playFrom if self._playback is not None else 0.0
        for cid in ids:
            self._cams.setdefault(cid, _Cam(profile=self._profile_for(cid)))
        if self._cameras is not None:
            self._cameras.track("sync", ids)
        for cid in ids:
            self._load_timeline(cid)
        self._layout_changed()
        self.lanesChanged.emit()
        self.clockChanged.emit()
        self._start_timers()

    @Slot(int)
    def addCamera(self, camera_id: int) -> None:
        camera_id = int(camera_id)
        if not camera_id:
            return
        if not self._is_active():
            current = self._playback.cameraId if self._playback is not None else 0
            if not current or current == camera_id:
                if self._playback is not None and not current:
                    self._playback.setCamera(camera_id)  # nothing open yet: just open it
                return
            playhead = self._playback.playhead if self._playback is not None else 0.0
            self._begin([current, camera_id], current)
            if playhead > 0:  # single mode was playing: go on at the same moment
                self._start_at(playhead)
            return
        if camera_id in self._order or len(self._order) >= MAX_SYNC_CAMERAS:
            return
        self._order = [*self._order, camera_id]
        self._cams.setdefault(camera_id, _Cam(profile=self._profile_for(camera_id)))
        if self._cameras is not None:
            self._cameras.track("sync", self._order)
        self._load_timeline(camera_id)
        self._layout_changed()
        self.lanesChanged.emit()

    @Slot(int)
    def removeCamera(self, camera_id: int) -> None:
        if camera_id not in self._order:
            return
        t = self._t() if self._started else 0.0
        self._order = [c for c in self._order if c != camera_id]
        self._cams.pop(camera_id, None)
        if self._enlarged == camera_id:
            self._enlarged = 0
        if len(self._order) <= 1:
            last = self._order[0] if self._order else 0
            playing = self._want_playing
            self._reset()
            self.changed.emit()
            self.lanesChanged.emit()
            self.clockChanged.emit()
            self._refresh_tiles()
            if last and self._playback is not None:
                self._playback.openAt(last, "", t)  # single mode goes on at the same moment
                self._seen_play_from = self._playback.playFrom
            logger.debug("sync playback ended (was playing: %s)", playing)
            return
        if self._focus == camera_id:
            self._focus = self._order[0]
            self._focus_playback()
        if self._cameras is not None:
            self._cameras.track("sync", self._order)
        self._layout_changed()
        self.lanesChanged.emit()

    @Slot(int)
    def setFocus(self, camera_id: int) -> None:
        if camera_id in self._order and camera_id != self._focus:
            self._focus = camera_id
            self._focus_playback()
            self._layout_changed()

    def _focus_playback(self) -> None:
        """★ is Playback's camera: markers, events, bookmarks, exports and chunks follow it."""
        if self._playback is not None and self._playback.cameraId != self._focus:
            self._playback.setCamera(self._focus)
            self._seen_play_from = self._playback.playFrom

    @Slot(int, int)
    def swap(self, a: int, b: int) -> None:
        if a in self._order and b in self._order and a != b:
            i, j = self._order.index(a), self._order.index(b)
            order = list(self._order)
            order[i], order[j] = order[j], order[i]
            self._order = order
            for cid in (a, b):  # the slots' players now show another camera: new playlist from T
                cam = self._cams.get(cid)
                if cam:
                    cam.url, cam.built_at = "", -1e18
            self._nudging.clear()
            self._layout_changed()
            self.lanesChanged.emit()

    @Slot(str)
    def setLayout(self, layout: str) -> None:
        if layout in LAYOUTS and layout != self._layout:
            self._layout = layout
            self._enlarged = 0
            self._layout_changed()

    @Slot(int)
    def toggleEnlarge(self, camera_id: int) -> None:
        self._enlarged = 0 if self._enlarged == camera_id or camera_id not in self._order else camera_id
        self._layout_changed()

    @Slot()
    def clearEnlarge(self) -> None:
        if self._enlarged:
            self._enlarged = 0
            self._layout_changed()

    @Slot(bool)
    def setListen(self, on: bool) -> None:
        if bool(on) != self._listen:
            self._listen = bool(on)
            self.changed.emit()
            self._refresh_tiles()

    @Slot()
    def clear(self) -> None:
        """Leave sync mode without touching Playback (another page opens one camera)."""
        if self._order:
            self._reset()
            self.changed.emit()
            self.lanesChanged.emit()
            self.clockChanged.emit()
            self._refresh_tiles()

    @Slot("QVariantList", float)
    def openMany(self, ids, t_ms: float) -> None:
        """From another page (Live "Playback these cameras"): first 6 unique cameras, ★ = first, start at t."""
        unique: list[int] = []
        for raw in ids or []:
            cid = int(raw)
            if cid and cid not in unique:
                unique.append(cid)
        unique = unique[:MAX_SYNC_CAMERAS]
        if not unique:
            return
        self._reset()
        if self._playback is not None:
            if len(unique) == 1:
                self._playback.openAt(unique[0], "", t_ms)
                self.changed.emit()
                self._refresh_tiles()
                return
            if t_ms > 0:
                self._playback.setDay(t_ms)
            self._playback.setCamera(unique[0])
        self._begin(unique, unique[0])
        if t_ms > 0:
            self._start_at(t_ms)

    # ================================================================== clock
    def _start_at(self, t_ms: float) -> None:
        """A new start (timeline click, open from Live): jump there and play."""
        t = max(self._day, min(t_ms, self._end_limit()))
        self._anchor = ClockAnchor(wall=t, perf=self._mono(), speed=self._anchor.speed, playing=True)
        self._want_playing = True
        self._started = True
        self._arm()
        self._ended = False
        self._set_display(t)
        self.clockChanged.emit()

    @Slot(float)
    def startAt(self, t_ms: float) -> None:
        if self._is_active():
            self._start_at(t_ms)
            self._tick()

    @Slot()
    def play(self) -> None:
        if not self._is_active():
            return
        if not self._started:
            self._start_at(self._display_t or self._day)
            return
        if self._t() >= self._end_limit() - 500:
            return
        self._want_playing = True
        self._arm()
        self._exact = self._ended = False
        self._set_anchor(playing=True)
        self.clockChanged.emit()

    @Slot()
    def pause(self) -> None:
        self._want_playing = False
        self._hold_since = None
        self._set_anchor(playing=False)
        self.clockChanged.emit()

    def _arm(self) -> None:
        """Loading tiles may hold the clock again (a fresh start: each gets its HOLD_LIMIT_MS once)."""
        self._armed_at = self._mono()
        self._hold_since = None
        self._ignored.clear()

    @Slot()
    def toggle(self) -> None:
        self.pause() if self._want_playing else self.play()

    @Slot(float)
    def seek(self, t_ms: float) -> None:
        if not self._is_active():
            return
        if not self._started:
            self._start_at(t_ms)
            return
        self._arm()
        if self._ended:
            self._ended = False
            self.clockChanged.emit()
        self._set_anchor(wall=max(self._day, min(t_ms, self._end_limit())))
        self._tick()

    # ------------------------------------------------------------------ playhead drag (scrubbing)
    @Slot()
    def scrubStart(self) -> None:
        """The playhead is grabbed: the clock pauses and every tile switches to its keyframes-only playlist."""
        if not (self._is_active() and self._started) or self._scrubbing:
            return
        self._scrubbing = True
        self._scrub_resume = self._want_playing
        self._want_playing = False
        self._set_anchor(playing=False)
        self.clockChanged.emit()
        self._tick()

    @Slot(float)
    def scrubTo(self, t_ms: float) -> None:
        if self._scrubbing:
            self.seek(t_ms)

    @Slot(float)
    def scrubEnd(self, t_ms: float) -> None:
        """Released: exact frames again (normal playlists, rebuilt at once when T left their range), playing again
        if it was playing before the drag."""
        if not self._scrubbing:
            return
        self._scrubbing = False
        for cam in self._cams.values():
            cam.built_at = -1e18
        self.seek(t_ms)
        if self._scrub_resume:
            self.play()
        else:
            self.clockChanged.emit()
        self._tick()

    @Slot(float)
    def seekBy(self, seconds: float) -> None:
        if self._started:
            self.seek(self._t() + seconds * 1000)

    @Slot(float)
    def setSpeed(self, speed: float) -> None:
        if speed in RATES and speed != self._anchor.speed:
            self._arm()
            self._exact = False
            self._set_anchor(speed=float(speed))
            self.clockChanged.emit()

    @Slot(int)
    def stepFrame(self, frames: int) -> None:
        """Pause and move one frame. Forward: the ★ tile steps one exact frame (mpv frame-step), the clock takes its
        time and the others follow. Backward: mpv's frame-back-step on our HLS playlists reports bogus positions
        (measured 2026-11-30), so the clock moves back one frame time and every tile seeks there exactly."""
        player = self._player_for(self._focus)
        if player is None or not self._started:
            return
        self.pause()
        if not self._exact and uses_trick(self._anchor.speed):
            # 8x / 16x: the tiles show keyframes only. Exact frames need the full playlist (one reload per tile), so
            # this step moves the clock one frame time and every tile seeks there exactly once reloaded
            self._exact = True
            self.clockChanged.emit()
            self._set_anchor(wall=max(self._day, self._t() + frames * self._frame_ms), playing=False)
            self._tick()
            return
        if frames < 0:
            self._set_anchor(wall=max(self._day, self._t() - self._frame_ms), playing=False)
            self._tick()
            return
        self._step_from = self._t()
        try:
            player.frameStep()
        except RuntimeError:
            return
        cam = self._cams.get(self._focus)
        if cam:
            cam.seek_at = self._mono()  # don't pull the ★ tile back to T while it steps
        self._step_timer.start()

    @Slot()
    def _after_step(self) -> None:
        player = self._player_for(self._focus)
        if player is None:
            return
        try:
            wall = float(player.wallClockMs())
        except RuntimeError:
            return
        moved = wall - self._step_from
        if 0 < moved <= STEP_MAX_JUMP_MS:
            if moved < 200:
                self._frame_ms = moved  # remember the frame time for backward steps
        else:
            wall = self._step_from + self._frame_ms  # bad position: one frame time, every tile seeks exactly
        self._set_anchor(wall=wall, playing=False)
        self._tick()

    # ================================================================== tiles (from QML)
    @Slot(int, QObject)
    def registerTile(self, index: int, player) -> None:
        if player is None:
            return
        self.unregisterTile(index)
        self._slots[index] = player
        signal = getattr(player, "eofReached", None)
        if signal is not None:
            callback = partial(self._on_eof, index)
            signal.connect(callback)
            self._eof_slots[index] = callback
        self._apply_visibility()

    @Slot(int)
    def unregisterTile(self, index: int) -> None:
        player = self._slots.pop(index, None)
        callback = self._eof_slots.pop(index, None)
        if player is not None and callback is not None:
            try:
                player.eofReached.disconnect(callback)
            except (RuntimeError, TypeError):
                pass
        if index < len(self._order):
            self._nudging.discard(self._order[index])

    def _on_eof(self, index: int) -> None:
        if index < len(self._order):
            cam = self._cams.get(self._order[index])
            if cam:
                cam.eof = True

    @Slot(bool)
    def setPageShown(self, shown: bool) -> None:
        """Counted: when the page Loader reloads, the new page says "shown" before the old one says "hidden"."""
        self._page_refs = max(0, self._page_refs + (1 if shown else -1))
        self._page_shown = self._page_refs > 0
        self._apply_visibility()
        self._start_timers()

    # ================================================================== Playback store events
    def _on_playback_selection(self) -> None:
        pb = self._playback
        if not self._is_active():
            return
        if pb.day != self._day:  # new day: stop, reload every timeline, wait for a timeline click
            self._day = pb.day
            self._started = self._want_playing = False
            self._anchor = ClockAnchor(wall=self._day, perf=self._mono())
            self._set_display(0)
            for cid, cam in self._cams.items():
                cam.ranges, cam.url, cam.eof, cam.state = None, "", False, "idle"
                self._load_timeline(cid)
            self.clockChanged.emit()
            self.lanesChanged.emit()
            self._refresh_tiles()
        if pb.cameraId and pb.cameraId != self._focus:
            if pb.cameraId in self._order:
                self.setFocus(pb.cameraId)
            elif len(self._order) < MAX_SYNC_CAMERAS:  # e.g. a bookmark of another camera
                self.addCamera(pb.cameraId)
                self.setFocus(pb.cameraId)
        self._seen_play_from = pb.playFrom

    def _on_playback_play(self) -> None:
        """Events / bookmarks / chunks call Playback.seek: in sync mode that moves the master clock."""
        pb = self._playback
        if not self._is_active():
            self._seen_play_from = pb.playFrom
            return
        if pb.playFrom and pb.playFrom != self._seen_play_from:
            self._seen_play_from = pb.playFrom
            if self._started:
                self.seek(pb.playFrom)
            else:
                self._start_at(pb.playFrom)

    # ================================================================== timelines
    def _load_timeline(self, camera_id: int) -> None:
        day = self._day
        profile = self._cams[camera_id].profile if camera_id in self._cams else "main"

        def load():
            timeline = self.api.timeline(camera_id, profile, _utc(day), _utc(day + DAY)).to_qml()
            segments = timeline.get("segments", [])
            node_ids = {s.get("node_id") for s in segments if s.get("node_id")}
            access = "public" if any(self._nodes.access(n) == "public" for n in node_ids) else "lan"
            return merge_ranges(segments), access, any(s.get("audio_codec") for s in segments)

        def apply(result):
            cam = self._cams.get(camera_id)
            if cam is None or day != self._day:
                return
            ranges, access, has_audio = result
            if ranges != cam.ranges or access != cam.access or has_audio != cam.has_audio:
                cam.ranges, cam.access, cam.has_audio = list(ranges), access, bool(has_audio)
                self.lanesChanged.emit()
                self._refresh_tiles()

        self.fetch(f"sync-tl-{camera_id}-{int(day)}", load, apply, track_error=False)

    def _poll_timelines(self) -> None:
        if local_midnight(self._wall()) == self._day:  # past days don't change
            for cid in self._order:
                self._load_timeline(cid)

    # ================================================================== the tick
    @Slot()
    def _on_timer(self) -> None:
        self._tick()

    def _tick(self, now: float | None = None) -> None:
        if not self._is_active():
            return
        now = self._mono() if now is None else now
        visible = self._visible_ids() if self._page_shown else []
        t = clock_at(self._anchor, now)
        end = self._end_limit()

        if self._started and self._want_playing:
            # 1. holds: right after a start / play / seek / speed change, wait for loading tiles (each at most
            #    HOLD_LIMIT_MS); once all have started, a stall never holds the clock
            armed = self._armed_at
            loading = [] if armed is None else [
                cid for cid in visible if self._cams[cid].state == "loading" and cid not in self._ignored
                and (self._cams[cid].ranges is None or self._recorded(self._cams[cid], t))]
            if loading:
                if self._hold_since is None:
                    self._hold_since = now
                if now - self._hold_since > HOLD_LIMIT_MS:
                    self._ignored.update(loading)
                    self._hold_since = None
            else:
                self._hold_since = None
                if armed is not None and now - armed > HOLD_ARM_MIN_MS:
                    self._armed_at = None
            hold = self._hold_since is not None
            if hold and self._anchor.playing:
                self._anchor = reanchor(self._anchor, now, playing=False)
            if not hold and not self._anchor.playing:
                self._anchor = reanchor(self._anchor, now, playing=True)
            self._set_waiting(self._name(loading[0]) if hold else "")
            # 2. every visible camera in a gap (every timeline known): jump to the next recording
            known = [self._cams[cid].ranges for cid in visible]
            if visible and all(r is not None for r in known) and not any(self._recorded(self._cams[c], t) for c in visible):
                nxt = next_recorded_any(known, t)
                if nxt is None and any(self._at_edge(self._cams[c], t) for c in visible):
                    # at the newest recording: hold (still "playing") until the next chunk is uploaded
                    if self._anchor.playing:
                        self._anchor = reanchor(self._anchor, now, playing=False)
                    self._set_waiting("new recordings")
                    self._edge_poll(now)
                elif nxt is None or nxt >= end:
                    self._stop_at(now, min(t, end))
                else:
                    self._anchor = reanchor(self._anchor, now, wall=nxt)
                    t = nxt
            # 3. end of the day / now
            if t >= end:
                self._stop_at(now, end)
                t = end
        else:
            self._set_waiting("")

        # tiles reload their playlist on a keyframes switch: give them a fresh hold
        trick_now = self._want_trick()
        if trick_now != self._last_trick:
            self._last_trick = trick_now
            self._arm()

        # 4. each visible tile follows T
        self._new_players = 0
        for cid in visible:
            self._steer(cid, t, now)
        self._apply_visibility()
        self._update_heavy(visible)
        self._set_display(t if self._started else 0)
        self._refresh_tiles()
        self._autopan(t)

    def _recorded(self, cam: _Cam, t: float) -> bool:
        return recorded_at(cam.ranges or [], t)

    def _at_edge(self, cam: _Cam, t: float) -> bool:
        """Today, past the last uploaded chunk of a camera that is still recording (its last chunk ended
        < LIVE_EDGE_MS ago): more video is on its way. Playlists hold only finished chunks (measured: treating
        this as recorded made 404s and reload loops), so the tile waits and the timeline is polled faster."""
        ranges = cam.ranges or []
        if not ranges or local_midnight(self._wall()) != self._day:
            return False
        last_end = ranges[-1][1]
        return t >= last_end and self._wall() - last_end < LIVE_EDGE_MS

    def _edge_poll(self, now: float) -> None:
        """Waiting at the newest recording: reload the timelines every EDGE_POLL_MS instead of every 30 s."""
        if now - self._edge_polled >= EDGE_POLL_MS:
            self._edge_polled = now
            for cid in self._order:
                self._load_timeline(cid)

    def _stop_at(self, now: float, t: float) -> None:
        self._anchor = reanchor(self._anchor, now, wall=t, playing=False)
        if self._want_playing:
            self._want_playing = False
            self._ended = True
            self.clockChanged.emit()

    def _want_trick(self) -> bool:
        """Keyframes only: at 8x / 16x (playing or paused, unless a frame step asked for exact frames) or while the
        playhead is dragged. The user's choice, not the clock: a hold must not switch it back."""
        return self._scrubbing or (uses_trick(self._anchor.speed) and not self._exact)

    def _set_waiting(self, name: str) -> None:
        if name != self._waiting_for:
            self._waiting_for = name
            self.clockChanged.emit()

    def _steer(self, cid: int, t: float, now: float) -> None:
        cam = self._cams[cid]
        player = self._player_for(cid)
        if player is not None:
            self._set(player, "muted", not (self._listen and cid == self._focus))
        if not self._started:
            cam.state = "idle"
            return
        if cam.ranges is None:
            cam.state = "loading"
            return
        if not self._recorded(cam, t):
            nxt = next_recorded(cam.ranges, t)
            cam.state, cam.next_at = "gap", nxt or 0.0
            cam.edge = nxt is None and self._at_edge(cam, t)
            if cam.edge:
                self._edge_poll(now)
            if player is not None:
                self._set(player, "paused", True)
            return
        # at 8x / 16x or while the playhead is dragged, the player switches to the keyframes-only playlist at its
        # position: one reload. That playlist starts at the start of the day.
        want_trick = self._want_trick()
        # playlist: built from T; rebuilt on a seek outside it or at its end (today)
        lo = self._day if want_trick else cam.play_from
        outside = cam.url and (t < lo or t >= cam.play_to - END_MARGIN_MS)
        if not cam.url and player is not None and not self._has_source(player):
            # a player's first source creates mpv + its GL render context on the GUI thread (~0.25 s each,
            # measured): start one new player per tick, not all at once (four together froze the UI ~1 s)
            if self._new_players >= 1:
                cam.state = "loading"
                return
            self._new_players += 1
        if not cam.url or ((outside or cam.eof) and now - cam.built_at >= RELOAD_THROTTLE_MS):
            if player is not None:  # the player applies it a turn later: the new source then loads the right one
                self._set(player, "trick", want_trick)
            self._build_playlist(cid, t, now)
            cam.state = "loading"
            return
        if player is None:
            cam.state = "loading"
            return
        try:
            source, state = player.source, player.playState
        except RuntimeError:
            return
        if source != cam.url or state in ("idle", "connecting", "reconnecting"):
            # don't touch a loading player: mpv's core thread is busy opening the playlist and a property write
            # from here would wait for it (measured: 1-2 s GUI stalls with 4 tiles)
            cam.state = "loading"
            return
        if state == "error":
            cam.state, cam.error = "error", str(getattr(player, "errorText", "") or "Playback failed")
            return
        cam.error = ""
        speed = self._anchor.speed
        wall = float(player.wallClockMs())
        if not (self._day - 3_600_000 <= wall <= self._day + DAY + 3_600_000):
            cam.state = "loading"  # no real position yet (fresh load / stale time-pos): don't judge drift
            return
        if bool(getattr(player, "trick", want_trick)) != want_trick:
            self._set(player, "trick", want_trick)
            cam.gop_ms = cam.last_wall = 0.0
            cam.seek_at = now
            cam.state = "loading"
            return
        trick = want_trick and bool(getattr(player, "trickActive", False))
        if trick:  # the keyframe on screen changes in GOP steps (learnt while playing: a seek / drag jumps further)
            step = wall - cam.last_wall
            if self._anchor.playing and cam.last_wall and 0 < step <= MAX_GOP_MS:
                cam.gop_ms = step if not cam.gop_ms else min(cam.gop_ms, step)
            cam.last_wall = wall
        if now - cam.seek_at >= (SCRUB_SETTLE_MS if self._scrubbing else SEEK_SETTLE_MS):
            if trick:
                lead = SEEK_LEAD_S * 1000 * speed if self._anchor.playing else 0.0
                action = trick_drift_action(wall, t, speed, cam.gop_ms, lead, self._anchor.playing)
            else:
                action = drift_action(wall, t, speed, self._anchor.playing, cid in self._nudging)
            if action.kind == "seek":
                # playing: a seek lands ~SEEK_LEAD_S late, so aim that far ahead (x speed); paused: the exact frame
                lead = SEEK_LEAD_S * 1000 * speed if self._anchor.playing else 0.0
                player.seekToWallClock(t + lead)
                cam.seek_at = now
                self._nudging.discard(cid)
                self._set(player, "speed", speed)
            elif action.kind == "nudge":
                self._nudging.add(cid)
                self._set(player, "speed", action.rate)
            else:
                self._nudging.discard(cid)
                self._set(player, "speed", speed)
        self._set(player, "paused", not self._anchor.playing)
        cam.state = "playing"

    @staticmethod
    def _has_source(player) -> bool:
        try:
            return bool(player.source)
        except RuntimeError:
            return False

    @staticmethod
    def _set(player, name: str, value) -> None:
        """Write a player property only when it differs (no mpv call per tick)."""
        try:
            current = getattr(player, name)
            if isinstance(value, float) and isinstance(current, (int, float)):
                if abs(float(current) - value) < 1e-3:
                    return
            elif current == value:
                return
            setattr(player, name, value)
        except RuntimeError:
            pass

    def _build_playlist(self, cid: int, t: float, now: float) -> None:
        cam = self._cams[cid]
        cam.play_from = max(self._day, t - PLAYLIST_LEAD_MS)
        cam.play_to = self._end_limit()
        # fill_gaps: playlist time = real time, so drift seeks past a recording gap land right (central build_vod_playlist)
        cam.url = self.api.playlist_url(cid, cam.profile, _utc(cam.play_from), _utc(cam.play_to), cam.access,
                                        fill_gaps=True)
        # keyframes only, from the start of the day: the playhead can be dragged back before play_from
        cam.trick_url = self.api.playlist_url(cid, cam.profile, _utc(self._day), _utc(cam.play_to), cam.access,
                                              trick=True, fill_gaps=True)
        cam.built_at, cam.eof, cam.seek_at = now, False, -1e18
        self._nudging.discard(cid)

    def _update_heavy(self, visible: list[int]) -> None:
        sizes, cpu_big = [], False
        for cid in visible:
            player = self._player_for(cid)
            try:
                w, h = int(player.videoWidth), int(player.videoHeight)
                hw = str(player.hwdecCurrent or "")
            except (AttributeError, RuntimeError):
                continue
            if w and h:
                sizes.append({"name": self._name(cid), "width": w, "height": h})
                if w * h > 1920 * 1080 * 1.1 and hw in ("", "no"):
                    cpu_big = True
        text = heavy_warning(sizes) or ""
        if text and cpu_big:
            text += " Decoding on the CPU."
        if text != self._heavy:
            self._heavy = text
            self.heavyChanged.emit()

    def _autopan(self, t: float) -> None:
        """Keep the playhead visible while the timeline is zoomed in (like Playback.setPlayhead)."""
        pb = self._playback
        if pb is None or not self._started or not self._want_playing:
            return
        zoom, start = pb.zoom, pb.viewStart
        if zoom < DAY and t > start + zoom * 0.9:
            pb.pan(t - zoom * 0.1)

    # ================================================================== QML data
    def _refresh_tiles(self) -> None:
        cells = {c.camera_id: c for c in self._arr.cells}
        tiles = []
        for index, cid in enumerate(self._order):
            cam = self._cams.get(cid) or _Cam()
            cell = cells.get(cid)
            tiles.append({
                "index": index, "cameraId": cid, "name": self._name(cid),
                "url": cam.url if self._started else "",
                "trickUrl": cam.trick_url if self._started else "",
                "state": cam.state, "nextAt": cam.next_at, "error": cam.error, "edge": cam.edge,
                "focused": cid == self._focus, "audible": self._listen and cid == self._focus and cam.has_audio,
                "visible": cell is not None, "big": bool(cell and cell.big),
                "x": cell.x if cell else 0.0, "y": cell.y if cell else 0.0,
                "w": cell.w if cell else 0.0, "h": cell.h if cell else 0.0,
            })
        if tiles != self._tiles:
            self._tiles = tiles
            self.tilesChanged.emit()

    def _lanes(self) -> list[dict]:
        return [{"id": cid, "name": self._name(cid), "index": i,
                 "ranges": [{"a": a, "b": b} for a, b in (self._cams[cid].ranges or [])]}
                for i, cid in enumerate(self._order) if cid in self._cams]

    def _union(self) -> list[dict]:
        """Top bar of the timeline in sync mode: recorded by any of the cameras."""
        merged: list[list[float]] = []
        for a, b in sorted(r for cid in self._order for r in (self._cams.get(cid, _Cam()).ranges or [])):
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        return [{"a": a, "b": b} for a, b in merged]

    active = Property(bool, _is_active, notify=changed)
    order = Property("QVariantList", lambda self: list(self._order), notify=changed)
    focus = Property(int, lambda self: self._focus, notify=changed)
    layout = Property(str, lambda self: self._layout, notify=changed)
    layouts = Property("QVariantList", lambda self: [{"value": k, "label": LAYOUT_TITLES[k]} for k in LAYOUTS],
                       constant=True)
    rates = Property("QVariantList", lambda self: [{"value": r, "label": f"{r:g}×"} for r in RATES], constant=True)
    aspect = Property(float, lambda self: self._arr.aspect, notify=changed)
    enlargedId = Property(int, lambda self: self._enlarged, notify=changed)
    listen = Property(bool, lambda self: self._listen, notify=changed)
    canAdd = Property(bool, lambda self: len(self._order) < MAX_SYNC_CAMERAS, notify=changed)
    maxCameras = Property(int, lambda self: MAX_SYNC_CAMERAS, constant=True)
    tiles = Property("QVariantList", lambda self: self._tiles, notify=tilesChanged)
    started = Property(bool, lambda self: self._started, notify=clockChanged)
    # keyframes-only playback (8x / 16x unless a frame step asked for exact frames, or dragging): the "Keyframes" chip
    trick = Property(bool, lambda self: self._started and self._want_trick(), notify=clockChanged)
    ended = Property(bool, lambda self: self._ended and not self._want_playing, notify=clockChanged)
    playing = Property(bool, lambda self: self._want_playing, notify=clockChanged)
    speed = Property(float, lambda self: self._anchor.speed, notify=clockChanged)
    waitingFor = Property(str, lambda self: self._waiting_for, notify=clockChanged)
    displayT = Property(float, lambda self: self._display_t, notify=displayChanged)
    heavy = Property(str, lambda self: self._heavy, notify=heavyChanged)
    lanes = Property("QVariantList", _lanes, notify=lanesChanged)
    unionRanges = Property("QVariantList", _union, notify=lanesChanged)
    focusHasAudio = Property(bool, lambda self: bool(self._cams.get(self._focus) and self._cams[self._focus].has_audio),
                             notify=lanesChanged)
