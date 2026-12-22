/**
 * Pop-out Live windows (docs/CUSTOM_GRID_PLAN.md §11.3): the BroadcastChannel between the main tab and its pop-outs.
 *
 * - main.tsx calls `initMain()` in a normal tab and `initPopout()` on /live/screen/<slot>.
 * - Main tab: keeps the list of its pop-outs (slots 2–5), answers their session requests (they are followers, see
 *   session.ts), closes them all on sign-out / user switch, shows the load warning, takes a grid handed back.
 * - Pop-out: says hello (tile count + title) every few seconds, closes when the main tab closes or says so, and
 *   never reopens after a browser restart (its grid lives in its own sessionStorage only).
 * - Both: one tile with sound and one PTZ panel in the whole app (D11, D12).
 * Pure parts (slots, messages, follower) are in screensCore.ts.
 */

import { useSyncExternalStore } from "react"
import { toast } from "sonner"
import { adoptSession, getSession, refreshSession, setFollower, subscribe as onSession, type Session } from "./auth/session"
import {
  readMessage, ScreenRegistry, type ScreenMessage, screenTitle, SessionFollower, shouldWarn, TILE_WARNING, validSlot,
} from "./screensCore"

export { screenTitle }

const CHANNEL = "shah-nvr.screens"
const MAIN_ID_KEY = "shah-nvr.screens.main"
const WARNED_KEY = "shah-nvr.screens.warned"
const SINCE_KEY = "shah-nvr.screens.since"
const HANDOVER_PREFIX = "shah-nvr.live.handover."
/** LivePlayer: a tile turned its sound on (detail = that player's id); every other tile mutes */
export const AUDIO_FOCUS_EVENT = "shah-nvr:live-audio-focus"
const REMOTE = "remote:"

/** What moves between windows: the grid state and the running tour (checked by the Live page, not here). */
export interface HandedGrid {
  state: unknown
  tour: unknown
}

type Role = { kind: "none" } | { kind: "main"; main: string } | { kind: "popout"; main: string; slot: number }

let role: Role = { kind: "none" }
let channel: BroadcastChannel | null = null
const registry = new ScreenRegistry()
const handles = new Map<number, Window>()
let mainTiles = 0
let version = 0
const listeners = new Set<() => void>()
const ptzListeners = new Set<() => void>()
let backHandler: ((grid: HandedGrid) => boolean) | null = null
let handover: { read: boolean; grid: HandedGrid | null } = { read: false, grid: null }
let follower: SessionFollower<Session> | null = null
let popoutInfo = { tiles: 0, title: "", since: 0 }
const backWaits = new Map<string, (ok: boolean) => void>()

function changed(): void {
  version++
  listeners.forEach((fn) => fn())
}

function post(msg: Record<string, unknown>): void {
  if (!channel || role.kind === "none") return
  try {
    channel.postMessage({ ...msg, main: role.main })
  } catch {
    /* closed */
  }
}

const windowId = () => (role.kind === "popout" ? `${role.main}:${role.slot}` : role.kind === "main" ? `${role.main}:1` : "")

function openChannel(onMessage: (m: ScreenMessage<Session, HandedGrid>) => void): boolean {
  if (typeof BroadcastChannel === "undefined" || role.kind === "none") return false
  channel = new BroadcastChannel(CHANNEL)
  channel.onmessage = (event) => {
    const m = readMessage<Session, HandedGrid>(event.data, role.kind === "none" ? "" : role.main)
    if (!m) return
    if (m.type === "audio" && m.from !== windowId()) {
      window.dispatchEvent(new CustomEvent(AUDIO_FOCUS_EVENT, { detail: REMOTE + m.from }))
      return
    }
    if (m.type === "ptz" && m.from !== windowId()) {
      ptzListeners.forEach((fn) => fn())
      return
    }
    onMessage(m)
  }
  // a tile in this window turned its sound on: the other windows mute theirs
  window.addEventListener(AUDIO_FOCUS_EVENT, (event) => {
    const detail = String((event as CustomEvent<string>).detail ?? "")
    if (!detail.startsWith(REMOTE)) post({ type: "audio", from: windowId() })
  })
  return true
}

