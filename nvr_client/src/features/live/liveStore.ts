/**
 * Saved Live grids, custom layouts and views (docs/CUSTOM_GRID_PLAN.md §3). Pure module: storage is passed in, so the
 * rules are unit-tested with node. Everything is kept per browser and per signed-in user (`userKey`).
 */

import {
  type GridLayout, MAX_CUSTOM_LAYOUTS, MAX_NAME, MAX_TILES, migrateLayoutId, newId, sortTiles, validateLayout,
} from "./layouts.ts"
import { cleanTour, DEFAULT_TOUR, type TourSettings } from "./tour.ts"

export interface GridScope {
  /** a camera group (and its sub-groups), or a location (and everything below it) */
  groupId?: number
  locationId?: number
  name: string
}

export interface LiveState {
  layoutId: string
  /** always 16 entries; tiles past the layout's tile count are kept but not shown */
  tiles: (number | null)[]
  /** grid page last filled with ‹ › */
  page?: number
  /** ‹ › page through this group / location instead of all cameras */
  scope?: GridScope
  /** the saved view last opened (for "Update view"); cleared when the user picks a layout */
  viewId?: string
}

export interface SavedView {
  id: string
  name: string
  layoutId: string
  tiles: (number | null)[]
  scope: GridScope | null
  /** opening the view starts this camera tour (Phase 2) */
  tour: TourSettings | null
}

export const MAX_VIEWS = 100

export interface KeyValueStorage {
  getItem(key: string): string | null
  setItem(key: string, value: string): void
}

const LAYOUTS_KEY = "shah-nvr.live.layouts"
const TOUR_KEY = "shah-nvr.live.tour"
const VIEWS_KEY = "shah-nvr.live.views"
const keyFor = (base: string, userKey?: string | null) => (userKey ? `${base}.${userKey}` : base)

function readJson(storage: KeyValueStorage, key: string): unknown {
  try {
    const raw = storage.getItem(key)
    return raw ? JSON.parse(raw) : null
  } catch {
    return null
  }
}

function writeJson(storage: KeyValueStorage, key: string, value: unknown): void {
  try {
    storage.setItem(key, JSON.stringify(value))
  } catch {
    /* storage full or blocked: keep working in memory */
  }
}

const sixteen = (tiles: unknown): (number | null)[] => {
  const src = Array.isArray(tiles) ? tiles : []
  return Array.from({ length: MAX_TILES }, (_, i) => (typeof src[i] === "number" ? src[i] : null))
}

const validScope = (s: unknown): GridScope | undefined => {
  if (!s || typeof s !== "object") return undefined
  const v = s as GridScope
  if (typeof v.name !== "string") return undefined
  if (typeof v.groupId === "number") return { groupId: v.groupId, name: v.name }
  if (typeof v.locationId === "number") return { locationId: v.locationId, name: v.name }
  return undefined
}

/** A stored grid, also the old shape `{layout: 4, tiles}` (the layout was the tile count). */
export function migrateState(raw: unknown, fallbackLayoutId: string): LiveState {
  const o = raw && typeof raw === "object" ? (raw as Record<string, unknown>) : {}
  const layoutId = o.layoutId != null ? migrateLayoutId(o.layoutId) : o.layout != null ? migrateLayoutId(o.layout) : fallbackLayoutId
  const state: LiveState = { layoutId, tiles: sixteen(o.tiles) }
  if (typeof o.page === "number" && o.page > 0) state.page = o.page
  const scope = validScope(o.scope)
  if (scope) state.scope = scope
  if (typeof o.viewId === "string") state.viewId = o.viewId
  return state
}

export const readState = (storage: KeyValueStorage, key: string, fallbackLayoutId: string) =>
  migrateState(readJson(storage, key), fallbackLayoutId)
export const writeState = (storage: KeyValueStorage, key: string, state: LiveState) => writeJson(storage, key, state)

// ---------------------------------------------------------------- custom layouts

export function readLayouts(storage: KeyValueStorage, userKey?: string | null): GridLayout[] {
  const raw = readJson(storage, keyFor(LAYOUTS_KEY, userKey))
  if (!Array.isArray(raw)) return []
  return raw
    .filter((l): l is GridLayout => !!l && typeof l === "object" && typeof l.id === "string" && l.id.startsWith("c-")
      && validateLayout(l) === null)
    .map((l) => ({ id: l.id, name: l.name.trim(), cols: l.cols, rows: l.rows, tiles: sortTiles(l.tiles) }))
    .slice(0, MAX_CUSTOM_LAYOUTS)
}

export const writeLayouts = (storage: KeyValueStorage, userKey: string | null | undefined, list: GridLayout[]) =>
  writeJson(storage, keyFor(LAYOUTS_KEY, userKey), list.map(({ id, name, cols, rows, tiles }) => ({ id, name, cols, rows, tiles })))

