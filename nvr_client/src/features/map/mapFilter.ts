// Map filter + search (docs/MAP_M2_PLAN.md §2.1). Pure: no React, no MapLibre (node --test).

export interface LevelLike { id: number; name: string; depth: number; has_geo: boolean }
export interface PlaceLike { id: number; level_id: number; name: string; code: string | null; parent_id: number | null }
export interface FilterCam { id: number; name: string; node_id: number | null; ancestors: number[] }
export interface FilterNode { id: number; name: string; code: string | null; ancestors: number[] }

/** The filter levels (non-geo), top first. */
export function filterLevels<L extends LevelLike>(levels: L[]): L[] {
  return levels.filter((l) => !l.has_geo).sort((a, b) => a.depth - b.depth)
}

/**
 * The chosen place for each filter level, from the deepest choice (one id: the rest follows from the parents).
 * Returns ids top-down; levels below the choice are null.
 */
export function chainOf(placeId: number | null, places: PlaceLike[], levels: LevelLike[]): (number | null)[] {
  const byId = new Map(places.map((p) => [p.id, p]))
  const order = filterLevels(levels)
  const out: (number | null)[] = order.map(() => null)
  let p = placeId != null ? byId.get(placeId) : undefined
  while (p) {
    const i = order.findIndex((l) => l.id === p!.level_id)
    if (i >= 0) out[i] = p.id
    p = p.parent_id != null ? byId.get(p.parent_id) : undefined
  }
  return out
}

/** Options of filter level `index`: children of the choice one level up (all of the level when nothing above). */
export function optionsFor(index: number, chain: (number | null)[], places: PlaceLike[], levels: LevelLike[]): PlaceLike[] {
  const order = filterLevels(levels)
  const level = order[index]
  if (!level) return []
  const above = chain.slice(0, index).filter((x): x is number => x != null)
  const parent = above.length ? above[above.length - 1] : null
  const byId = new Map(places.map((p) => [p.id, p]))
  const under = (p: PlaceLike) => {
    if (parent == null) return true
    let q: PlaceLike | undefined = p
    while (q && q.parent_id != null) {
      if (q.parent_id === parent) return true
      q = byId.get(q.parent_id)
    }
    return false
  }
  return places.filter((p) => p.level_id === level.id && under(p)).sort((a, b) => a.name.localeCompare(b.name))
}

/** Deepest chosen place of a chain, or null for "everything". */
export function deepest(chain: (number | null)[]): number | null {
  for (let i = chain.length - 1; i >= 0; i--) if (chain[i] != null) return chain[i]
  return null
}

/** Picking `id` at level `index` keeps the choices above and clears the ones below. */
export function choose(chain: (number | null)[], index: number, id: number | null): (number | null)[] {
  return chain.map((x, i) => (i < index ? x : i === index ? id : null))
}

export function within<T extends { ancestors: number[] }>(items: T[], placeId: number | null): T[] {
  return placeId == null ? items : items.filter((x) => x.ancestors.includes(placeId))
}

/** Poles and cameras under each place, for "Anantnag · 34 poles · 81 cams". */
export function countsByPlace(nodes: { ancestors: number[] }[], cameras: { ancestors: number[] }[]) {
  const out = new Map<number, { poles: number; cameras: number }>()
  const bump = (ids: number[], key: "poles" | "cameras") => {
    for (const id of ids) {
      const c = out.get(id) ?? { poles: 0, cameras: 0 }
      c[key] += 1
      out.set(id, c)
    }
  }
  for (const n of nodes) bump(n.ancestors, "poles")
  for (const c of cameras) bump(c.ancestors, "cameras")
  return out
}

// ---------------------------------------------------------------- search

export type Hit =
  | { kind: "camera"; id: number; label: string; sub: string }
  | { kind: "node"; id: number; label: string; sub: string }
  | { kind: "place"; id: number; label: string; sub: string }
  // a town / village / landmark from the place list (docs/MAP_M2D_PLAN.md §1)
  | { kind: "geo"; id: string; label: string; sub: string; lat: number; lon: number; code: string; online: boolean }

function score(text: string, q: string): number {
  const t = text.toLowerCase()
  if (t === q) return 0
  if (t.startsWith(q)) return 1
  const i = t.indexOf(q)
  return i < 0 ? -1 : 2 + i / 100
}

/** Cameras, poles and places whose name (or code) matches, best first, `per` of each kind. */
export function search(
  q: string,
  cameras: { id: number; name: string }[],
  nodes: { id: number; name: string; code: string | null; path: string }[],
  places: PlaceLike[],
  levelName: (levelId: number) => string,
  per = 6,
): Hit[] {
  const s = q.trim().toLowerCase()
  if (s.length < 2) return []
  const best = <T,>(items: T[], texts: (x: T) => string[]) =>
    items
      .map((x) => ({ x, sc: Math.min(...texts(x).map((t) => { const v = score(t, s); return v < 0 ? Infinity : v })) }))
      .filter((r) => r.sc !== Infinity)
      .sort((a, b) => a.sc - b.sc)
      .slice(0, per)
      .map((r) => r.x)
  return [
    ...best(cameras, (c) => [c.name]).map((c): Hit => ({ kind: "camera", id: c.id, label: c.name, sub: "Camera" })),
    ...best(nodes, (n) => [n.name, n.code ?? ""]).map((n): Hit => ({ kind: "node", id: n.id, label: n.name, sub: n.path })),
    ...best(places, (p) => [p.name, p.code ?? ""]).map((p): Hit => ({ kind: "place", id: p.id, label: p.name, sub: levelName(p.level_id) })),
  ]
}

