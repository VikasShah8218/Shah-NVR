"""Playback transport maths (port of nvr_client/src/features/playback/transport.ts).

Frame stepping uses mpv's own `frame-step` / `frame-back-step` (exact frames), so only reverse play needs
maths here: mpv on our HLS VOD can't decode backwards cheaply, so reverse is a chain of seeks anchored to
wall time - slow decoding shows fewer frames, but the playhead still moves back at the true speed.
"""

from __future__ import annotations

from dataclasses import dataclass

RATES = [0.5, 1, 2, 4, 8, 16]
REVERSE_TICK_MS = 100
EXACT_SEEK_MAX_RATE = 2  # above this, seek to keyframes (cheap) instead of exact frames
# From this speed on, play the keyframes-only ("trick") playlist: 16x then decodes ~16 frames/s instead of ~480
# (docs/IFRAME_SCRUBBING_PLAN.md). Between the 4x and 8x rates, so sync's +-10 % speed nudge never crosses it.
TRICK_MIN_RATE = 6


@dataclass(frozen=True)
class ReverseAnchor:
    pos: float      # player position (s) when reverse started / the rate changed
    clock: float    # monotonic clock (s) at that moment
    rate: float


def reverse_target(anchor: ReverseAnchor, now: float, floor: float = 0.0) -> float:
    """Position to show now: anchor - rate * elapsed, never before `floor` (the playlist start)."""
    return max(floor, anchor.pos - anchor.rate * (now - anchor.clock))


def reverse_done(target: float, floor: float = 0.0) -> bool:
    return target <= floor


def seek_precision(rate: float) -> str:
    """Exact frames at slow reverse; keyframe seeks when going fast (one decode per seek)."""
    return "exact" if rate <= EXACT_SEEK_MAX_RATE else "keyframes"


def uses_trick(rate: float) -> bool:
    """Keyframes only at this (nominal) speed? Full decode up to 4x, keyframes from 8x."""
    return abs(rate) >= TRICK_MIN_RATE
