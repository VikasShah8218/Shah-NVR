import assert from "node:assert/strict"
import { test } from "node:test"
import {
  arrange, autoLayout, clockAt, driftAction, heavyWarning, isHevc, loadUnits, mediaTimeFor, nextRecorded, nextRecordedAny,
  reanchor, recordedAt, TRICK_BEHIND_MIN_MS, trickDriftAction, wallFor,
} from "../src/features/playback/syncClock.ts"
import { playbackLinkFor, readPlaybackUrl, writePlaybackUrl } from "../src/features/playback/syncUrl.ts"

const T0 = Date.parse("2026-11-29T10:00:00Z")

test("master clock: play, pause, speed and seek re-anchor without drift", () => {
  let a = { wall: T0, perf: 1000, speed: 1, playing: true }
  assert.equal(clockAt(a, 3000), T0 + 2000)
  a = reanchor(a, 3000, { speed: 4 }) // 4× from here
  assert.equal(clockAt(a, 4000), T0 + 2000 + 4000)
  a = reanchor(a, 4000, { playing: false })
  assert.equal(clockAt(a, 9000), T0 + 6000) // paused: frozen
  a = reanchor(a, 9000, { wall: T0 - 60_000, playing: true, speed: 1 })
  assert.equal(clockAt(a, 9500), T0 - 59_500)
})

test("drift: none / nudge / seek at 1×, looser above 4×, exact when paused", () => {
  assert.deepEqual(driftAction(T0 + 100, T0, 1, true), { kind: "none", rate: 1 })
  assert.deepEqual(driftAction(T0 + 500, T0, 1, true), { kind: "nudge", rate: 0.9 }) // ahead: slow down
  assert.deepEqual(driftAction(T0 - 500, T0, 1, true), { kind: "nudge", rate: 1.1 }) // behind: speed up
  assert.deepEqual(driftAction(T0 + 1500, T0, 1, true), { kind: "seek" })
  // hysteresis: an already nudged tile keeps going until within 0.1 s
  assert.equal(driftAction(T0 + 200, T0, 1, true, true).kind, "nudge")
  assert.equal(driftAction(T0 + 50, T0, 1, true, true).kind, "none")
  // 8×: 1.5 s is fine, 4 s is a seek
  assert.equal(driftAction(T0 + 900, T0, 8, true).kind, "none")
  assert.deepEqual(driftAction(T0 + 1500, T0, 8, true), { kind: "nudge", rate: 7.2 })
  assert.equal(driftAction(T0 + 4000, T0, 8, true).kind, "seek")
  // paused: the exact frame
  assert.equal(driftAction(T0 + 200, T0, 1, false).kind, "seek")
  assert.equal(driftAction(T0 + 80, T0, 1, false).kind, "none")
})

test("gaps: recorded, next recording, all tiles in a gap", () => {
  const gate: [number, number][] = [[T0, T0 + 60_000], [T0 + 120_000, T0 + 180_000]]
  const lobby: [number, number][] = [[T0 + 90_000, T0 + 200_000]]
  assert.ok(recordedAt(gate, T0 + 10_000))
  assert.ok(!recordedAt(gate, T0 + 60_000)) // end is exclusive
  assert.equal(nextRecorded(gate, T0 + 70_000), T0 + 120_000)
  assert.equal(nextRecorded(gate, T0 + 190_000), null)
  assert.equal(nextRecordedAny([gate, lobby], T0 + 70_000), T0 + 90_000)
  assert.equal(nextRecordedAny([gate, lobby], T0 + 300_000), null)
})

test("wall -> media time through a playlist with a gap", () => {
  const frags = [
    { start: 0, duration: 60, programDateTime: T0 },
    { start: 60, duration: 60, programDateTime: T0 + 60_000 },
    { start: 120, duration: 60, programDateTime: T0 + 300_000 }, // 3 min gap before it (cut out of the playlist)
  ]
  assert.deepEqual(mediaTimeFor(frags, T0 + 30_000), { time: 30 })
  assert.deepEqual(mediaTimeFor(frags, T0 + 90_500), { time: 90.5 })
  assert.deepEqual(mediaTimeFor(frags, T0 + 310_000), { time: 130 })
  assert.deepEqual(mediaTimeFor(frags, T0 + 200_000), { miss: "gap" })
  assert.deepEqual(mediaTimeFor(frags, T0 - 1), { miss: "before" })
  assert.deepEqual(mediaTimeFor(frags, T0 + 360_000), { miss: "after" })
  assert.deepEqual(mediaTimeFor([], T0), { miss: "before" })
})