const newId = () => Math.random().toString(36).slice(2, 10)

// ---------------------------------------------------------------- main tab

/** Called once in a normal tab (not a pop-out). */
export function initMain(): void {
  if (role.kind !== "none") return
  let main = ""
  try {
    main = sessionStorage.getItem(MAIN_ID_KEY) ?? ""
    if (!main) {
      main = newId()
      sessionStorage.setItem(MAIN_ID_KEY, main)
    }
  } catch {
    main = newId()
  }
  role = { kind: "main", main }
  if (!openChannel(onMainMessage)) return
  post({ type: "main-hello" }) // pop-outs that outlived a reload of this tab say hello again

  // the session goes to every pop-out on each change; sign-out or another user closes them all (D13)
  let lastUser = getSession()?.user.id ?? null
  let lastToken = getSession()?.accessToken ?? null
  onSession(() => {
    const s = getSession()
    const user = s?.user.id ?? null
    if (lastUser !== null && user !== lastUser) closeAllScreens()
    else if ((s?.accessToken ?? null) !== lastToken) post({ type: "session", session: s })
    lastUser = user
    lastToken = s?.accessToken ?? null
  })
  // pop-outs closed by the user (their bye may be lost when the browser closes them fast)
  window.setInterval(() => {
    for (const [slot, w] of handles) {
      if (w.closed) {
        handles.delete(slot)
        if (registry.gone(slot)) changed()
      }
    }
  }, 2000)
}

function onMainMessage(m: ScreenMessage<Session, HandedGrid>): void {
  switch (m.type) {
    case "hello":
      registry.seen(m.slot, m.tiles, m.title, m.since)
      changed()
      checkLoad()
      break
    case "bye":
      handles.delete(m.slot)
      if (registry.gone(m.slot)) changed()
      break
    case "need-session":
      void answerSession(m.request)
      break
    case "back": {
      const ok = takeBack(m.grid)
      post({ type: "back-result", request: m.request, ok })
      break
    }
  }
}

async function answerSession(request: string): Promise<void> {
  let s = getSession()
  if (s && s.expiresAt - Date.now() < 90_000) {
    try {
      s = await refreshSession()
    } catch {
      /* offline: send what there is */
    }
  }
  post({ type: "session", session: getSession() ?? s ?? null, request })
}

/** Only the main Live page takes a grid back (and only into an empty grid); on another page the answer is no. */
const takeBack = (grid: HandedGrid): boolean => (backHandler ? backHandler(grid) : false)

function checkLoad(): void {
  let warned = false
  try {
    warned = sessionStorage.getItem(WARNED_KEY) === "1"
  } catch {
    /* ignore */
  }
  const total = mainTiles + registry.tiles()
  if (!shouldWarn(total, warned)) return
  try {
    sessionStorage.setItem(WARNED_KEY, "1")
  } catch {
    /* ignore */
  }
  toast.warning(`${total} live tiles are playing in all windows`, {
    description: `More than ${TILE_WARNING} tiles at once can make the video stutter or freeze on this PC. Small tiles use the low-resolution stream.`,
    duration: 12_000,
  })
}

/** The main Live page reports how many tiles it plays (for the load warning). */
export function setMainTiles(n: number): void {
  if (n === mainTiles) return
  mainTiles = n
  checkLoad()
}

export interface ScreensView {
  available: boolean
  open: number
  slots: number[]
  tiles: number
}

let cached: { version: number; view: ScreensView } | null = null
function view(): ScreensView {
  if (!cached || cached.version !== version) {
    cached = {
      version,
      view: { available: channel != null, open: registry.count, slots: registry.list().map((s) => s.slot), tiles: registry.tiles() },
    }
  }
  return cached.view
}

