// Live status + event pulses on the map (docs/MAP_M2B_PLAN.md §3.1, §3.4). Pure: unit-tested in tests/map.test.ts.
import type { MapFeatures } from "@/api/types"

type State = MapFeatures["cameras"][number]["state"]

/** The features with each camera's state from the latest activity poll. The same object back when nothing changed,
 *  so the map layers are not rebuilt every 5 s. */
export function mergeStates(data: MapFeatures | undefined, live: { offline: Set<number>; disabled: Set<number> } | undefined) {
  if (!data || !live) return data
  let changed = false
  const cameras = data.cameras.map((c) => {
    const state: State = live.disabled.has(c.id) ? "disabled" : live.offline.has(c.id) ? "offline" : "online"
    if (state === c.state) return c
    changed = true
    return { ...c, state }
  })
  return changed ? { ...data, cameras } : data
}

/** Cameras that went from online to offline between two states (for the red pulse). */
export function wentOffline(before: Map<number, State>, cameras: { id: number; state: State }[]): number[] {
  return cameras.filter((c) => c.state === "offline" && before.get(c.id) === "online").map((c) => c.id)
}

/** "just now", "14 min", "3 h 5 min", "2 days" since an ISO time. */
export function sinceText(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return ""
  const s = Math.max(0, Math.round((now - Date.parse(iso)) / 1000))
  if (s < 60) return "just now"
  const m = Math.floor(s / 60)
  if (m < 60) return `${m} min`
  const h = Math.floor(m / 60)
  if (h < 48) return m % 60 ? `${h} h ${m % 60} min` : `${h} h`
  return `${Math.floor(h / 24)} days`
}

/** Pulse colour of an event type (MAP_M2B_PLAN §3.4) and of a camera going offline. */
export const PULSE = { offline: "#e5534b", motion: "#e8a838", anpr: "#5aa7ff", analytics: "#b48cff", other: "#f2f4f8" }

export function pulseColor(type: string): string {
  const t = type.toLowerCase()
  if (t === "video_loss") return PULSE.offline
  if (t.includes("motion")) return PULSE.motion
  if (t.includes("anpr") || t.includes("plate") || t.includes("lpr")) return PULSE.anpr
  if (["analytics", "va", "onvif", "intrusion", "line", "face", "person", "vehicle"].some((k) => t.includes(k))) return PULSE.analytics
  return PULSE.other
}
