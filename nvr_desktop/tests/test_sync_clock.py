"""Synchronized playback maths (app/features/playback/sync_clock.py), ported from nvr_client/tests/syncClock.test.ts."""

import itertools

import pytest

from app.features.playback.sync_clock import (
    LAYOUTS, ClockAnchor, Drift, arrange, auto_layout, clock_at, drift_action, enlarged, heavy_warning, load_units,
    next_recorded, next_recorded_any, reanchor, recorded_at,
)

T0 = 1_795_000_000_000.0


def test_master_clock_play_pause_speed_and_seek():
    a = ClockAnchor(wall=T0, perf=1000, speed=1, playing=True)
    assert clock_at(a, 3000) == T0 + 2000
    a = reanchor(a, 3000, speed=4)
    assert clock_at(a, 4000) == T0 + 2000 + 4000
    a = reanchor(a, 4000, playing=False)
    assert clock_at(a, 9000) == T0 + 6000  # paused: frozen
    a = reanchor(a, 9000, wall=T0 - 60_000, playing=True, speed=1)
    assert clock_at(a, 9500) == T0 - 59_500


def test_drift_none_nudge_seek_looser_at_high_speed_exact_when_paused():
    assert drift_action(T0 + 100, T0, 1, True) == Drift("none", 1)
    assert drift_action(T0 + 500, T0, 1, True) == Drift("nudge", 0.9)   # ahead: slow down
    assert drift_action(T0 - 500, T0, 1, True) == Drift("nudge", 1.1)   # behind: speed up
    assert drift_action(T0 + 1500, T0, 1, True).kind == "seek"
    assert drift_action(T0 + 200, T0, 1, True, nudging=True).kind == "nudge"  # hysteresis
    assert drift_action(T0 + 50, T0, 1, True, nudging=True).kind == "none"
    assert drift_action(T0 + 900, T0, 8, True).kind == "none"
    assert drift_action(T0 + 1500, T0, 8, True) == Drift("nudge", pytest.approx(7.2))
    assert drift_action(T0 + 4000, T0, 8, True).kind == "seek"
    assert drift_action(T0 + 200, T0, 1, False).kind == "seek"
    assert drift_action(T0 + 80, T0, 1, False).kind == "none"


def test_gaps():
    gate = [(T0, T0 + 60_000), (T0 + 120_000, T0 + 180_000)]
    lobby = [(T0 + 90_000, T0 + 200_000)]
    assert recorded_at(gate, T0 + 10_000)
    assert not recorded_at(gate, T0 + 60_000)  # end is exclusive
    assert next_recorded(gate, T0 + 70_000) == T0 + 120_000
    assert next_recorded(gate, T0 + 190_000) is None
    assert next_recorded_any([gate, lobby], T0 + 70_000) == T0 + 90_000
    assert next_recorded_any([gate, lobby], T0 + 300_000) is None


def test_layouts_auto_focus_order_hidden():
    assert [auto_layout(n) for n in range(1, 7)] == ["1", "1+1", "1+2", "2x2", "3x2", "3x2"]
    three = arrange([1, 2, 3], 3, "auto")
    assert [(c.camera_id, c.big) for c in three.cells] == [(3, True), (1, False), (2, False)]
    assert three.cells[0].w == pytest.approx(2 / 3) and three.cells[0].h == 1
    assert three.aspect == pytest.approx(8 / 3)
    assert [c.camera_id for c in arrange([1, 2, 3, 4], 3, "2x2").cells] == [1, 2, 3, 4]  # grids keep order
    assert arrange([1, 2, 3, 4], 1, "1+1").hidden == (3, 4)
    focus = arrange([1, 2, 3, 4, 5], 4, "focus")
    assert [c.camera_id for c in focus.cells] == [4, 1, 2, 3, 5]
    assert focus.cells[0].h == pytest.approx(4 / 5) and focus.cells[1].w == pytest.approx(1 / 4)
    last = arrange([1, 2, 3, 4, 5, 6], 1, "3x2").cells[-1]
    assert (last.camera_id, last.x, last.y) == (6, pytest.approx(2 / 3), 0.5)
    assert arrange([1, 2], 1, "nonsense").cells[1].x == 0.5  # unknown = auto


@pytest.mark.parametrize("layout,n", list(itertools.product(LAYOUTS, range(1, 7))))
def test_cells_never_overlap_and_fill_the_grid(layout, n):
    arr = arrange(list(range(1, n + 1)), 1, layout)
    assert len(arr.cells) + len(arr.hidden) == n
    for c in arr.cells:
        assert 0 <= c.x and 0 <= c.y and c.x + c.w <= 1 + 1e-9 and c.y + c.h <= 1 + 1e-9
    for a, b in itertools.combinations(arr.cells, 2):
        overlap_w = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
        overlap_h = min(a.y + a.h, b.y + b.h) - max(a.y, b.y)
        assert overlap_w <= 1e-9 or overlap_h <= 1e-9
    area = sum(c.w * c.h for c in arr.cells)
    lid = auto_layout(n) if layout == "auto" else layout
    full = {"1": 1, "1+1": 2, "1+2": 3, "2x2": 4, "3x2": 6}.get(lid, n)  # focus: always full
    if n >= full:
        assert area == pytest.approx(1)


def test_enlarge_fills_the_grid_and_hides_the_rest():
    arr = enlarged(arrange([1, 2, 3, 4], 1, "2x2"), 3)
    assert [(c.camera_id, c.w, c.h) for c in arr.cells] == [(3, 1, 1)]
    assert set(arr.hidden) == {1, 2, 4}


def test_load_and_heavy_text():
    assert load_units([{"width": 1920, "height": 1080}, {"width": 3840, "height": 2160}]) == 5
    six = [{"name": f"c{i}", "width": 1920, "height": 1080} for i in range(6)]
    assert heavy_warning(six) is None
    mixed = six[:3] + [{"name": f"k{i}", "width": 3840, "height": 2160} for i in (1, 2)]
    assert heavy_warning(mixed) == ("Heavy: 2 cameras are above 1080p. Playback may stutter. "
                                    "Use the Focus layout or remove a camera.")