function subscribeScreens(fn: () => void): () => void {
  listeners.add(fn)
  return () => listeners.delete(fn)
}

/** The main tab's pop-outs (re-renders when one opens or closes). */
export function useScreens(): ScreensView {
  return useSyncExternalStore(subscribeScreens, view)
}

export const isPopout = () => role.kind === "popout"

/** Can window.open place a window on another monitor? (Window Management API, Chrome / Edge) */
export const canPlaceOnScreens = () => typeof window !== "undefined" && "getScreenDetails" in window

interface ScreenDetailed {
  label: string
  isPrimary: boolean
  availLeft: number
  availTop: number
  availWidth: number
  availHeight: number
}
interface ScreenDetails {
  screens: ScreenDetailed[]
  currentScreen: ScreenDetailed
}

/** The monitors (asks the user once for permission). Null when the browser cannot tell. */
export async function screenDetails(): Promise<ScreenDetails | null> {
  if (!canPlaceOnScreens()) return null
  try {
    return await (window as unknown as { getScreenDetails: () => Promise<ScreenDetails> }).getScreenDetails()
  } catch {
    return null
  }
}

/** Where a new pop-out opens: on another monitor when the user already allowed window placement, else the default. */
async function placement(): Promise<string> {
  const size = "width=1280,height=760"
  if (!canPlaceOnScreens()) return size
  try {
    const perm = await navigator.permissions.query({ name: "window-management" as PermissionName })
    if (perm.state !== "granted") return size
    const details = await screenDetails()
    const other = details?.screens.find((s) => s !== details.currentScreen)
    if (!other) return size
    return `left=${other.availLeft},top=${other.availTop},width=${other.availWidth},height=${other.availHeight}`
  } catch {
    return size
  }
}

export type PopOutResult = { ok: true; slot: number } | { ok: false; reason: "cap" | "blocked" | "unavailable" }

/** Open a pop-out with this grid. The caller empties its own grid when it moves it (D9). */
export async function popOut(grid: HandedGrid, allowed: number): Promise<PopOutResult> {
  if (role.kind !== "main" || !channel) return { ok: false, reason: "unavailable" }
  const slot = registry.nextSlot(allowed)
  if (slot == null) return { ok: false, reason: "cap" }
  const key = `${HANDOVER_PREFIX}${role.main}.${slot}`
  try {
    localStorage.setItem(key, JSON.stringify(grid))
  } catch {
    return { ok: false, reason: "unavailable" }
  }
  const features = `popup,${await placement()}`
  const w = window.open(`/live/screen/${slot}?main=${encodeURIComponent(role.main)}`, `shah-nvr-live-${role.main}-${slot}`, features)
  if (!w) {
    localStorage.removeItem(key)
    return { ok: false, reason: "blocked" }
  }
  handles.set(slot, w)
  registry.seen(slot, 0, "", Date.now())
  changed()
  return { ok: true, slot }
}

export function closeScreen(slot: number): void {
  post({ type: "close", slot })
  handles.get(slot)?.close()
  handles.delete(slot)
  if (registry.gone(slot)) changed()
}

export function closeAllScreens(): void {
  post({ type: "close", slot: null })
  handles.forEach((w) => w.close())
  handles.clear()
  registry.clear()
  changed()
}

/** The pop-outs to close when the setting is lowered (newest first). */
export const screensOverCap = (allowed: number) => registry.overCap(allowed)

/** The main Live page takes grids handed back from pop-outs (returns false when its grid is not empty). */
export function onGridBack(handler: ((grid: HandedGrid) => boolean) | null): void {
  backHandler = handler
}

/** One PTZ panel in the whole app: tell the other windows, or listen for theirs. */
export function announcePtz(): void {
  post({ type: "ptz", from: windowId() })
}

export function onRemotePtz(fn: () => void): () => void {
  ptzListeners.add(fn)
  return () => ptzListeners.delete(fn)
}

