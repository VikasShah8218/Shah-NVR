/**
 * Pop-out Live windows, the parts with no browser or React (docs/CUSTOM_GRID_PLAN.md §11.3). Tested in
 * tests/screens.test.ts; `screens.ts` wires them to BroadcastChannel, the session and the page.
 *
 * One main tab ("main", its id kept in its sessionStorage so a reload keeps it) and its pop-outs (slots 2–5) talk
 * over one BroadcastChannel. Every message carries the main tab's id, so two main tabs never mix their windows.
 */

export const FIRST_SLOT = 2
export const MAX_EXTRA_WINDOWS = 4
/** all windows together playing more than this many tiles shows the load warning once per session (D14) */
export const TILE_WARNING = 32

export type ScreenMessage<S = unknown, G = unknown> = { main: string } & (
  /** a pop-out says it is there (on open, on a main-tab reload, and every few seconds with its tile count) */
  | { type: "hello"; slot: number; tiles: number; title: string; since: number }
  /** a pop-out closed */
  | { type: "bye"; slot: number }
  /** the main tab (re)started: pop-outs answer with hello */
  | { type: "main-hello" }
  /** a pop-out needs a valid session (follower mode: it never refreshes by itself) */
  | { type: "need-session"; request: string }
  /** the main tab's session, on every change and as the answer to need-session */
  | { type: "session"; session: S | null; request?: string }
  /** the main tab tells pop-outs to close: all of them, or one slot */
  | { type: "close"; slot: number | null }
  /** a pop-out hands its grid back to the main window */
  | { type: "back"; slot: number; grid: G; request: string }
  | { type: "back-result"; request: string; ok: boolean }
  /** a tile turned its sound on in window `from`: every other window mutes (D11) */
  | { type: "audio"; from: string }
  /** a PTZ panel opened in window `from`: every other window hides its own (D12) */
  | { type: "ptz"; from: string }
)

const TYPES = new Set(["hello", "bye", "main-hello", "need-session", "session", "close", "back", "back-result", "audio", "ptz"])

/** A message from the channel, or null when it is not one of ours (or for another main tab). */
export function readMessage<S, G>(data: unknown, main: string): ScreenMessage<S, G> | null {
  if (!data || typeof data !== "object") return null
  const m = data as Record<string, unknown>
  if (m.main !== main || typeof m.type !== "string" || !TYPES.has(m.type)) return null
  if ((m.type === "hello" || m.type === "bye" || m.type === "back") && !validSlot(m.slot)) return null
  return m as ScreenMessage<S, G>
}

export const validSlot = (slot: unknown): slot is number =>
  typeof slot === "number" && Number.isInteger(slot) && slot >= FIRST_SLOT && slot < FIRST_SLOT + MAX_EXTRA_WINDOWS

/** The setting "Extra Live windows" (0 = off … 4). */
export const clampAllowed = (n: unknown): number =>
  typeof n === "number" && Number.isFinite(n) ? Math.max(0, Math.min(MAX_EXTRA_WINDOWS, Math.trunc(n))) : 0

export interface OpenScreen {
  slot: number
  tiles: number
  title: string
  /** when the window was opened (its order decides which windows are "newest") */
  since: number
}

/** The main tab's list of its open pop-outs. */
export class ScreenRegistry {
  private readonly items = new Map<number, OpenScreen>()

  list(): OpenScreen[] {
    return [...this.items.values()].sort((a, b) => a.slot - b.slot)
  }

  get count(): number {
    return this.items.size
  }

  has(slot: number): boolean {
    return this.items.has(slot)
  }

  /** The lowest free slot number within the allowed count, or null when the cap is reached (or the setting is off). */
  nextSlot(allowed: number): number | null {
    const cap = clampAllowed(allowed)
    if (this.items.size >= cap) return null
    for (let slot = FIRST_SLOT; slot < FIRST_SLOT + MAX_EXTRA_WINDOWS; slot++) if (!this.items.has(slot)) return slot
    return null
  }

  /** A pop-out said hello (new or known), with the time it was opened. Returns true when it was not known before. */
  seen(slot: number, tiles: number, title: string, since: number): boolean {
    const known = this.items.get(slot)
    this.items.set(slot, { slot, tiles: Math.max(0, Math.trunc(tiles) || 0), title, since: Number.isFinite(since) ? since : known?.since ?? 0 })
    return !known
  }

  gone(slot: number): boolean {
    return this.items.delete(slot)
  }

  clear(): void {
    this.items.clear()
  }

  /** Tiles playing in the pop-outs (the main window adds its own). */
  tiles(): number {
    let n = 0
    for (const s of this.items.values()) n += s.tiles
    return n
  }

  /** The windows to close when the setting is lowered to `allowed`: the newest ones first. */
  overCap(allowed: number): number[] {
    const extra = this.items.size - clampAllowed(allowed)
    if (extra <= 0) return []
    return [...this.items.values()].sort((a, b) => b.since - a.since || b.slot - a.slot).slice(0, extra).map((s) => s.slot)
  }
}

/** Whether the load warning should show: once per session, when every window together plays more than 32 tiles. */
export const shouldWarn = (totalTiles: number, warnedAlready: boolean): boolean => !warnedAlready && totalTiles > TILE_WARNING

/**
 * Pop-out side of the session (follower mode). The pop-out never refreshes the sign-in itself: refresh tokens rotate
 * and the Auth Server signs the user out when an old one is reused, and a pop-out's sessionStorage is a copy of the
 * main tab's. It asks the main tab, which refreshes (if needed) and answers with its session.
 */
export class SessionFollower<S> {
  private readonly waiting = new Map<string, { resolve: (s: S | null) => void; timer: ReturnType<typeof setTimeout> }>()
  private counter = 0
  private readonly post: (msg: { type: "need-session"; request: string }) => void
  private readonly timeoutMs: number

  constructor(post: (msg: { type: "need-session"; request: string }) => void, timeoutMs = 10_000) {
    this.post = post
    this.timeoutMs = timeoutMs
  }

  /** Ask the main tab for a valid session. Rejects when it does not answer in time (treated like a network error). */
  request(): Promise<S | null> {
    const request = `r${++this.counter}-${Math.random().toString(36).slice(2, 8)}`
    return new Promise<S | null>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.waiting.delete(request)
        reject(new Error("The main window did not answer"))
      }, this.timeoutMs)
      this.waiting.set(request, { resolve, timer })
      this.post({ type: "need-session", request })
    })
  }

  /** A session message arrived. Answers the matching request, if any. */
  received(session: S | null, request?: string): void {
    if (!request) return
    const w = this.waiting.get(request)
    if (!w) return
    clearTimeout(w.timer)
    this.waiting.delete(request)
    w.resolve(session)
  }

  get pending(): number {
    return this.waiting.size
  }
}

/** "Live 2 · Night patrol" */
export const screenTitle = (slot: number, name: string) => `Live ${slot}${name ? ` · ${name}` : ""}`
