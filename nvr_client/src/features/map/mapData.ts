// Pure map helpers (docs/MAP_PLAN.md §4.4): no React, no MapLibre, so node --test can run them.

export type CamState = "online" | "offline" | "disabled"
export interface CamLike { id: number; lat: number; lon: number; state: CamState }
export interface NodeLike { id: number; level_id: number; lat: number; lon: number; name: string; cameras: number }

export interface PointProps {
  key: string
  ids: string // camera ids, comma-separated (MapLibre feature properties must be flat)
  count: number
  offline: number
}

export interface PointFeature {
  type: "Feature"
  geometry: { type: "Point"; coordinates: [number, number] }
  properties: PointProps
}

export interface Collection<F> { type: "FeatureCollection"; features: F[] }

/** Same point key: 6 decimals ≈ 11 cm, so every camera of one pole lands on one key. */
export function pointKey(lat: number, lon: number): string {
  return `${lat.toFixed(6)},${lon.toFixed(6)}`
}

/**
 * Step 1 of the grouping: cameras on the exact same point become one feature with a count. Clustering (step 2,
 * MapLibre) cannot split identical points, so this is what makes "one icon with a number" per pole.
 */
export function groupByPoint(cameras: CamLike[]): Collection<PointFeature> {
  const groups = new Map<string, { lat: number; lon: number; ids: number[]; offline: number }>()
  for (const c of cameras) {
    const key = pointKey(c.lat, c.lon)
    let g = groups.get(key)
    if (!g) {
      g = { lat: c.lat, lon: c.lon, ids: [], offline: 0 }
      groups.set(key, g)
    }
    g.ids.push(c.id)
    if (c.state === "offline") g.offline += 1
  }
  const features: PointFeature[] = []
  for (const [key, g] of groups) {
    features.push({
      type: "Feature",
      geometry: { type: "Point", coordinates: [g.lon, g.lat] },
      properties: { key, ids: g.ids.join(","), count: g.ids.length, offline: g.offline },
    })
  }
  return { type: "FeatureCollection", features }
}

export function parseIds(ids: unknown): number[] {
  return String(ids ?? "").split(",").filter(Boolean).map(Number).filter(Number.isFinite)
}

export type Health = "ok" | "some" | "down"

/** Ring colour of a point or a cluster: all online, some offline, all offline. */
export function health(count: number, offline: number): Health {
  if (offline <= 0) return "ok"
  return offline >= count ? "down" : "some"
}

export interface NodeProps { id: number; level_id: number; name: string; cameras: number }
export interface NodeFeature {
  type: "Feature"
  geometry: { type: "Point"; coordinates: [number, number] }
  properties: NodeProps
}

export function nodeCollection(nodes: NodeLike[], levelIds: Set<number>): Collection<NodeFeature> {
  return {
    type: "FeatureCollection",
    features: nodes.filter((n) => levelIds.has(n.level_id)).map((n) => ({
      type: "Feature",
      geometry: { type: "Point", coordinates: [n.lon, n.lat] },
      properties: { id: n.id, level_id: n.level_id, name: n.name, cameras: n.cameras },
    })),
  }
}

/** [west, south, east, north] around every point, or null when there is none. A single point gets a small box. */
export function boundsOf(points: { lat: number; lon: number }[]): [number, number, number, number] | null {
  if (!points.length) return null
  let w = Infinity, s = Infinity, e = -Infinity, n = -Infinity
  for (const p of points) {
    w = Math.min(w, p.lon); e = Math.max(e, p.lon)
    s = Math.min(s, p.lat); n = Math.max(n, p.lat)
  }
  const pad = 0.01
  if (e - w < pad) { w -= pad; e += pad }
  if (n - s < pad) { s -= pad; n += pad }
  return [w, s, e, n]
}

// ---------------------------------------------------------------- remembered layer choices

export interface LayerState {
  style: string
  cameras: boolean
  levels: Record<string, boolean> // level id -> shown (missing = shown)
  view3d: boolean // terrain + tilt (docs/MAP_M2_PLAN.md §2.2)
  borders: boolean // India state outlines, when installed (docs/MAP_M2D_PLAN.md §2.3)
  stateNames: boolean
}

export interface KeyValueStorage { getItem(k: string): string | null; setItem(k: string, v: string): void }

// v2: M2 made satellite + 3D the default; M1 choices (often "dark") do not carry over
export const LAYERS_KEY = "nvr.map.layers.v2"
export const VIEW_KEY = "nvr.map.view"

export function readLayers(store: KeyValueStorage, defaultStyle: string): LayerState {
  try {
    const raw = JSON.parse(store.getItem(LAYERS_KEY) ?? "null")
    if (raw && typeof raw === "object") {
      return {
        style: typeof raw.style === "string" && raw.style ? raw.style : defaultStyle,
        cameras: raw.cameras !== false,
        levels: raw.levels && typeof raw.levels === "object" ? raw.levels : {},
        view3d: raw.view3d !== false,
        borders: raw.borders !== false,
        stateNames: raw.stateNames !== false,
      }
    }
  } catch { /* bad JSON: defaults */ }
  return { style: defaultStyle, cameras: true, levels: {}, view3d: true, borders: true, stateNames: true }
}

export function writeLayers(store: KeyValueStorage, state: LayerState) {
  try { store.setItem(LAYERS_KEY, JSON.stringify(state)) } catch { /* storage full / blocked */ }
}

export function levelShown(state: LayerState, levelId: number): boolean {
  return state.levels[String(levelId)] !== false
}

export interface SavedView { center: [number, number]; zoom: number; bearing: number; pitch: number }

export function readView(store: KeyValueStorage): SavedView | null {
  try {
    const v = JSON.parse(store.getItem(VIEW_KEY) ?? "null")
    if (v && Array.isArray(v.center) && v.center.length === 2 && v.center.every(Number.isFinite) && Number.isFinite(v.zoom)) {
      return { center: [v.center[0], v.center[1]], zoom: v.zoom, bearing: Number(v.bearing) || 0, pitch: Number(v.pitch) || 0 }
    }
  } catch { /* defaults */ }
  return null
}

export function writeView(store: KeyValueStorage, v: SavedView) {
  try { store.setItem(VIEW_KEY, JSON.stringify(v)) } catch { /* ignore */ }
}

// ---------------------------------------------------------------- first view (docs/MAP_M2C_PLAN.md §1)
/** Zoom at which the globe fills ~80 % of the map's height (the globe's diameter is 512·2^z / π px). */
export function globeZoom(heightPx: number): number {
  const h = Math.max(300, heightPx)
  return Math.round(Math.log2((0.8 * h * Math.PI) / 512) * 100) / 100
}

/** Spin speed: one turn a minute, west → east (the surface moves right, so the centre longitude falls). */
export const SPIN_DEG_PER_SEC = 6
