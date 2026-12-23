/**
 * Live pause / resume rules (docs/LIVE_PAUSE_RESUME_PLAN.md). A tile pauses when the main-stream view opens, the
 * Live page is left (kept alive 120 s), the browser tab is hidden or the tile scrolls out of view.
 *
 * Measured 2026-12-23 (16 sub tiles, MediaMTX, Chrome):
 * - WebRTC cannot be paused: with the video element paused, bytes and decoded frames go on, only drawing stops.
 *   Resume = play(): 11 ms, already live. So it is kept "warm" a short time, then closed.
 * - hls.js stopLoad(): no requests while paused. startLoad() + jump to the live edge after 5 / 20 s: ~55 ms, back at
 *   normal delay; after 40 s the node has dropped the HLS session (levelLoadError) → reload.
 * - A fresh connect costs 1.3 s (HLS) / 2.7 s (WebRTC): that is what the frozen frame hides.
 */

export type LiveMode = "webrtc" | "hls"

/** WebRTC: keep the paused connection this long (still uses network + decode), then close it. */
export const WEBRTC_WARM_MS = 10_000
/** HLS: a stopped hls.js session can resume this long (the node drops it after ~35 s). */
export const HLS_RESUME_MS = 25_000
/** After a resume that reloads: keep the frozen frame and no error overlay this long, retrying quickly. */
export const QUIET_RECONNECT_MS = 60_000
/** Retry interval inside the quiet window. */
export const QUIET_RETRY_MS = 2_000
/** Reloads on resume start one per this gap (many tiles must not hit the node at the same moment). */
export const STAGGER_MS = 60
/** The Live page stays mounted (hidden, tiles paused) this long after leaving it. */
export const LIVE_KEEP_ALIVE_MS = 120_000
/** Releasing a kept page: one tile per this gap. */
export const RELEASE_GAP_MS = 60

/** How long a paused connection is kept. 0 = drop it at once (nothing playing). */
export function keepMs(mode: LiveMode | null, playing: boolean): number {
  if (!playing || !mode) return 0
  return mode === "webrtc" ? WEBRTC_WARM_MS : HLS_RESUME_MS
}

/** On resume: continue the kept connection, or reload behind the frozen frame. */
export function resumeAction(mode: LiveMode | null, pausedForMs: number, connected: boolean): "unpause" | "reload" {
  if (!connected || !mode) return "reload"
  return pausedForMs <= keepMs(mode, true) ? "unpause" : "reload"
}

/** Spreads starts: each call returns how long to wait so starts are at least `gap` ms apart. */
export class Stagger {
  private next = 0
  private readonly gap: number
  constructor(gap = STAGGER_MS) {
    this.gap = gap
  }
  delay(now: number): number {
    const at = Math.max(now, this.next)
    this.next = at + this.gap
    return at - now
  }
}

/** One queue for the whole page (all tiles). */
export const reloadQueue = new Stagger()

/** A still of the video's current frame (null when it has none), e.g. to start the main-stream view from it. */
export function copyFrame(video: HTMLVideoElement | null): HTMLCanvasElement | null {
  if (!video || video.readyState < 2 || !video.videoWidth) return null
  const canvas = document.createElement("canvas")
  canvas.width = video.videoWidth
  canvas.height = video.videoHeight
  try {
    canvas.getContext("2d")?.drawImage(video, 0, 0)
  } catch {
    return null
  }
  return canvas
}