// ---------------------------------------------------------------- pop-out window

/** Called on /live/screen/<slot>. Resolves when the window has a session (or the main tab had none). */
export async function initPopout(slot: number, main: string): Promise<void> {
  if (role.kind !== "none" || !validSlot(slot) || !main) return
  role = { kind: "popout", main, slot }
  if (!openChannel(onPopoutMessage)) return
  follower = new SessionFollower<Session>((msg) => post(msg))
  setFollower(() => follower!.request())
  // when this window was opened (kept over F5): lowering the setting closes the newest windows first
  try {
    popoutInfo.since = Number(sessionStorage.getItem(SINCE_KEY)) || Date.now()
    sessionStorage.setItem(SINCE_KEY, String(popoutInfo.since))
  } catch {
    popoutInfo.since = Date.now()
  }
  const hello = () => post({ type: "hello", slot, ...popoutInfo })
  hello()
  window.setInterval(hello, 3000)
  window.addEventListener("pagehide", () => post({ type: "bye", slot }))
  // the main tab closed (or navigated away from the app): this window goes too (D13)
  window.setInterval(() => {
    if (!window.opener || (window.opener as Window).closed) window.close()
  }, 2000)
  // take a current session from the main tab before the app renders (this copy may be old or missing)
  try {
    const first = follower.request()
    first.catch(() => undefined)
    adoptSession(await Promise.race([first, new Promise<never>((_, reject) => window.setTimeout(() => reject(new Error("timeout")), 3000))]))
  } catch {
    /* main tab silent: keep the copy; the opener check closes this window if it is gone */
  }
}

function onPopoutMessage(m: ScreenMessage<Session, HandedGrid>): void {
  if (role.kind !== "popout") return
  switch (m.type) {
    case "session":
      if (m.request) follower?.received(m.session, m.request)
      else adoptSession(m.session)
      break
    case "close":
      if (m.slot == null || m.slot === role.slot) window.close()
      break
    case "main-hello":
      post({ type: "hello", slot: role.slot, ...popoutInfo })
      break
    case "back-result": {
      const wait = backWaits.get(m.request)
      backWaits.delete(m.request)
      wait?.(m.ok)
      break
    }
  }
}

/** This pop-out's slot and the grid the main tab handed to it (read once). */
export function popoutSlot(): number | null {
  return role.kind === "popout" ? role.slot : null
}

export function takeHandover(): HandedGrid | null {
  if (role.kind !== "popout") return null
  if (handover.read) return handover.grid // read once (React may call the page's initializers twice)
  const key = `${HANDOVER_PREFIX}${role.main}.${role.slot}`
  let grid: HandedGrid | null = null
  try {
    const raw = localStorage.getItem(key)
    localStorage.removeItem(key)
    grid = raw ? (JSON.parse(raw) as HandedGrid) : null
  } catch {
    /* unreadable */
  }
  handover = { read: true, grid }
  return grid
}

/** The pop-out's tile count and title, sent with each hello. */
export function setPopoutInfo(tiles: number, title: string): void {
  if (role.kind !== "popout" || (popoutInfo.tiles === tiles && popoutInfo.title === title)) return
  popoutInfo = { ...popoutInfo, tiles, title }
  post({ type: "hello", slot: role.slot, ...popoutInfo })
}

/** Hand the grid back to the main window. Resolves false when its grid is not empty (or it does not answer). */
export function sendBack(grid: HandedGrid): Promise<boolean> {
  if (role.kind !== "popout") return Promise.resolve(false)
  const request = newId()
  return new Promise((resolve) => {
    const timer = window.setTimeout(() => {
      backWaits.delete(request)
      resolve(false)
    }, 5000)
    backWaits.set(request, (ok) => {
      window.clearTimeout(timer)
      resolve(ok)
    })
    post({ type: "back", slot: (role as { slot: number }).slot, grid, request })
  })
}
