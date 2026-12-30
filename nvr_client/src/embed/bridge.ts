// The desktop app's side of the embedded map (docs/DESKTOP_MAP_PLAN.md §3): a Qt WebChannel object `mapHost`.
// Central calls go through it (Python adds the signed-in session: no token in this page, no CORS on central);
// page changes outside the map, copying and the native video are its other jobs.

export const CENTRAL = "http://central.nvr-desktop.invalid" // never reached: the fetch shim answers it

export interface EmbedInit {
  user: { id: string; username: string; display_name: string; is_admin: boolean; permissions: number[]; roles?: string[] }
  authEnabled: boolean
  /** web app address for share links ("" = none) */
  webUrl: string
  nodeAccess: "auto" | "lan" | "public"
  /** where the page starts: "/map?camera=12" */
  path: string
  /** sessionStorage of the last visit in this app run */
  session: Record<string, string>
}

interface QtSignal<A extends unknown[]> { connect(fn: (...args: A) => void): void; disconnect(fn: (...args: A) => void): void }

export interface MapHostObject {
  init: EmbedInit
  request(id: number, method: string, path: string, contentType: string, body: string): void
  reply: QtSignal<[number, number, string, string]>
  navigate(path: string): void
  probe(id: number, pingUrl: string): void
  probed: QtSignal<[number, boolean]>
  copy(text: string): void
  saveSession(key: string, value: string): void
  video(cameraId: number, profile: string, x: number, y: number, width: number, height: number): void
  videoHide(): void
  expand(cameraId: number, profile: string): void
  videoInfo: QtSignal<[number, string]>
  /** desktop → page: "/map?camera=12" (Show on map while the page is open) */
  go: QtSignal<[string]>
}

declare global {
  interface Window {
    qt?: { webChannelTransport: unknown }
    QWebChannel?: new (transport: unknown, ready: (channel: { objects: Record<string, unknown> }) => void) => unknown
  }
}

export function connect(): Promise<MapHostObject> {
  return new Promise((resolve, reject) => {
    if (!window.QWebChannel || !window.qt) return reject(new Error("This page runs inside the desktop app only."))
    new window.QWebChannel(window.qt.webChannelTransport, (channel) => resolve(channel.objects.mapHost as MapHostObject))
  })
}

/** fetch() for CENTRAL goes to Python; everything else (map tiles, node pictures) is a normal request. */
export function installFetch(bridge: MapHostObject): void {
  const realFetch = window.fetch.bind(window)
  const pending = new Map<number, { resolve: (r: Response) => void; reject: (e: Error) => void }>()
  let next = 1
  bridge.reply.connect((id, status, contentType, body) => {
    const p = pending.get(id)
    if (!p) return
    pending.delete(id)
    if (status < 200 || status > 599) return p.reject(new TypeError("Failed to fetch"))
    const empty = status === 204 || status === 304
    p.resolve(new Response(empty ? null : body, { status, headers: contentType ? { "Content-Type": contentType } : {} }))
  })
  window.fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const req = input instanceof Request ? input : new Request(input, init)
    if (!req.url.startsWith(CENTRAL + "/")) return realFetch(input, init)
    const url = new URL(req.url)
    const body = req.method === "GET" || req.method === "HEAD" ? "" : await req.text()
    const id = next++
    return new Promise<Response>((resolve, reject) => {
      pending.set(id, { resolve, reject })
      req.signal?.addEventListener("abort", () => {
        if (pending.delete(id)) reject(new DOMException("Aborted", "AbortError"))
      })
      bridge.request(id, req.method, url.pathname + url.search, req.headers.get("Content-Type") ?? "", body)
    })
  }
}

/** sessionStorage lasts for one page load here; the bridge keeps it for the whole app run (the web keeps it per tab). */
export function mirrorSession(bridge: MapHostObject): void {
  for (const [k, v] of Object.entries(bridge.init.session ?? {})) {
    try { sessionStorage.setItem(k, v) } catch { /* ignore */ }
  }
  const setItem = Storage.prototype.setItem
  Storage.prototype.setItem = function (this: Storage, key: string, value: string) {
    setItem.call(this, key, value)
    if (this === sessionStorage) bridge.saveSession(key, value)
  }
}

/** Node LAN probe through Python (no CORS there); answers come back as `probed(id, reachable)`. */
export function makeProbe(bridge: MapHostObject): (pingUrl: string) => Promise<boolean> {
  const pending = new Map<number, (ok: boolean) => void>()
  let next = 1
  bridge.probed.connect((id, ok) => {
    pending.get(id)?.(ok)
    pending.delete(id)
  })
  return (pingUrl) => new Promise<boolean>((resolve) => {
    const id = next++
    pending.set(id, resolve)
    setTimeout(() => { if (pending.delete(id)) resolve(false) }, 4000)
    bridge.probe(id, pingUrl)
  })
}