/** Add (no id, or an unknown id) or replace a custom layout. Returns the new list and the saved id, or an error. */
export function upsertLayout(list: GridLayout[], layout: Omit<GridLayout, "id"> & { id?: string }):
  { list: GridLayout[]; id: string } | { error: string } {
  const clean = { name: layout.name.trim(), cols: layout.cols, rows: layout.rows, tiles: sortTiles(layout.tiles) }
  const error = validateLayout(clean)
  if (error) return { error }
  const clash = list.find((l) => l.name.toLowerCase() === clean.name.toLowerCase() && l.id !== layout.id)
  if (clash) return { error: `A layout named "${clash.name}" already exists.` }
  const at = layout.id ? list.findIndex((l) => l.id === layout.id) : -1
  if (at >= 0) {
    const next = [...list]
    next[at] = { id: layout.id!, ...clean }
    return { list: next, id: layout.id! }
  }
  if (list.length >= MAX_CUSTOM_LAYOUTS) return { error: `You can keep at most ${MAX_CUSTOM_LAYOUTS} custom layouts.` }
  const id = newId("c")
  return { list: [...list, { id, ...clean }], id }
}

export const removeLayout = (list: GridLayout[], id: string) => list.filter((l) => l.id !== id)

// ---------------------------------------------------------------- views

export function readViews(storage: KeyValueStorage, userKey?: string | null): SavedView[] {
  const raw = readJson(storage, keyFor(VIEWS_KEY, userKey))
  if (!Array.isArray(raw)) return []
  return raw
    .filter((v): v is SavedView => !!v && typeof v === "object" && typeof v.id === "string" && typeof v.name === "string"
      && typeof v.layoutId === "string")
    .map((v) => ({ id: v.id, name: v.name.trim().slice(0, MAX_NAME), layoutId: v.layoutId, tiles: sixteen(v.tiles),
      scope: validScope(v.scope) ?? null, tour: cleanTour(v.tour) }))
    .slice(0, MAX_VIEWS)
}

export const writeViews = (storage: KeyValueStorage, userKey: string | null | undefined, list: SavedView[]) =>
  writeJson(storage, keyFor(VIEWS_KEY, userKey), list)

function checkName(list: SavedView[], name: string, selfId?: string): string | null {
  const n = name.trim()
  if (!n) return "Give the view a name."
  if (n.length > MAX_NAME) return `The name can be at most ${MAX_NAME} characters.`
  const clash = list.find((v) => v.name.toLowerCase() === n.toLowerCase() && v.id !== selfId)
  return clash ? `A view named "${clash.name}" already exists.` : null
}

const snapshot = (state: LiveState) => ({ layoutId: state.layoutId, tiles: sixteen(state.tiles), scope: state.scope ?? null })

/** Save the current grid (and the running tour, if asked) as a new view. */
export function addView(list: SavedView[], name: string, state: LiveState, tour: TourSettings | null = null):
  { list: SavedView[]; id: string } | { error: string } {
  const error = checkName(list, name)
  if (error) return { error }
  if (list.length >= MAX_VIEWS) return { error: `You can keep at most ${MAX_VIEWS} views.` }
  const id = newId("v")
  return { list: [...list, { id, name: name.trim(), ...snapshot(state), tour: cleanTour(tour) }], id }
}

/** Write the current grid into an existing view; `tour` undefined keeps the view's tour, null removes it. */
export const updateView = (list: SavedView[], id: string, state: LiveState, tour?: TourSettings | null): SavedView[] =>
  list.map((v) => (v.id === id ? { ...v, ...snapshot(state), ...(tour !== undefined ? { tour: cleanTour(tour) } : {}) } : v))

export function renameView(list: SavedView[], id: string, name: string): { list: SavedView[] } | { error: string } {
  const error = checkName(list, name, id)
  if (error) return { error }
  return { list: list.map((v) => (v.id === id ? { ...v, name: name.trim() } : v)) }
}

export const removeView = (list: SavedView[], id: string) => list.filter((v) => v.id !== id)

export const viewsUsingLayout = (list: SavedView[], layoutId: string) => list.filter((v) => v.layoutId === layoutId).length

/** The grid state a view opens with (its layout id is checked by the caller with `findLayout`). */
export const stateFromView = (view: SavedView): LiveState => ({
  layoutId: view.layoutId, tiles: sixteen(view.tiles), ...(view.scope ? { scope: view.scope } : {}), viewId: view.id,
})

// ---------------------------------------------------------------- last tour settings

export function readTour(storage: KeyValueStorage, userKey?: string | null): TourSettings {
  return cleanTour(readJson(storage, keyFor(TOUR_KEY, userKey))) ?? DEFAULT_TOUR
}

export const writeTour = (storage: KeyValueStorage, userKey: string | null | undefined, tour: TourSettings) =>
  writeJson(storage, keyFor(TOUR_KEY, userKey), cleanTour(tour))
