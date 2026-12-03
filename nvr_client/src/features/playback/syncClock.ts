/**
 * Synchronized multi-camera playback (docs/SYNC_PLAYBACK_PLAN.md): the pure maths. No React / DOM, so it runs under
 * `node --test` (tests/syncClock.test.ts).
 *
 * One master clock `T` (wall time, ms epoch) for the page; every tile follows it:
 * - drift (tile wall − T) over the seek limit → seek; over the tolerance → nudge the tile's speed ±10 %;
 * - T inside a camera's recording gap → that tile waits ("No recording · next at …");
 * - recordings have gaps, so a tile's media time is not wall time: `mediaTimeFor` maps T through the playlist's
 *   program-date-times.
 */

export const MAX_SYNC_CAMERAS = 6

// ---------------------------------------------------------------- master clock

/** The clock is anchored: T = wall + (now − perf) × speed while playing. Every change makes a new anchor. */
export interface ClockAnchor {
  wall: number
  perf: number
  speed: number
  playing: boolean
}

export const clockAt = (a: ClockAnchor, perfNow: number): number =>
  a.playing ? a.wall + (perfNow - a.perf) * a.speed : a.wall

export function reanchor(a: ClockAnchor, perfNow: number, change: Partial<Omit<ClockAnchor, "perf">> = {}): ClockAnchor {
  return {
    wall: change.wall ?? clockAt(a, perfNow),
    perf: perfNow,
    speed: change.speed ?? a.speed,
    playing: change.playing ?? a.playing,
  }
}

// ---------------------------------------------------------------- drift

export type DriftAction = { kind: "none"; rate: number } | { kind: "nudge"; rate: number } | { kind: "seek" }

/** ms: inside `ok` nothing happens; over `seek` the tile jumps. High speeds are looser (each seek costs a re-buffer). */
export const driftLimits = (speed: number) => (speed > 4 ? { ok: 1000, seek: 3000, settle: 400 } : { ok: 250, seek: 1000, settle: 100 })

/** Paused tiles must show the exact frame: anything over this is a seek. */
export const PAUSED_SEEK_MS = 120

/**
 * What a tile should do. `nudging`: the tile is already being nudged; it keeps going until within `settle`
 * (hysteresis, so the rate doesn't flip at the tolerance edge).
 */
export function driftAction(tileWall: number, T: number, speed: number, playing: boolean, nudging = false): DriftAction {
  const d = tileWall - T
  const ad = Math.abs(d)
  if (!playing) return ad > PAUSED_SEEK_MS ? { kind: "seek" } : { kind: "none", rate: speed }
  const lim = driftLimits(speed)
  if (ad > lim.seek) return { kind: "seek" }
  if (ad > lim.ok || (nudging && ad > lim.settle)) return { kind: "nudge", rate: speed * (d > 0 ? 0.9 : 1.1) }
  return { kind: "none", rate: speed }
}

/** Keyframes-only tiles: never seek for less than this behind. */
export const TRICK_BEHIND_MIN_MS = 4000

/**
 * A tile playing the keyframes-only playlist shows each keyframe until the next one, so it runs behind T by up to
 * one GOP (`gopMs`, estimated from the keyframe steps; 0 = unknown) and never nudges: it seeks only when clearly off.
 * Paused (the playhead is dragged): the keyframe at or before T, so up to one GOP (min 1 s) behind.
 */
export function trickDriftAction(tileWall: number, T: number, speed: number, playing: boolean, gopMs = 0): DriftAction {
  const d = tileWall - T
  if (!playing) return d > PAUSED_SEEK_MS || -d > Math.max(1000, 1.5 * gopMs) ? { kind: "seek" } : { kind: "none", rate: speed }
  const behindOk = Math.max(TRICK_BEHIND_MIN_MS, 500 * speed, 1.5 * gopMs)
  return d > 1000 || -d > behindOk ? { kind: "seek" } : { kind: "none", rate: speed }
}

// ---------------------------------------------------------------- recorded ranges / gaps

export type Range = [number, number]

/** Merged, sorted recorded ranges of one camera (from its day timeline). */
export const recordedAt = (ranges: Range[], T: number): boolean => ranges.some(([a, b]) => T >= a && T < b)

/** Start of the next recording after T, or null. */
export function nextRecorded(ranges: Range[], T: number): number | null {
  let best: number | null = null
  for (const [a] of ranges) if (a > T && (best == null || a < best)) best = a
  return best
}

/** All tiles in a gap: the earliest moment any of them has video again (null = nothing more today). */
export function nextRecordedAny(perCamera: Range[][], T: number): number | null {
  const next = perCamera.map((r) => nextRecorded(r, T)).filter((t): t is number => t != null)
  return next.length ? Math.min(...next) : null
}

// ---------------------------------------------------------------- wall -> media position

/** One playlist fragment as hls.js knows it: media start / duration in seconds, program-date-time in ms epoch. */
export interface Frag {
  start: number
  duration: number
  programDateTime: number | null
}

/**
 * Media time (seconds) that shows wall time T, or a reason it can't: `before` / `after` the loaded playlist (load a
 * new one from T), `gap` (T falls between two fragments).
 */
export function mediaTimeFor(frags: Frag[], T: number): { time: number } | { miss: "before" | "after" | "gap" } {
  const dated = frags.filter((f) => f.programDateTime != null)
  if (!dated.length) return { miss: "before" }
  const first = dated[0]
  const last = dated[dated.length - 1]
  if (T < first.programDateTime!) return { miss: "before" }
  if (T >= last.programDateTime! + last.duration * 1000) return { miss: "after" }
  for (const f of dated) {
    const a = f.programDateTime!
    if (T >= a && T < a + f.duration * 1000) return { time: f.start + (T - a) / 1000 }
  }
  return { miss: "gap" }
}