// ---------------------------------------------------------------- URL state (/map?place=…&camera=…&view=…)

export interface MapUrlState { place: number | null; camera: number | null; pole: number | null }

export function readUrl(params: URLSearchParams): MapUrlState {
  const num = (k: string) => {
    const v = Number(params.get(k))
    return Number.isInteger(v) && v > 0 ? v : null
  }
  return { place: num("place"), camera: num("camera"), pole: num("pole") }
}

export function writeUrl(params: URLSearchParams, state: Partial<MapUrlState>): URLSearchParams {
  const next = new URLSearchParams(params)
  for (const [k, v] of Object.entries(state)) {
    if (v == null) next.delete(k)
    else next.set(k, String(v))
  }
  return next
}

/** "Fixed", "ANPR", "PTZ" from an ESSI name (`ka_an_j1_p0130_f_1`: 5th part), else from the PTZ flag. */
export function cameraType(name: string, hasPtz = false): string | null {
  const parts = name.toLowerCase().split("_")
  const code = parts.length === 6 ? parts[4] : ""
  const t = ({ f: "Fixed", a: "ANPR", p: "PTZ" } as Record<string, string>)[code]
  return t ?? (hasPtz ? "PTZ" : null)
}

// ---------------------------------------------------------------- live stream choice (docs/MAP_M2C_PLAN.md §2)
const WORKING = new Set(["STREAMING", "RECORDING", "NOT_RECORDING", "SCHEDULED_OFF", "EVENT_STANDBY", "IDLE"])

/** The stream ▶ Live plays: the first working one in the camera's own order (usually main, 1080p / 2K), else the first. */
export function liveStream(streams: { profile: string; status: string }[]): string | null {
  return (streams.find((s) => WORKING.has(s.status)) ?? streams[0])?.profile ?? null
}

/** The stream the SD/HD button switches to (null when the camera has one stream). */
export function otherStream(streams: { profile: string }[], current: string): string | null {
  if (streams.length < 2) return null
  const i = streams.findIndex((s) => s.profile === current)
  return streams[(i + 1) % streams.length].profile
}

// ---------------------------------------------------------------- place search (docs/MAP_M2D_PLAN.md §1.3)
/** How close to fly for a place of this kind (GeoNames feature code). */
export function zoomForKind(code: string): number {
  if (code === "ADM1") return 7
  if (code === "ADM2") return 9
  if (code === "ADM3" || code === "ADM4" || code === "ADMD") return 11
  if (code === "PPLC" || code === "PPLA" || code === "PPLA2") return 12.5
  if (code.startsWith("PPL")) return code === "PPLX" ? 15.5 : 14.5
  if (["MT", "PK", "PASS", "VAL", "HLL", "GLCR", "LK", "RSV", "FRST", "AREA"].includes(code)) return 13
  return 16.5 // a spot: building, police post, bridge ...
}

/** Cameras near a point, nearest first: within `radius` m, at most `max`; else the single nearest one. */
export function nearestCameras<T extends { lat: number; lon: number }>(items: T[], lat: number, lon: number, radius = 2000, max = 10) {
  const k = Math.cos((lat * Math.PI) / 180)
  const all = items.map((item) => ({ item, m: Math.hypot((item.lat - lat) * 111_195, (item.lon - lon) * 111_195 * k) }))
    .sort((a, b) => a.m - b.m)
  const near = all.filter((a) => a.m <= radius).slice(0, max)
  return { near, nearest: near.length ? null : all[0] ?? null }
}

// ---------------------------------------------------------------- deep links (docs/MAP_M2B_PLAN.md §3.5)
/** `&view=2d|3d` and `&style=<key>` of a shared link over the stored layer choice (unknown style keys ignored). */
export function linkView<T extends { view3d: boolean; style: string }>(layers: T, params: URLSearchParams, styles: string[]): T {
  const view = params.get("view")
  const style = params.get("style")
  return {
    ...layers,
    ...(view === "2d" || view === "3d" ? { view3d: view === "3d" } : {}),
    ...(style && styles.includes(style) ? { style } : {}),
  }
}

/** A link to this map: the current filter / camera / route plus the view and base style. */
export function shareLink(origin: string, params: URLSearchParams, view3d: boolean, style: string): string {
  const p = new URLSearchParams(params)
  p.set("view", view3d ? "3d" : "2d")
  p.set("style", style)
  return `${origin}/map?${p.toString()}`
}
