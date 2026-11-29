/**
 * Playback page URL (docs/SYNC_PLAYBACK_PLAN.md §4.1): one camera keeps the old `?camera=1&profile=main&t=…`;
 * 2–6 cameras use `?cameras=1,2,3&focus=2&layout=2x2&profile=main&t=…`. Pure (tests/syncUrl.test.ts).
 */
import { LAYOUTS, type LayoutId, MAX_SYNC_CAMERAS } from "./syncClock.ts"

export interface PlaybackUrlState {
  cameras: number[] // ordered, unique, at most 6; [focus] for a single camera
  focus: number | null
  layout: LayoutId
  profile: string | null
  t: Date | null
}

const ids = (text: string | null) =>
  (text ?? "").split(",").map((x) => Number(x.trim())).filter((n) => Number.isInteger(n) && n > 0)

export function readPlaybackUrl(p: URLSearchParams): PlaybackUrlState {
  const cameras = [...new Set([...ids(p.get("cameras")), ...ids(p.get("camera"))])].slice(0, MAX_SYNC_CAMERAS)
  const focusParam = Number(p.get("focus"))
  const focus = cameras.includes(focusParam) ? focusParam : cameras[0] ?? null
  const layoutParam = p.get("layout") as LayoutId | null
  const tParam = p.get("t")
  const t = tParam ? new Date(tParam) : null
  return {
    cameras,
    focus,
    layout: layoutParam && (LAYOUTS as readonly string[]).includes(layoutParam) ? layoutParam : "auto",
    profile: p.get("profile"),
    t: t && !Number.isNaN(t.getTime()) ? t : null,
  }
}

export function writePlaybackUrl(s: PlaybackUrlState): Record<string, string> {
  const out: Record<string, string> = {}
  if (s.cameras.length > 1) {
    out.cameras = s.cameras.join(",")
    if (s.focus != null) out.focus = String(s.focus)
    if (s.layout !== "auto") out.layout = s.layout
  } else if (s.focus != null || s.cameras.length) {
    out.camera = String(s.focus ?? s.cameras[0])
  }
  if (s.profile) out.profile = s.profile
  if (s.t) out.t = s.t.toISOString()
  return out
}

/** Live View "Playback these cameras": the first 6 shown cameras, from one minute ago. */
export function playbackLinkFor(cameraIds: number[], at: Date): string {
  const cams = [...new Set(cameraIds)].slice(0, MAX_SYNC_CAMERAS)
  const q = new URLSearchParams(writePlaybackUrl({ cameras: cams, focus: cams[0] ?? null, layout: "auto", profile: null, t: at }))
  return `/playback?${q}`
}