/** Wall time (ms) shown at media time `t` (seconds), from the fragment that holds it; null when unknown. */
export function wallFor(frags: Frag[], t: number): number | null {
  for (const f of frags) {
    if (f.programDateTime != null && t >= f.start && t < f.start + f.duration) return f.programDateTime + (t - f.start) * 1000
  }
  const last = frags.at(-1)
  if (last?.programDateTime != null && Math.abs(t - (last.start + last.duration)) < 0.05) return last.programDateTime + last.duration * 1000
  return null
}

// ---------------------------------------------------------------- layouts

export const LAYOUTS = ["auto", "1", "1+1", "1+2", "2x2", "3x2", "focus"] as const
export type LayoutId = (typeof LAYOUTS)[number]
export const LAYOUT_TITLES: Record<LayoutId, string> = {
  auto: "Auto", "1": "1 camera", "1+1": "Side by side", "1+2": "1 big + 2", "2x2": "2 × 2", "3x2": "3 × 2",
  focus: "Focus + strip",
}

export function autoLayout(n: number): Exclude<LayoutId, "auto"> {
  return n <= 1 ? "1" : n === 2 ? "1+1" : n === 3 ? "1+2" : n === 4 ? "2x2" : "3x2"
}

export interface Cell {
  cameraId: number
  col: number // 1-based CSS grid lines
  row: number
  colSpan: number
  rowSpan: number
  big: boolean
}
export interface Arrangement {
  columns: string // CSS grid-template-columns
  rows: string // CSS grid-template-rows
  aspect: number // width / height of the whole grid when every tile is 16:9
  cells: Cell[]
  hidden: number[] // cameras that don't fit this layout (paused, not decoding)
}

/**
 * Where each camera goes. `order` = the user's order (drag to swap); layouts with a big tile put the focused camera
 * there and the others in order.
 */
export function arrange(order: number[], focus: number | null, layout: LayoutId): Arrangement {
  const W = 16 / 9
  const id = layout === "auto" ? autoLayout(order.length) : layout
  const bigFirst = id === "1" || id === "1+2" || id === "focus"
  const ordered = bigFirst && focus != null && order.includes(focus) ? [focus, ...order.filter((c) => c !== focus)] : [...order]
  const cell = (cameraId: number, col: number, row: number, colSpan = 1, rowSpan = 1, big = false): Cell =>
    ({ cameraId, col, row, colSpan, rowSpan, big })
  const fit = (cap: number) => ({ shown: ordered.slice(0, cap), hidden: ordered.slice(cap) })
  switch (id) {
    case "1": {
      const { shown, hidden } = fit(1)
      return { columns: "1fr", rows: "1fr", aspect: W, cells: shown.map((c) => cell(c, 1, 1, 1, 1, true)), hidden }
    }
    case "1+1": {
      const { shown, hidden } = fit(2)
      return { columns: "1fr 1fr", rows: "1fr", aspect: 2 * W, cells: shown.map((c, i) => cell(c, i + 1, 1)), hidden }
    }
    case "1+2": {
      const { shown, hidden } = fit(3)
      const cells = shown.map((c, i) => (i === 0 ? cell(c, 1, 1, 1, 2, true) : cell(c, 2, i)))
      return { columns: "2fr 1fr", rows: "1fr 1fr", aspect: (3 / 2) * W, cells, hidden }
    }
    case "2x2": {
      const { shown, hidden } = fit(4)
      return { columns: "1fr 1fr", rows: "1fr 1fr", aspect: W, cells: shown.map((c, i) => cell(c, (i % 2) + 1, Math.floor(i / 2) + 1)), hidden }
    }
    case "3x2": {
      const { shown, hidden } = fit(6)
      return { columns: "1fr 1fr 1fr", rows: "1fr 1fr", aspect: (3 / 2) * W, cells: shown.map((c, i) => cell(c, (i % 3) + 1, Math.floor(i / 3) + 1)), hidden }
    }
    case "focus": {
      const { shown, hidden } = fit(MAX_SYNC_CAMERAS)
      const strip = Math.max(1, shown.length - 1)
      if (shown.length <= 1) return { columns: "1fr", rows: "1fr", aspect: W, cells: shown.map((c) => cell(c, 1, 1, 1, 1, true)), hidden }
      const cells = shown.map((c, i) => (i === 0 ? cell(c, 1, 1, strip, 1, true) : cell(c, i, 2)))
      // big tile = full width; each strip tile = 1/strip of it: heights strip : 1
      return { columns: `repeat(${strip}, 1fr)`, rows: `${strip}fr 1fr`, aspect: W / (1 + 1 / strip), cells, hidden }
    }
  }
}

// ---------------------------------------------------------------- load

export const HEAVY_UNITS = 6 // six 1080p streams

/** Decoded load in 1080p units (4K = 4). */
export function loadUnits(sizes: { width: number; height: number }[]): number {
  return sizes.reduce((sum, s) => sum + (s.width * s.height) / (1920 * 1080), 0)
}

/** "Heavy" warning text, or null. */
export function heavyWarning(sizes: { name: string; width: number; height: number }[]): string | null {
  const units = loadUnits(sizes)
  if (units <= HEAVY_UNITS + 0.01) return null
  const big = sizes.filter((s) => s.width * s.height > 1920 * 1080 * 1.1)
  const what = big.length ? `${big.length} camera${big.length === 1 ? " is" : "s are"} above 1080p` : `${sizes.length} cameras`
  return `Heavy: ${what}. Playback may stutter. Use the Focus layout or remove a camera.`
}

/** True when the segment codec is H.265 / HEVC. */
export const isHevc = (codec: string | null | undefined) => /265|hevc|hvc1|hev1/i.test(codec ?? "")
