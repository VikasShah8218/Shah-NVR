// Where the page runs (docs/DESKTOP_MAP_PLAN.md §3.1). The web app is its own host: share links use this
// address, copying uses the browser clipboard and video plays in the page. The desktop app embeds the map page and
// sets its own host: links need the web address it knows (none = no link buttons), video is a native player on top.

/** A native live player drawn over a box of the page (the desktop's mpv tile). */
export interface NativeVideo {
  /** play `cameraId` / `profile` over `rect` (CSS pixels, viewport coordinates); called again when the box moves */
  show(cameraId: number, profile: string, rect: { x: number; y: number; width: number; height: number }): void
  hide(): void
  /** the big view (the desktop's own dialog) */
  expand(cameraId: number, profile: string): void
  /** the playing size ("1920×1080"); returns the unsubscribe function */
  onInfo(listener: (cameraId: number, text: string) => void): () => void
}

export interface Host {
  /** start of share links (`<origin>/map?…`); null = links cannot be made here */
  origin: string | null
  copy(text: string): Promise<void>
  video: NativeVideo | null
  /** Shift + right-click opens the browser's own menu (not in the desktop app) */
  browserMenu: boolean
  /** "is this node's LAN address reachable?" without the browser's CORS rules (the desktop asks from Python:
   *  nodes allow only the web app's origin). Undefined = a normal fetch. */
  probe?: (pingUrl: string) => Promise<boolean>
}

const webHost: Host = {
  origin: typeof window !== "undefined" ? window.location.origin : null,
  copy: (text) => navigator.clipboard?.writeText(text) ?? Promise.reject(new Error("no clipboard")),
  video: null,
  browserMenu: true,
}

let current: Host = webHost

export const host = (): Host => current
export function setHost(next: Host): void {
  current = next
}
