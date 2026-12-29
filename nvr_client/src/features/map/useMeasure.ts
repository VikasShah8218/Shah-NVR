// Measure tool on the map (docs/MAP_M2D_PLAN.md §3.1): draws the line and its labels, rings the cameras along it, and
// owns the map's clicks / drags / keys while active. The panel is MeasureTool.tsx.
import type { GeoJSONSource, Map as MlMap, MapLayerMouseEvent, MapMouseEvent } from "maplibre-gl"
import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { useSearchParams } from "react-router"
import type { MapCamera } from "@/api/types"
import {
  alongLine, bearing, compass, DEFAULT_BUFFER, formatDistance, legLengths, type LngLat, readRoute, writeRoute,
} from "./mapRoute"

const FONT = ["Noto Sans Bold"]
const SKY = "#7dd3fc"
type Fc = Parameters<GeoJSONSource["setData"]>[0]
const EMPTY: Fc = { type: "FeatureCollection", features: [] }

export interface Measure {
  active: boolean
  points: LngLat[]
  done: boolean
  buffer: number
  along: ReturnType<typeof alongLine<MapCamera>>
  /** read by the map's own click / cursor / Esc handlers: skip while measuring */
  activeRef: React.RefObject<boolean>
  /** the route from the link at page load (the page flies to it) */
  initial: { points: LngLat[]; buffer: number } | null
  start: () => void
  stop: () => void
  clear: () => void
  setBuffer: (m: number) => void
}

