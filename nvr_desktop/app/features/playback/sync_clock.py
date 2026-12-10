"""Synchronized multi-camera playback: the pure maths (port of nvr_client/src/features/playback/syncClock.ts).

No Qt here, so it is tested on its own (tests/test_sync_clock.py). Same names (snake_case) and numbers as the web.

One master clock `T` (wall time, ms epoch) for the page; every tile follows it:
- drift (tile wall - T) over the seek limit -> seek; over the tolerance -> nudge the tile's speed +-10 %;
- T inside a camera's recording gap -> that tile waits ("No recording · next at ...").

The desktop needs no `mediaTimeFor` / `wallFor`: mpv's `time-pos` already is wall time (tfdt rebasing,
app/video/profiles.py), so a tile's wall time is `MpvPlayer.wallClockMs()` and a seek is `seekToWallClock(T)`.
Layout cells are rectangles in fractions (0..1) of the grid instead of CSS grid lines.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal

MAX_SYNC_CAMERAS = 6
PAUSED_SEEK_MS = 120  # paused tiles must show the exact frame: anything over this is a seek
HEAVY_UNITS = 6       # six 1080p streams

Range = tuple[float, float]  # [a, b) ms epoch


# ---------------------------------------------------------------- master clock
@dataclass(frozen=True)
class ClockAnchor:
    """T = wall + (now - perf) * speed while playing. Every change makes a new anchor. perf = monotonic ms."""
    wall: float
    perf: float
    speed: float = 1.0
    playing: bool = False


def clock_at(a: ClockAnchor, perf_now: float) -> float:
    return a.wall + (perf_now - a.perf) * a.speed if a.playing else a.wall


def reanchor(a: ClockAnchor, perf_now: float, *, wall: float | None = None, speed: float | None = None,
             playing: bool | None = None) -> ClockAnchor:
    return ClockAnchor(
        wall=clock_at(a, perf_now) if wall is None else wall,
        perf=perf_now,
        speed=a.speed if speed is None else speed,
        playing=a.playing if playing is None else playing,
    )


# ---------------------------------------------------------------- drift
def drift_limits(speed: float) -> tuple[float, float, float]:
    """(ok, seek, settle) in ms. High speeds are looser (each seek costs a re-buffer)."""
    return (1000, 3000, 400) if speed > 4 else (250, 1000, 100)


@dataclass(frozen=True)
class Drift:
    kind: Literal["none", "nudge", "seek"]
    rate: float = 1.0


def drift_action(tile_wall: float, t: float, speed: float, playing: bool, nudging: bool = False) -> Drift:
    """What a tile should do. `nudging`: already nudged; it keeps going until within `settle` (hysteresis)."""
    d = tile_wall - t
    ad = abs(d)
    if not playing:
        return Drift("seek") if ad > PAUSED_SEEK_MS else Drift("none", speed)
    ok, seek, settle = drift_limits(speed)
    if ad > seek:
        return Drift("seek")
    if ad > ok or (nudging and ad > settle):
        return Drift("nudge", speed * (0.9 if d > 0 else 1.1))
    return Drift("none", speed)


TRICK_BEHIND_MIN_MS = 4000  # keyframes-only tiles: never seek for less than this behind


def trick_drift_action(tile_wall: float, t: float, speed: float, gop_ms: float = 0.0, lead_ms: float = 0.0,
                       playing: bool = True) -> Drift:
    """A tile playing the keyframes-only playlist shows each keyframe until the next one, so its position runs
    behind T by up to one GOP (`gop_ms`, estimated from the keyframe steps; 0 = unknown) and never nudges: it
    seeks only when clearly off. `lead_ms` = how far ahead the last seek aimed (it lands ahead on purpose).
    Paused (the playhead is dragged): the keyframe at or before T, so up to one GOP (min 1 s) behind."""
    d = tile_wall - t
    if not playing:
        return Drift("seek") if d > PAUSED_SEEK_MS or -d > max(1000, 1.5 * gop_ms) else Drift("none", speed)
    behind_ok = max(TRICK_BEHIND_MIN_MS, 500 * speed, 1.5 * gop_ms)
    if d > lead_ms + 1000 or -d > behind_ok:
        return Drift("seek")
    return Drift("none", speed)


# ---------------------------------------------------------------- recorded ranges / gaps
def recorded_at(ranges: list[Range], t: float) -> bool:
    """Merged, sorted recorded ranges of one camera; the end is exclusive."""
    return any(a <= t < b for a, b in ranges)


def next_recorded(ranges: list[Range], t: float) -> float | None:
    """Start of the next recording after t, or None."""
    later = [a for a, _b in ranges if a > t]
    return min(later) if later else None


def next_recorded_any(per_camera: list[list[Range]], t: float) -> float | None:
    """All tiles in a gap: the earliest moment any of them has video again (None = nothing more)."""
    later = [n for n in (next_recorded(r, t) for r in per_camera) if n is not None]
    return min(later) if later else None


# ---------------------------------------------------------------- layouts
LAYOUTS = ("auto", "1", "1+1", "1+2", "2x2", "3x2", "focus")
LAYOUT_TITLES = {
    "auto": "Auto", "1": "1 camera", "1+1": "Side by side", "1+2": "1 big + 2", "2x2": "2 × 2", "3x2": "3 × 2",
    "focus": "Focus + strip",
}
_W = 16 / 9


def auto_layout(n: int) -> str:
    return "1" if n <= 1 else "1+1" if n == 2 else "1+2" if n == 3 else "2x2" if n == 4 else "3x2"


@dataclass(frozen=True)
class Cell:
    camera_id: int
    x: float  # fractions 0..1 of the grid
    y: float
    w: float
    h: float
    big: bool = False

    def to_qml(self) -> dict:
        return {"cameraId": self.camera_id, "x": self.x, "y": self.y, "w": self.w, "h": self.h, "big": self.big}


@dataclass(frozen=True)
class Arrangement:
    aspect: float               # width / height of the whole grid when every tile is 16:9
    cells: tuple[Cell, ...]
    hidden: tuple[int, ...]     # cameras that don't fit this layout (suspended, not decoding)


def arrange(order: list[int], focus: int | None, layout: str) -> Arrangement:
    """Where each camera goes. Layouts with a big tile put the focused camera there; grids keep the user's order."""
    lid = auto_layout(len(order)) if layout not in LAYOUTS or layout == "auto" else layout
    big_first = lid in ("1", "1+2", "focus")
    ordered = [focus, *[c for c in order if c != focus]] if big_first and focus in order else list(order)

    def fit(cap: int) -> tuple[list[int], tuple[int, ...]]:
        return ordered[:cap], tuple(ordered[cap:])

    if lid == "1":
        shown, hidden = fit(1)
        return Arrangement(_W, tuple(Cell(c, 0, 0, 1, 1, True) for c in shown), hidden)
    if lid == "1+1":
        shown, hidden = fit(2)
        return Arrangement(2 * _W, tuple(Cell(c, i / 2, 0, 0.5, 1) for i, c in enumerate(shown)), hidden)
    if lid == "1+2":
        shown, hidden = fit(3)
        cells = tuple(Cell(c, 0, 0, 2 / 3, 1, True) if i == 0 else Cell(c, 2 / 3, (i - 1) / 2, 1 / 3, 0.5)
                      for i, c in enumerate(shown))
        return Arrangement(1.5 * _W, cells, hidden)
    if lid == "2x2":
        shown, hidden = fit(4)
        return Arrangement(_W, tuple(Cell(c, (i % 2) / 2, (i // 2) / 2, 0.5, 0.5) for i, c in enumerate(shown)), hidden)
    if lid == "3x2":
        shown, hidden = fit(6)
        return Arrangement(1.5 * _W, tuple(Cell(c, (i % 3) / 3, (i // 3) / 2, 1 / 3, 0.5) for i, c in enumerate(shown)),
                           hidden)
    # focus: big tile full width, the others in one strip below it
    shown, hidden = fit(MAX_SYNC_CAMERAS)
    if len(shown) <= 1:
        return Arrangement(_W, tuple(Cell(c, 0, 0, 1, 1, True) for c in shown), hidden)
    strip = len(shown) - 1
    top = strip / (strip + 1)
    cells = tuple(Cell(c, 0, 0, 1, top, True) if i == 0 else Cell(c, (i - 1) / strip, top, 1 / strip, 1 - top)
                  for i, c in enumerate(shown))
    return Arrangement(_W / (1 + 1 / strip), cells, hidden)


def enlarged(arr: Arrangement, camera_id: int) -> Arrangement:
    """One camera fills the grid (double-click); the others are hidden."""
    others = tuple(c.camera_id for c in arr.cells if c.camera_id != camera_id) + arr.hidden
    return replace(arr, aspect=_W, cells=(Cell(camera_id, 0, 0, 1, 1, True),), hidden=others)


# ---------------------------------------------------------------- load
def load_units(sizes: list[dict]) -> float:
    """Decoded load in 1080p units (4K = 4). sizes: [{width, height}]."""
    return sum(s["width"] * s["height"] / (1920 * 1080) for s in sizes)


def heavy_warning(sizes: list[dict]) -> str | None:
    """'Heavy' warning text, or None. sizes: [{name, width, height}]."""
    if load_units(sizes) <= HEAVY_UNITS + 0.01:
        return None
    big = [s for s in sizes if s["width"] * s["height"] > 1920 * 1080 * 1.1]
    what = f"{len(big)} camera{' is' if len(big) == 1 else 's are'} above 1080p" if big else f"{len(sizes)} cameras"
    return f"Heavy: {what}. Playback may stutter. Use the Focus layout or remove a camera."
