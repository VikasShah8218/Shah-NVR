/**
 * Camera tour ("auto jump", docs/CUSTOM_GRID_PLAN.md Phase 2): the grid shows the next cameras every N seconds and
 * loops forever. Pure module: no React, no browser APIs. The desktop app has the same rules in
 * `nvr_desktop/app/features/live/tour.py`; both are tested with `tests/fixtures/tour_cases.json`.
 */

export type TourSource = "all" | "group" | "location" | "list"

export interface TourSettings {
  source: TourSource
  groupId?: number | null
  locationId?: number | null
  /** hand-picked cameras, in the user's order */
  ids?: number[]
  /** for the label only */
  name?: string
  seconds: number
  skipOffline: boolean
  pauseOnUse: boolean
}

export const TOUR_MIN_SECONDS = 10
export const TOUR_MAX_SECONDS = 600
export const TOUR_MAX_LIST = 200
export const TOUR_PRESETS = [10, 30, 60, 120, 300]

export const DEFAULT_TOUR: TourSettings = { source: "all", seconds: 60, skipOffline: true, pauseOnUse: true }

/** Why the settings can't run, or null. */
export function validateTour(t: Partial<TourSettings> | null | undefined): string | null {
  if (!t || typeof t !== "object") return "No tour settings."
  if (!Number.isInteger(t.seconds) || t.seconds! < TOUR_MIN_SECONDS || t.seconds! > TOUR_MAX_SECONDS)
    return `Time per page must be ${TOUR_MIN_SECONDS} seconds to ${TOUR_MAX_SECONDS / 60} minutes.`
  if (typeof t.skipOffline !== "boolean" || typeof t.pauseOnUse !== "boolean") return "Broken tour settings."
  switch (t.source) {
    case "all":
      return null
    case "group":
      return Number.isInteger(t.groupId) ? null : "Pick a group."
    case "location":
      return Number.isInteger(t.locationId) ? null : "Pick a location."
    case "list": {
      const ids = t.ids
      if (!Array.isArray(ids) || ids.length === 0) return "Pick at least one camera."
      if (ids.length > TOUR_MAX_LIST) return `A camera list can have at most ${TOUR_MAX_LIST} cameras.`
      if (!ids.every((id) => Number.isInteger(id))) return "Broken camera list."
      if (new Set(ids).size !== ids.length) return "A camera is in the list twice."
      return null
    }
    default:
      return "Pick which cameras the tour shows."
  }
}

/** A clean copy with only the fields of its source (null when not valid). */
export function cleanTour(t: unknown): TourSettings | null {
  const v = t as TourSettings
  if (validateTour(v) !== null) return null
  const out: TourSettings = { source: v.source, seconds: v.seconds, skipOffline: v.skipOffline, pauseOnUse: v.pauseOnUse }
  if (v.source === "group") out.groupId = v.groupId
  if (v.source === "location") out.locationId = v.locationId
  if (v.source === "list") out.ids = [...v.ids!]
  if (typeof v.name === "string" && v.name) out.name = v.name.slice(0, 80)
  return out
}

/** Pages needed for `total` cameras at `tiles` per page (0 cameras = 0 pages). */
export const pageCount = (total: number, tiles: number) => (total > 0 && tiles > 0 ? Math.ceil(total / tiles) : 0)

/** The page after `page`; after the last page back to 1 (0 pages = 0). */
export const nextPage = (page: number, pages: number) => (pages <= 0 ? 0 : page >= pages || page < 1 ? 1 : page + 1)

/** Cameras of a hand-picked list on one page, in the user's order (offline ones left out when `online` is given). */
export function listPage(ids: number[], online: number[] | null, page: number, tiles: number): number[] {
  const on = online ? new Set(online) : null
  const shown = on ? ids.filter((id) => on.has(id)) : ids
  return shown.slice((page - 1) * tiles, page * tiles)
}

/** Cameras a hand-picked list shows in one loop (for its page count). */
export const listTotal = (ids: number[], online: number[] | null) =>
  online ? ids.filter((id) => new Set(online).has(id)).length : ids.length

/** Seconds left on the countdown when the next page is loaded ahead: 10 s, or half the interval when shorter than 20 s. */
export const prefetchAt = (seconds: number) => (seconds >= 20 ? 10 : Math.floor(seconds / 2))

export type PauseKind = "" | "manual" | "use"

export interface ClockState {
  seconds: number
  secondsLeft: number
  /** "manual" = ⏸ (stays until ▶); "use" = the operator used the grid (resumes after `resumeIn` quiet seconds) */
  paused: PauseKind
  resumeIn: number
  pauseOnUse: boolean
}

export const startClock = (seconds: number, pauseOnUse: boolean): ClockState =>
  ({ seconds, secondsLeft: seconds, paused: "", resumeIn: 0, pauseOnUse })

export type TickResult = "" | "prefetch" | "switch"

/** One second passes. Returns what is due: load the next page ahead ("prefetch") or show it ("switch"). */
export function tick(c: ClockState): { clock: ClockState; due: TickResult } {
  if (c.paused === "manual") return { clock: c, due: "" }
  if (c.paused === "use") {
    const resumeIn = c.resumeIn - 1
    return { clock: resumeIn <= 0 ? { ...c, paused: "", resumeIn: 0 } : { ...c, resumeIn }, due: "" }
  }
  const left = c.secondsLeft - 1
  if (left <= 0) return { clock: { ...c, secondsLeft: c.seconds }, due: "switch" }
  return { clock: { ...c, secondsLeft: left }, due: left === prefetchAt(c.seconds) ? "prefetch" : "" }
}

/** The operator used the grid: pause until one full interval passes without use (if the setting is on). */
export function touch(c: ClockState): ClockState {
  if (!c.pauseOnUse || c.paused === "manual") return c
  return { ...c, paused: "use", resumeIn: c.seconds }
}

export const pause = (c: ClockState): ClockState => ({ ...c, paused: "manual", resumeIn: 0 })
export const resume = (c: ClockState): ClockState => ({ ...c, paused: "", resumeIn: 0 })
/** ⏭ or ‹ › while touring: the countdown starts again. */
export const restart = (c: ClockState): ClockState => ({ ...c, secondsLeft: c.seconds })

/** "1:05" / "42 s" for the toolbar. */
export const formatLeft = (s: number) => (s >= 60 ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` : `${s} s`)

export const SOURCE_LABEL: Record<TourSource, string> = { all: "All cameras", group: "A group", location: "A location", list: "Camera list" }

/** Short name of what a tour shows ("All cameras", the group / location name, "7 cameras"). */
export function tourLabel(s: TourSettings | null): string {
  if (!s) return ""
  if (s.source === "all") return "All cameras"
  if (s.source === "list") return `${s.ids?.length ?? 0} cameras`
  return s.name || SOURCE_LABEL[s.source]
}