export function useMeasure(mapRef: React.RefObject<MlMap | null>, styleTick: number, cameras: MapCamera[]): Measure {
  const [params, setParams] = useSearchParams()
  const [initial] = useState(() => readRoute(params))
  const [active, setActive] = useState(!!initial)
  const [points, setPoints] = useState<LngLat[]>(initial?.points ?? [])
  const [done, setDone] = useState(!!initial)
  const [buffer, setBuffer] = useState(initial?.buffer ?? DEFAULT_BUFFER)
  const activeRef = useRef(active)
  const cursor = useRef<LngLat | null>(null)
  const drag = useRef<number | null>(null)
  const pts = useRef(points) // the points right now (a drag moves them before React renders)
  useEffect(() => { activeRef.current = active })
  const commit = useCallback((next: LngLat[]) => { pts.current = next; setPoints(next) }, [])

  const along = useMemo(() => (points.length >= 2 ? alongLine(cameras, points, buffer) : []), [cameras, points, buffer])

  // ------------------------------------------------------------ layers (again after every base-style change)
  useEffect(() => {
    const map = mapRef.current
    if (!map || !styleTick) return
    if (!map.getSource("measure")) map.addSource("measure", { type: "geojson", data: EMPTY })
    if (!map.getSource("along")) map.addSource("along", { type: "geojson", data: EMPTY })
    const add = (spec: Parameters<MlMap["addLayer"]>[0]) => { if (!map.getLayer(spec.id)) map.addLayer(spec) }
    add({ id: "along-ring", type: "circle", source: "along",
      paint: { "circle-radius": 19, "circle-color": "rgba(125,211,252,0.12)", "circle-stroke-color": SKY, "circle-stroke-width": 2 } })
    add({ id: "along-num", type: "symbol", source: "along",
      layout: { "text-field": ["get", "n"], "text-font": FONT, "text-size": 10, "text-allow-overlap": true, "text-offset": [-1.55, 1.3] },
      paint: { "text-color": "#0b1220", "text-halo-color": SKY, "text-halo-width": 3 } })
    // a glow under a dark casing under a bright line: readable on snow, forest and the dark map alike
    add({ id: "measure-glow", type: "line", source: "measure", filter: ["==", ["geometry-type"], "LineString"],
      layout: { "line-cap": "round", "line-join": "round" },
      paint: { "line-color": SKY, "line-width": 12, "line-blur": 6, "line-opacity": ["case", ["has", "temp"], 0, 0.45] } })
    add({ id: "measure-casing", type: "line", source: "measure", filter: ["==", ["geometry-type"], "LineString"],
      layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": "#0b1220", "line-width": 6, "line-opacity": 0.75 } })
    add({ id: "measure-line", type: "line", source: "measure",
      filter: ["all", ["==", ["geometry-type"], "LineString"], ["!", ["has", "temp"]]],
      layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": "#ffffff", "line-width": 3 } })
    add({ id: "measure-temp", type: "line", source: "measure", filter: ["has", "temp"], // the leg following the mouse
      layout: { "line-cap": "round" }, paint: { "line-color": "rgba(255,255,255,0.8)", "line-width": 2.5, "line-dasharray": [1.5, 1.5] } })
    add({ id: "measure-pts", type: "circle", source: "measure", filter: ["all", ["==", ["geometry-type"], "Point"], ["has", "i"]],
      paint: { "circle-radius": ["case", ["get", "end"], 6.5, 5], "circle-color": ["case", ["get", "first"], "#4fbf87", "#ffffff"],
        "circle-stroke-color": "#0b1220", "circle-stroke-width": 2 } })
    add({ id: "measure-labels", type: "symbol", source: "measure", filter: ["has", "label"],
      layout: { "text-field": ["get", "label"], "text-font": FONT, "text-size": ["case", ["has", "total"], 12.5, 11],
        "text-allow-overlap": true, "text-offset": ["case", ["has", "total"], ["literal", [0, -1.6]], ["literal", [0, -1]]] },
      paint: { "text-color": "#ffffff", "text-halo-color": "#0b1220", "text-halo-width": 2 } })
  }, [mapRef, styleTick])

  // ------------------------------------------------------------ drawing
  const draw = useCallback(() => {
    const map = mapRef.current
    const src = map?.getSource("measure") as GeoJSONSource | undefined
    if (!src) return
    const p = pts.current
    const feats: object[] = []
    if (p.length >= 2) feats.push({ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: p } })
    if (!done && cursor.current && p.length) {
      feats.push({ type: "Feature", properties: { temp: true }, geometry: { type: "LineString", coordinates: [p[p.length - 1], cursor.current] } })
    }
    const legs = legLengths(p)
    legs.forEach((m, i) => {
      if (legs.length > 1 || !done) {
        const a = p[i], b = p[i + 1]
        feats.push({ type: "Feature", properties: { label: formatDistance(m) },
          geometry: { type: "Point", coordinates: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2] } })
      }
    })
    if (p.length >= 2) {
      const total = legs.reduce((s, m) => s + m, 0)
      const one = p.length === 2 ? ` · ${compass(bearing(p[0], p[1]))}` : ""
      feats.push({ type: "Feature", properties: { label: `${formatDistance(total)}${one}`, total: true },
        geometry: { type: "Point", coordinates: p[p.length - 1] } })
    }
    p.forEach((c, i) => feats.push({ type: "Feature", properties: { i, first: i === 0, end: i === p.length - 1 },
      geometry: { type: "Point", coordinates: c } }))
    src.setData({ type: "FeatureCollection", features: feats } as Fc)
  }, [mapRef, done])

  useEffect(() => {
    if (!styleTick) return
    if (!active) cursor.current = null
    draw()
    const src = mapRef.current?.getSource("along") as GeoJSONSource | undefined
    src?.setData({ type: "FeatureCollection", features: along.map((a, i) => ({ type: "Feature", properties: { n: String(i + 1) },
      geometry: { type: "Point", coordinates: [a.item.lon, a.item.lat] } })) } as Fc)
  }, [points, done, active, along, styleTick, draw, mapRef])

  // the link follows the finished line
  useEffect(() => {
    setParams((p) => writeRoute(p, active && done ? { points, buffer } : null), { replace: true })
  }, [active, done, points, buffer, setParams])

  // ------------------------------------------------------------ map input while active
  useEffect(() => {
    const map = mapRef.current
    if (!map || !active) return
    map.doubleClickZoom.disable()
    map.getCanvas().style.cursor = "crosshair"
    // finish: the double-click's first click already added its point; drop any extra point within 3 px of the one before
    const finish = () => {
      const p = pts.current
      const near = (a: LngLat, b: LngLat) => {
        const pa = map.project(a), pb = map.project(b)
        return Math.hypot(pa.x - pb.x, pa.y - pb.y) < 3
      }
      const q = p.length >= 2 && near(p[p.length - 1], p[p.length - 2]) ? p.slice(0, -1) : p
      commit(q)
      if (q.length >= 2) setDone(true)
    }
    const onClick = (e: MapMouseEvent) => {
      if (done || drag.current != null) return
      if ((e.originalEvent as MouseEvent).detail >= 2) return finish() // second click of a double-click
      commit([...pts.current, [e.lngLat.lng, e.lngLat.lat]])
    }
    const onDbl = (e: MapMouseEvent) => {
      e.preventDefault() // no zoom; the click with detail 2 has finished the line
    }
    const onMove = (e: MapMouseEvent) => {
      const at: LngLat = [e.lngLat.lng, e.lngLat.lat]
      if (drag.current != null) {
        const i = drag.current
        pts.current = pts.current.map((c, k) => (k === i ? at : c))
        draw()
        return
      }
      map.getCanvas().style.cursor = done ? (map.queryRenderedFeatures(e.point, { layers: ["measure-pts"] }).length ? "grab" : "") : "crosshair"
      if (!done) { cursor.current = at; draw() }
    }
    const onDown = (e: MapLayerMouseEvent) => {
      if (!done) return
      const i = Number(e.features?.[0]?.properties?.i)
      if (!Number.isInteger(i)) return
      e.preventDefault()
      drag.current = i
      map.dragPan.disable()
      map.getCanvas().style.cursor = "grabbing"
    }
    const onUp = () => {
      if (drag.current == null) return
      drag.current = null
      map.dragPan.enable()
      commit([...pts.current])
    }
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.closest?.("input, textarea, [role=dialog]")) return
      if (e.key === "Backspace" && !done) { e.preventDefault(); commit(pts.current.slice(0, -1)) }
      if (e.key === "Enter" && pts.current.length >= 2) setDone(true)
      if (e.key === "Escape") {
        if (pts.current.length) { commit([]); setDone(false) } else setActive(false)
      }
    }
    map.on("click", onClick)
    map.on("dblclick", onDbl)
    map.on("mousemove", onMove)
    map.on("mousedown", "measure-pts", onDown)
    map.on("mouseup", onUp)
    window.addEventListener("keydown", onKey)
    return () => {
      map.off("click", onClick)
      map.off("dblclick", onDbl)
      map.off("mousemove", onMove)
      map.off("mousedown", "measure-pts", onDown)
      map.off("mouseup", onUp)
      window.removeEventListener("keydown", onKey)
      map.doubleClickZoom.enable()
      map.dragPan.enable()
      map.getCanvas().style.cursor = ""
    }
  }, [mapRef, active, done, draw, commit])

  return {
    active, points, done, buffer, along, activeRef, initial,
    start: () => { setActive(true); commit([]); setDone(false) },
    stop: () => { setActive(false); commit([]); setDone(false) },
    clear: () => { commit([]); setDone(false) },
    setBuffer,
  }
}