test("layouts: auto by count, big tile = focused camera, overflow is hidden", () => {
  assert.deepEqual([1, 2, 3, 4, 5, 6].map(autoLayout), ["1", "1+1", "1+2", "2x2", "3x2", "3x2"])
  const three = arrange([1, 2, 3], 3, "auto")
  assert.equal(three.cells[0].cameraId, 3) // ★ in the big tile
  assert.deepEqual(three.cells.map((c) => [c.cameraId, c.col, c.row, c.rowSpan, c.big]), [[3, 1, 1, 2, true], [1, 2, 1, 1, false], [2, 2, 2, 1, false]])
  assert.ok(Math.abs(three.aspect - 8 / 3) < 1e-9)
  const grid = arrange([1, 2, 3, 4], 3, "2x2") // grids keep the user's order
  assert.deepEqual(grid.cells.map((c) => c.cameraId), [1, 2, 3, 4])
  const side = arrange([1, 2, 3, 4], 1, "1+1")
  assert.deepEqual(side.hidden, [3, 4])
  const focus = arrange([1, 2, 3, 4, 5], 4, "focus")
  assert.deepEqual(focus.cells.map((c) => c.cameraId), [4, 1, 2, 3, 5])
  assert.equal(focus.cells[0].colSpan, 4)
  assert.equal(focus.rows, "4fr 1fr")
  assert.deepEqual(arrange([1, 2, 3, 4, 5, 6], 1, "3x2").cells.at(-1), { cameraId: 6, col: 3, row: 2, colSpan: 1, rowSpan: 1, big: false })
})

test("load: 4K counts as four 1080p; warning over six", () => {
  assert.equal(loadUnits([{ width: 1920, height: 1080 }, { width: 3840, height: 2160 }]), 5)
  const six1080 = Array.from({ length: 6 }, (_, i) => ({ name: `c${i}`, width: 1920, height: 1080 }))
  assert.equal(heavyWarning(six1080), null)
  const mixed = [...six1080.slice(0, 3), ...[1, 2].map((i) => ({ name: `k${i}`, width: 3840, height: 2160 }))]
  assert.equal(heavyWarning(mixed), "Heavy: 2 cameras are above 1080p. Playback may stutter. Use the Focus layout or remove a camera.")
  assert.ok(isHevc("H265") && isHevc("hevc+aac") && !isHevc("h264+aac") && !isHevc(null))
})

test("URL: old single-camera links, sync links, limits", () => {
  const one = readPlaybackUrl(new URLSearchParams("camera=7&profile=main&t=2026-11-29T10:00:00.000Z"))
  assert.deepEqual(one.cameras, [7])
  assert.equal(one.focus, 7)
  assert.deepEqual(writePlaybackUrl(one), { camera: "7", profile: "main", t: "2026-11-29T10:00:00.000Z" })
  const many = readPlaybackUrl(new URLSearchParams("cameras=3,1,3,x,2,9,8,7,6&focus=2&layout=focus"))
  assert.deepEqual(many.cameras, [3, 1, 2, 9, 8, 7]) // unique, numbers only, max 6
  assert.equal(many.focus, 2)
  assert.equal(many.layout, "focus")
  assert.deepEqual(writePlaybackUrl({ ...many, t: null, profile: null }), { cameras: "3,1,2,9,8,7", focus: "2", layout: "focus" })
  const bad = readPlaybackUrl(new URLSearchParams("cameras=1,2&focus=99&layout=9x9&t=nonsense"))
  assert.equal(bad.focus, 1)
  assert.equal(bad.layout, "auto")
  assert.equal(bad.t, null)
  assert.equal(writePlaybackUrl({ ...bad, layout: "auto" }).layout, undefined)
  assert.equal(playbackLinkFor([5, 6, 5], new Date(T0)), "/playback?cameras=5%2C6&focus=5&t=2026-11-29T10%3A00%3A00.000Z")
})

test("media time -> wall time (the tile's own clock), round trip with mediaTimeFor", () => {
  const frags = [
    { start: 0, duration: 60, programDateTime: T0 },
    { start: 60, duration: 60, programDateTime: T0 + 300_000 }, // after a 4 min gap
  ]
  assert.equal(wallFor(frags, 30), T0 + 30_000)
  assert.equal(wallFor(frags, 75.5), T0 + 315_500)
  assert.equal(wallFor(frags, 120), T0 + 360_000) // the very end
  assert.equal(wallFor(frags, 500), null)
  for (const T of [T0 + 1000, T0 + 59_000, T0 + 300_000, T0 + 330_250]) {
    const m = mediaTimeFor(frags, T)
    assert.ok("time" in m)
    assert.equal(wallFor(frags, m.time), T)
  }
})

test("keyframes-only tiles: one GOP behind is fine, no nudge; paused (dragging) seeks to the keyframe at T", () => {
  const T = T0
  assert.equal(trickDriftAction(T - 3000, T, 8, true).kind, "none")
  assert.equal(trickDriftAction(T - TRICK_BEHIND_MIN_MS - 1, T, 8, true).kind, "seek")
  assert.equal(trickDriftAction(T - 7000, T, 16, true).kind, "none")
  assert.equal(trickDriftAction(T - 9000, T, 16, true, 10_000).kind, "none")
  assert.equal(trickDriftAction(T + 2000, T, 16, true).kind, "seek")
  assert.equal(trickDriftAction(T - 800, T, 16, false).kind, "none")
  assert.equal(trickDriftAction(T - 1500, T, 16, false).kind, "seek")
  assert.equal(trickDriftAction(T + 200, T, 16, false).kind, "seek")
})
