// Measure tool + cameras along a line (docs/MAP_M2D_PLAN.md §3.1). Pure functions: no map, no React.

export type LngLat = [number, number] // [lon, lat]

const R = 6_371_008.8 // mean Earth radius, metres
const rad = (d: number) => (d * Math.PI) / 180

/** Great-circle distance in metres. */
export function metersBetween(a: LngLat, b: LngLat): number {
  const dLat = rad(b[1] - a[1])
  const dLon = rad(b[0] - a[0])
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(rad(a[1])) * Math.cos(rad(b[1])) * Math.sin(dLon / 2) ** 2
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(h)))
}

/** Initial bearing a → b, degrees 0–360 (0 = north). */
export function bearing(a: LngLat, b: LngLat): number {
  const y = Math.sin(rad(b[0] - a[0])) * Math.cos(rad(b[1]))
  const x = Math.cos(rad(a[1])) * Math.sin(rad(b[1])) - Math.sin(rad(a[1])) * Math.cos(rad(b[1])) * Math.cos(rad(b[0] - a[0]))
  return ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360
}

export const compass = (deg: number) => ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][Math.round(deg / 45) % 8]

/** Distance from p to the segment a–b, and how far along a–b the closest point is (metres). Equirectangular around
 *  the segment: < 0.5 % off for the few-km legs drawn on this map. */
export function toSegment(p: LngLat, a: LngLat, b: LngLat): { off: number; along: number } {
  const k = Math.cos(rad((a[1] + b[1] + p[1]) / 3))
  const ax = 0, ay = 0
  const bx = rad(b[0] - a[0]) * k * R, by = rad(b[1] - a[1]) * R
  const px = rad(p[0] - a[0]) * k * R, py = rad(p[1] - a[1]) * R
  const len2 = bx * bx + by * by
  const t = len2 ? Math.max(0, Math.min(1, ((px - ax) * bx + (py - ay) * by) / len2)) : 0
  const cx = t * bx, cy = t * by
  return { off: Math.hypot(px - cx, py - cy), along: t * Math.sqrt(len2) }
}

export function legLengths(points: LngLat[]): number[] {
  return points.slice(1).map((p, i) => metersBetween(points[i], p))
}

export interface Along<T> { item: T; off: number; at: number }

/** Items within `buffer` metres of the line, ordered along it (first leg first). Capped at `max`. */
export function alongLine<T extends { lat: number; lon: number }>(items: T[], line: LngLat[], buffer: number, max = 200): Along<T>[] {
  if (line.length < 2) return []
  const legs = legLengths(line)
  const starts = legs.reduce<number[]>((acc, l, i) => [...acc, acc[i] + l], [0])
  // quick reject: a box around the line, padded by the buffer
  const pad = buffer / 111_000
  const lons = line.map((p) => p[0]), lats = line.map((p) => p[1])
  const kLon = pad / Math.max(0.2, Math.cos(rad(lats.reduce((s, v) => s + v, 0) / lats.length)))
  const box = [Math.min(...lons) - kLon, Math.min(...lats) - pad, Math.max(...lons) + kLon, Math.max(...lats) + pad]
  const out: Along<T>[] = []
  for (const item of items) {
    if (item.lon < box[0] || item.lon > box[2] || item.lat < box[1] || item.lat > box[3]) continue
    let best: Along<T> | null = null
    for (let i = 0; i < legs.length; i++) {
      const s = toSegment([item.lon, item.lat], line[i], line[i + 1])
      if (s.off <= buffer && (!best || s.off < best.off)) best = { item, off: s.off, at: starts[i] + s.along }
    }
    if (best) out.push(best)
  }
  return out.sort((a, b) => a.at - b.at || a.off - b.off).slice(0, max)
}

export function formatDistance(m: number): string {
  if (m < 1000) return `${Math.round(m)} m`
  return `${(m / 1000).toFixed(m < 10_000 ? 2 : 1)} km`
}

// ---------------------------------------------------------------- shareable link: ?route=lon,lat;lon,lat&buffer=100
export const BUFFERS = [50, 100, 200, 500] as const
export const DEFAULT_BUFFER = 100

export function readRoute(p: URLSearchParams): { points: LngLat[]; buffer: number } | null {
  const raw = p.get("route")
  if (!raw) return null
  const points = raw.split(";").map((s) => s.split(",").map(Number)).filter(
    (v): v is LngLat => v.length === 2 && v.every(Number.isFinite) && Math.abs(v[0]) <= 180 && Math.abs(v[1]) <= 90)
  if (points.length < 2) return null
  const b = Number(p.get("buffer"))
  return { points: points.slice(0, 50), buffer: (BUFFERS as readonly number[]).includes(b) ? b : DEFAULT_BUFFER }
}

export function writeRoute(p: URLSearchParams, route: { points: LngLat[]; buffer: number } | null): URLSearchParams {
  const next = new URLSearchParams(p)
  if (!route || route.points.length < 2) {
    next.delete("route")
    next.delete("buffer")
    return next
  }
  next.set("route", route.points.map(([x, y]) => `${x.toFixed(6)},${y.toFixed(6)}`).join(";"))
  if (route.buffer === DEFAULT_BUFFER) next.delete("buffer")
  else next.set("buffer", String(route.buffer))
  return next
}
