import "maplibre-gl/dist/maplibre-gl.css"
import "./map.css"
import * as maplibregl from "maplibre-gl"
// v6 finds its worker with a runtime URL that bundlers cannot see: hand it the (self-contained) worker file
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url"
import type { GeoJSONSource, Map as MlMap, MapGeoJSONFeature, MapMouseEvent, StyleSpecification } from "maplibre-gl"
import { Box, Layers, Loader2, MapPinOff, Navigation, Ruler } from "lucide-react"
import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { createPortal } from "react-dom"
import { toast } from "sonner"
import { Link, useNavigate, useSearchParams } from "react-router"
import { type MapLive, useMapActivity, useMapBoundaries, useMapConfig, useMapFeatures } from "@/api/queries"
import type { MapCamera, MapConfig, MapFeatures } from "@/api/types"
import { ErrorState, Loading } from "@/components/common"
import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { Switch } from "@/components/ui/switch"
import { Perm } from "@/lib/auth/permissions"
import { useAuth } from "@/lib/auth/useAuth"
import { host } from "@/lib/host"
import { cn } from "@/lib/utils"
import { CameraCard } from "./CameraCard"
import { addIcons } from "./icons"
import {
  boundsOf, globeZoom, groupByPoint, type LayerState, levelShown, nodeCollection, parseIds, pointKey, readLayers, readView,
  SPIN_DEG_PER_SEC, writeLayers, writeView,
} from "./mapData"
import { type Hit, linkView, readUrl, shareLink, within, writeUrl, zoomForKind } from "./mapFilter"
import { MapFilterBar } from "./MapFilterBar"
import { MeasurePanel } from "./MeasureTool"
import { useMeasure } from "./useMeasure"
import { mergeStates, PULSE, wentOffline } from "./mapActivity"
import { OfflineChip } from "./OfflinePanel"
import { usePulses } from "./usePulses"
import { useBoundaries } from "./useBoundaries"
import { buildStyle } from "./mapStyle"
import { CameraListPopup, NearestPopup, NodePopup, PlacePopup } from "./MapPopups"

maplibregl.setWorkerUrl(workerUrl)

/** Map view (docs/MAP_PLAN.md, docs/MAP_M2_PLAN.md): globe → J&K, geo locations (poles) and placed cameras,
 *  grouped per point and clustered when zoomed out; filter + search, satellite 3D, camera card with photo and live. */
export function MapPage() {
  const cfg = useMapConfig()
  const feats = useMapFeatures()
  // live status every 5 s over the slower features poll (MAP_M2B_PLAN §3.1)
  const act = useMapActivity(!!feats.data)
  const data = useMemo(() => mergeStates(feats.data, act.data), [feats.data, act.data])
  if (cfg.isPending) return <Loading />
  if (cfg.isError) return <ErrorState error={cfg.error} />
  return <MapView config={cfg.data} data={data} error={feats.error} activity={act.data} />
}

const COLORS = { ok: "#4fbf87", some: "#e8a838", down: "#e5534b", halo: "#232a37", badge: "#88c0d0", pole: "#c7a35a", pick: "#88c0d0" }
const FONT = ["Noto Sans Bold"]
const FALLBACK_GLYPHS = "https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf"
const CAM_CLUSTER_MAX = 18 // above this, points that still overlap (poles 0.5 m apart) open one list
const CAM_LAYERS = ["cam-halo", "cam-icon", "cam-badge", "cam-badge-text", "cam-selected"]
const START: [number, number] = [78, 20] // globe over India; the zoom fits the window (globeZoom)
const reduceMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches
const TILT = { pitch: 55, bearing: -15 } // 3D view (MAP_M2_PLAN.md §2.2)

/** With cameras shown, a pole's cameras sit on its point: the pin stands on top of their circle instead of under it. */
const pinLift = (camerasOn: boolean): [number, number] => (camerasOn ? [0, -14] : [0, 0])

type GeoData = Parameters<GeoJSONSource["setData"]>[0]
type PopupReq = { lngLat: [number, number] } & (
  | { kind: "cams"; ids: number[]; title?: string }
  | { kind: "node"; nodeId: number }
  | { kind: "geo"; name: string; sub: string } // a place from the place search
  | { kind: "near" } // right-click anywhere: the nearest cameras (MAP_M2B_PLAN §3.2)
)
type PopupState = PopupReq & { el: HTMLDivElement }

const healthColor: maplibregl.ExpressionSpecification = [
  "case",
  ["<=", ["get", "offline"], 0], COLORS.ok,
  [">=", ["get", "offline"], ["get", "count"]], COLORS.down,
  COLORS.some,
]

function MapView({ config, data, error, activity }: { config: MapConfig; data?: MapFeatures; error: Error | null; activity?: MapLive }) {
  const navigate = useNavigate()
  const { can } = useAuth()
  const [params, setParams] = useSearchParams()
  const url = readUrl(params)
  const box = useRef<HTMLDivElement>(null)
  const mapRef = useRef<MlMap | null>(null)
  const popupRef = useRef<maplibregl.Popup | null>(null)
  const flown = useRef(false)
  // choices last for the visit only (sessionStorage): every new visit opens on the satellite 3D globe (MAP_M2C_PLAN §1)
  // a shared link's &view= / &style= win over the stored choice (MAP_M2B_PLAN §3.5)
  const [layers, setLayers] = useState<LayerState>(() =>
    linkView(readLayers(sessionStorage, config.default_style), params, config.styles.map((s) => s.key)))
  // on the globe, waiting for "Go to cameras" (no deep link and no view from earlier in this visit)
  const [atGlobe, setAtGlobe] = useState(() => !readView(sessionStorage) && url.camera == null && url.pole == null && url.place == null && !params.get("route"))
  const spin = useRef<{ raf: number; last: number } | null>(null)
  const [attribution] = useState(() => (config.places ? "Places © GeoNames" : undefined)) // fixed when the map is made
  const [styleState, setStyleState] = useState<"loading" | "ready" | "failed">("loading")
  const [styleTick, setStyleTick] = useState(0) // bumps after each style load: sources exist again
  const [popup, setPopup] = useState<PopupState | null>(null)

  const styleDef = config.styles.find((s) => s.key === layers.style) ?? config.styles[0]
  const has3d = !!config.terrain_url
  const view3d = has3d && layers.view3d
  const camById = useMemo(() => new Map((data?.cameras ?? []).map((c) => [c.id, c])), [data])
  const nodeById = useMemo(() => new Map((data?.nodes ?? []).map((n) => [n.id, n])), [data])
  // the filter (§2.1): what is under the chosen place
  const shownCams = useMemo(() => within(data?.cameras ?? [], url.place), [data, url.place])
  const shownNodes = useMemo(() => within(data?.nodes ?? [], url.place), [data, url.place])
  const camGeo = useMemo(() => groupByPoint(shownCams), [shownCams])
  const nodeGeo = useMemo(() => {
    const shown = new Set((data?.levels ?? []).filter((lv) => lv.has_geo && levelShown(layers, lv.id)).map((lv) => lv.id))
    return nodeCollection(shownNodes, shown)
  }, [data, shownNodes, layers])
  const selected = url.camera != null ? camById.get(url.camera) : undefined
  // measure tool + cameras along the line (MAP_M2D_PLAN §3.1); while active it owns map clicks
  const measure = useMeasure(mapRef, styleTick, shownCams)
  const measuring = measure.activeRef
  const pulse = usePulses(mapRef)
  // India state outlines from the official file, when installed (MAP_M2D_PLAN §2.3)
  const boundaries = useMapBoundaries(config.boundaries?.version, layers.borders)
  useBoundaries(mapRef, styleTick, boundaries.data, { borders: layers.borders, names: layers.stateNames }, FONT)
  const offlineCams = useMemo(() => shownCams.filter((c) => c.state === "offline"), [shownCams])
  // a shown camera that goes offline gets a short red pulse (MAP_M2B_PLAN §3.1)
  const lastStates = useRef<Map<number, MapCamera["state"]> | null>(null)
  useEffect(() => {
    if (lastStates.current) {
      const ids = new Set(wentOffline(lastStates.current, shownCams))
      pulse(shownCams.filter((c) => ids.has(c.id)).map((c) => ({ lon: c.lon, lat: c.lat, color: PULSE.offline })))
    }
    lastStates.current = new Map((data?.cameras ?? []).map((c) => [c.id, c.state]))
  }, [data, shownCams, pulse])

  // &view= / &style= are read once (above); keep them out of the address after that
  useEffect(() => {
    if (params.has("view") || params.has("style")) setParams((p) => { const n = new URLSearchParams(p); n.delete("view"); n.delete("style"); return n }, { replace: true })
  }, []) // eslint-disable-line react-hooks/exhaustive-deps -- once, on open

  const setUrl = useCallback((state: Parameters<typeof writeUrl>[1]) => {
    setParams((p) => writeUrl(p, state), { replace: true })
  }, [setParams])

  // latest values for map callbacks (registered once)
  const live = useRef({ camGeo, nodeGeo, camById, nodeById, layers, setUrl })
  useEffect(() => { live.current = { camGeo, nodeGeo, camById, nodeById, layers, setUrl } })

  useEffect(() => writeLayers(sessionStorage, layers), [layers])

  // ------------------------------------------------------------ the globe turns by itself until the user moves on
  const stopSpin = useCallback(() => {
    if (spin.current) cancelAnimationFrame(spin.current.raf)
    spin.current = null
  }, [])
  const startSpin = useCallback(() => {
    const map = mapRef.current
    if (!map || spin.current || reduceMotion()) return
    const step = (t: number) => {
      const s = spin.current
      if (!s) return
      const dt = s.last ? Math.min(t - s.last, 100) / 1000 : 0 // a hidden tab pauses rAF: no jump when it returns
      s.last = t
      const c = map.getCenter()
      map.setCenter([c.lng - SPIN_DEG_PER_SEC * dt, c.lat])
      s.raf = requestAnimationFrame(step)
    }
    spin.current = { raf: requestAnimationFrame(step), last: 0 }
  }, [])

  // popups: MapLibre places an empty element; React renders into it (portal), so hooks and providers work
  const openPopup = useCallback((p: PopupReq) => {
    const map = mapRef.current
    if (!map) return
    popupRef.current?.remove()
    const el = document.createElement("div")
    const mp = new maplibregl.Popup({ maxWidth: "360px", offset: 18, className: "nvr-map-popup" })
      .setLngLat(p.lngLat).setDOMContent(el).addTo(map)
    mp.on("close", () => {
      if (popupRef.current === mp) popupRef.current = null
      setPopup((cur) => (cur?.el === el ? null : cur))
    })
    popupRef.current = mp
    setPopup({ ...p, el } as PopupState)
  }, [])
  const closePopup = useCallback(() => {
    popupRef.current?.remove()
    popupRef.current = null
    setPopup(null)
  }, [])

  // ------------------------------------------------------------ create the map once
  useEffect(() => {
    if (!box.current) return
    const saved = readView(sessionStorage)
    const map = new maplibregl.Map({
      container: box.current,
      style: { version: 8, sources: {}, layers: [], projection: { type: "globe" } } as StyleSpecification,
      center: saved?.center ?? START,
      zoom: saved?.zoom ?? globeZoom(box.current.clientHeight),
      bearing: saved?.bearing ?? 0,
      pitch: saved?.pitch ?? 0,
      maxZoom: 20,
      maxPitch: 75,
      attributionControl: { compact: true, customAttribution: attribution },
    })
    if (saved) flown.current = true
    mapRef.current = map
    map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "bottom-right")
    map.addControl(new maplibregl.GlobeControl(), "bottom-right")
    map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-left")

    map.on("style.load", () => {
      if (!map.getStyle()?.glyphs) return // the empty starting style: wait for the real one
      install(map, live.current.camGeo, live.current.nodeGeo, live.current.layers.cameras)
      setStyleTick((t) => t + 1)
    })
    // icons a base style names but its sprite lacks: an empty image instead of a console warning per icon
    map.on("styleimagemissing", (e: { id: string }) => {
      if (!map.hasImage(e.id)) map.addImage(e.id, { width: 1, height: 1, data: new Uint8Array(4) })
    })
    map.on("moveend", () => {
      if (spin.current) return // every spin frame ends a move: nothing worth saving
      const c = map.getCenter()
      writeView(sessionStorage, { center: [c.lng, c.lat], zoom: map.getZoom(), bearing: map.getBearing(), pitch: map.getPitch() })
      if (map.getZoom() > 4) setAtGlobe(false) // zoomed in by hand: "Go to cameras" is done
    })
    // any touch of the map stops the spin
    for (const ev of ["mousedown", "touchstart", "wheel"] as const) map.on(ev, stopSpin)
    map.getCanvas().addEventListener("keydown", stopSpin)

    const interactive = ["cam-halo", "node-cluster", "node-point"]
    map.on("mousemove", (e: MapMouseEvent) => {
      if (measuring.current) return // the measure tool sets its own cursor
      const hit = map.queryRenderedFeatures(e.point, { layers: interactive.filter((l) => map.getLayer(l)) })
      map.getCanvas().style.cursor = hit.length ? "pointer" : ""
    })
    // right-click (long-press on touch) anywhere: the nearest cameras. A right-drag rotates the map: not a click.
    let rightDown: { x: number; y: number } | null = null
    map.on("mousedown", (e: MapMouseEvent) => { if (e.originalEvent.button === 2) rightDown = { x: e.point.x, y: e.point.y } })
    map.on("contextmenu", (e: MapMouseEvent) => {
      if (e.originalEvent.shiftKey) return // Shift: the browser's own menu
      e.originalEvent.preventDefault()
      const moved = rightDown ? Math.hypot(e.point.x - rightDown.x, e.point.y - rightDown.y) : 0
      rightDown = null
      if (measuring.current || moved > 5) return
      stopSpin()
      openPopup({ kind: "near", lngLat: [e.lngLat.lng, e.lngLat.lat] })
    })
    let press: { timer: number; x: number; y: number } | null = null
    const endPress = () => { if (press) clearTimeout(press.timer); press = null }
    map.on("touchstart", (e) => {
      endPress()
      if (e.originalEvent.touches.length !== 1 || measuring.current) return
      const { lng, lat } = e.lngLat
      press = { x: e.point.x, y: e.point.y, timer: window.setTimeout(() => {
        press = null
        openPopup({ kind: "near", lngLat: [lng, lat] })
      }, 600) }
    })
    map.on("touchmove", (e) => { if (press && Math.hypot(e.point.x - press.x, e.point.y - press.y) > 8) endPress() })
    map.on("touchend", endPress)
    map.on("touchcancel", endPress)

    map.on("click", (e: MapMouseEvent) => {
      if (measuring.current) return // clicks add measure points
      const present = (ids: string[]) => ids.filter((l) => map.getLayer(l))
      const cam = map.queryRenderedFeatures(e.point, { layers: present(["cam-halo"]) })[0]
      if (cam) return void onCamera(map, cam)
      const node = map.queryRenderedFeatures(e.point, { layers: present(["node-cluster", "node-point"]) })[0]
      if (node) return void onNode(map, node)
    })

    async function onCamera(map: MlMap, f: MapGeoJSONFeature) {
      const coords = (f.geometry as unknown as { coordinates: [number, number] }).coordinates
      const src = map.getSource("cams") as GeoJSONSource
      const clusterId = f.properties?.cluster_id
      if (clusterId !== undefined) {
        if (map.getZoom() < CAM_CLUSTER_MAX) {
          const zoom = await src.getClusterExpansionZoom(clusterId)
          map.easeTo({ center: coords, zoom: Math.min(zoom + 0.3, map.getMaxZoom()) })
          return
        }
        const leaves = await src.getClusterLeaves(clusterId, Infinity, 0)
        return showCameras(coords, leaves.flatMap((l) => parseIds(l.properties?.ids)))
      }
      showCameras(coords, parseIds(f.properties?.ids))
    }

    async function onNode(map: MlMap, f: MapGeoJSONFeature) {
      const coords = (f.geometry as unknown as { coordinates: [number, number] }).coordinates
      const clusterId = f.properties?.cluster_id
      if (clusterId !== undefined) {
        const zoom = await (map.getSource("nodes") as GeoJSONSource).getClusterExpansionZoom(clusterId)
        map.easeTo({ center: coords, zoom: zoom + 0.3 })
        return
      }
      const id = Number(f.properties?.id)
      if (live.current.nodeById.has(id)) openPopup({ kind: "node", nodeId: id, lngLat: coords })
    }

    function showCameras(coords: [number, number], ids: number[]) {
      const cams = ids.map((id) => live.current.camById.get(id)).filter((c): c is MapCamera => !!c)
      if (!cams.length) return
      if (cams.length === 1) { // one camera: straight to its card
        closePopup()
        live.current.setUrl({ camera: cams[0].id })
        return
      }
      const nodes = [...new Set(cams.map((c) => c.node_id).filter((id): id is number => id != null))]
      const title = nodes.length === 1 ? live.current.nodeById.get(nodes[0])?.name : undefined
      openPopup({ kind: "cams", ids: cams.map((c) => c.id), title, lngLat: coords })
    }

    return () => {
      closePopup()
      stopSpin()
      map.remove()
      mapRef.current = null
    }
  }, [openPopup, closePopup, stopSpin, measuring, attribution]) // all stable: the map is created once

  // ------------------------------------------------------------ base style (and on switch)
  useEffect(() => {
    const map = mapRef.current
    if (!map || !styleDef) return
    let cancelled = false
    setStyleState("loading")
    buildStyle(styleDef)
      .then((style) => {
        if (cancelled) return
        if (!style.glyphs) style.glyphs = FALLBACK_GLYPHS
        map.setStyle(style, { diff: false })
        map.once("style.load", () => !cancelled && setStyleState("ready"))
      })
      .catch(() => !cancelled && setStyleState("failed"))
    return () => { cancelled = true }
  }, [styleDef])

  // ------------------------------------------------------------ data and layer choices
  useEffect(() => {
    const map = mapRef.current
    if (!map || !styleTick) return
    ;(map.getSource("cams") as GeoJSONSource | undefined)?.setData(camGeo as GeoData)
    ;(map.getSource("nodes") as GeoJSONSource | undefined)?.setData(nodeGeo as GeoData)
  }, [camGeo, nodeGeo, styleTick])

  useEffect(() => {
    const map = mapRef.current
    if (!map || !styleTick) return
    for (const id of CAM_LAYERS) if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", layers.cameras ? "visible" : "none")
    if (map.getLayer("node-point")) map.setPaintProperty("node-point", "icon-translate", pinLift(layers.cameras))
  }, [layers.cameras, styleTick])

  // selected camera: a ring around its point
  useEffect(() => {
    const map = mapRef.current
    if (!map || !styleTick || !map.getLayer("cam-selected")) return
    map.setFilter("cam-selected", ["==", ["get", "key"], selected ? pointKey(selected.lat, selected.lon) : "-"])
  }, [selected, styleTick, camGeo])

  // ------------------------------------------------------------ 3D terrain (§2.2)
  useEffect(() => {
    const map = mapRef.current
    if (!map || !styleTick || !has3d) return
    if (!map.getSource("terrain")) {
      map.addSource("terrain", { type: "raster-dem", tiles: [config.terrain_url], encoding: "terrarium", tileSize: 256, maxzoom: 14 })
    }
    if (styleDef?.kind === "vector" && !map.getLayer("hillshade")) {
      if (!map.getSource("terrain-shade")) {
        map.addSource("terrain-shade", { type: "raster-dem", tiles: [config.terrain_url], encoding: "terrarium", tileSize: 256, maxzoom: 14 })
      }
      const firstSymbol = map.getStyle().layers.find((l) => l.type === "symbol")?.id
      map.addLayer({ id: "hillshade", type: "hillshade", source: "terrain-shade",
        paint: { "hillshade-exaggeration": 0.35, "hillshade-shadow-color": "#000000", "hillshade-highlight-color": "#ffffff" } }, firstSymbol)
    }
    if (map.getLayer("hillshade")) map.setLayoutProperty("hillshade", "visibility", view3d ? "visible" : "none")
    map.setTerrain(view3d ? { source: "terrain", exaggeration: config.terrain_exaggeration } : null)
  }, [view3d, styleTick, has3d, config.terrain_url, config.terrain_exaggeration, styleDef])

  const toggle3d = () => {
    const next = !layers.view3d
    setLayers((l) => ({ ...l, view3d: next }))
    const map = mapRef.current
    if (map && map.getZoom() > 5) map.easeTo(next ? { ...TILT, duration: 900 } : { pitch: 0, bearing: 0, duration: 900 })
  }

  // ------------------------------------------------------------ camera moves
  const flyToPoints = useCallback((pts: { lat: number; lon: number }[], maxZoom = 14) => {
    const map = mapRef.current
    const b = boundsOf(pts)
    if (!map || !b) return
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches
    map.fitBounds(b, { padding: { top: 110, bottom: 70, left: measure.active ? 400 : 70, right: selected ? 440 : 110 }, maxZoom, duration: reduce ? 0 : 1800,
      essential: true, ...(view3d ? TILT : { pitch: 0, bearing: 0 }) })
  }, [selected, view3d, measure.active])

  // card: keep the point left of the card; popup: low enough that the popup above it clears the filter bar
  const flyToCamera = useCallback((c: { lat: number; lon: number }, zoom = 17, forPopup = false) => {
    const map = mapRef.current
    if (!map) return
    map.flyTo({ center: [c.lon, c.lat], zoom, essential: true, ...(view3d ? TILT : { pitch: 0, bearing: 0 }),
      padding: forPopup ? { top: 380, bottom: 0, left: 0, right: 0 } : { top: 0, bottom: 0, left: 0, right: 400 } })
  }, [view3d])

  // the first view: a deep link goes straight to its target; else the spinning globe (MAP_M2C_PLAN §1)
  useEffect(() => {
    const map = mapRef.current
    if (!map || flown.current || styleState !== "ready") return
    if (atGlobe) {
      flown.current = true
      startSpin()
      return
    }
    if (!data) return
    flown.current = true
    if (measure.initial) return flyToPoints(measure.initial.points.map(([lon, lat]) => ({ lon, lat })), 16)
    const cam = url.camera != null ? camById.get(url.camera) : undefined
    const pole = url.pole != null ? nodeById.get(url.pole) : undefined
    if (cam) return flyToCamera(cam)
    if (url.camera != null) { // "Show on map" for a camera without a point (or not visible to this user)
      toast.info("This camera has no point on the map yet")
      setUrl({ camera: null })
    }
    if (pole) {
      flyToCamera(pole, 17, true)
      openPopup({ kind: "node", nodeId: pole.id, lngLat: [pole.lon, pole.lat] })
      return
    }
    if (url.place != null) flyToPoints(shownCams.length ? shownCams : shownNodes, 15)
  }, [data, styleState, atGlobe, startSpin, url.camera, url.pole, url.place, camById, nodeById, shownCams, shownNodes,
    flyToCamera, flyToPoints, openPopup, measure.initial, setUrl])

  // from the globe down to the cameras (all, or the filtered ones), ending tilted in 3D
  const goToCameras = () => {
    const map = mapRef.current
    stopSpin()
    setAtGlobe(false)
    if (!map) return
    const pts = shownCams.length ? shownCams : shownNodes
    const b = boundsOf(pts) ?? (config.bounds as [number, number, number, number])
    map.fitBounds(b, { padding: 80, maxZoom: 12, duration: reduceMotion() ? 0 : 3500, essential: true, ...(view3d ? TILT : {}) })
  }
  const leaveGlobe = () => { stopSpin(); setAtGlobe(false) }

  // a new filter: fly to what is left
  const lastPlace = useRef(url.place)
  useEffect(() => {
    if (lastPlace.current === url.place || !flown.current) return
    lastPlace.current = url.place
    closePopup()
    flyToPoints(shownCams.length ? shownCams : shownNodes, url.place == null ? 12 : 15)
  }, [url.place, shownCams, shownNodes, flyToPoints, closePopup])

  const onHit = (h: Hit) => {
    leaveGlobe()
    if (h.kind === "camera") {
      const c = camById.get(h.id)
      if (!c) return
      if (url.place != null && !c.ancestors.includes(url.place)) setUrl({ place: null, camera: c.id })
      else setUrl({ camera: c.id })
      closePopup()
      flyToCamera(c)
    } else if (h.kind === "node") {
      const n = nodeById.get(h.id)
      if (!n) return
      if (url.place != null && !n.ancestors.includes(url.place)) setUrl({ place: null })
      flyToCamera(n, 17, true)
      openPopup({ kind: "node", nodeId: n.id, lngLat: [n.lon, n.lat] })
    } else if (h.kind === "geo") {
      // a town / village / landmark: fly there and list the cameras near it (MAP_M2D_PLAN §1.3)
      const map = mapRef.current
      if (!map) return
      if (url.place != null) setUrl({ place: null })
      map.flyTo({ center: [h.lon, h.lat], zoom: zoomForKind(h.code), essential: true, duration: reduceMotion() ? 0 : 2200,
        ...(view3d ? TILT : { pitch: 0, bearing: 0 }), padding: { top: 380, bottom: 0, left: 0, right: 0 } })
      openPopup({ kind: "geo", name: h.label, sub: h.sub, lngLat: [h.lon, h.lat] })
    } else {
      setUrl({ place: h.id, camera: null })
    }
  }

  // Esc closes the popup, then the card
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || measuring.current || (e.target as HTMLElement)?.closest?.("input, textarea, [role=dialog]")) return
      if (popupRef.current) closePopup()
      else if (url.camera != null) setUrl({ camera: null })
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [url.camera, setUrl, closePopup, measuring])

  const openCard = (id: number) => { closePopup(); setUrl({ camera: id }) }
  const copy = (text: string) => host().copy(text).then(() => toast.success("Copied"), () => {})
  const origin = host().origin
  const copyLink = origin ? () => copy(shareLink(origin, params, view3d, layers.style)) : undefined
  const levels = (data?.levels ?? []).filter((lv) => lv.has_geo)
  const levelCount = (id: number) => shownNodes.filter((n) => n.level_id === id).length
  const selectedNode = selected?.node_id != null ? nodeById.get(selected.node_id) : undefined

  return (
    <div className="relative h-full min-h-[480px] overflow-hidden rounded-xl border bg-[#0d1119]">
      <div className="absolute inset-0">
        {/* MapLibre sets position: relative on its container, so the container fills a positioned wrapper */}
        <div ref={box} className="nvr-map h-full w-full" />
      </div>

      {/* filter + search */}
      {data && (
        <div className="pointer-events-none absolute left-3 right-48 top-3 z-20">
          <MapFilterBar data={data} placeId={url.place} places={config.places ?? 0} placesOnline={!!config.places_online}
            near={() => { const c = mapRef.current?.getCenter(); return c ? [c.lat, c.lng] : null }} onCopyLink={copyLink} onPlace={(id) => { leaveGlobe(); setUrl({ place: id }) }} onHit={onHit} />
        </div>
      )}

      {/* offline, measure, 3D, layers */}
      <div className="absolute right-3 top-3 z-20 flex gap-1.5">
        <OfflineChip cameras={offlineCams} since={activity?.since ?? {}} nodeById={nodeById}
          onPick={(c) => { leaveGlobe(); measure.stop(); closePopup(); setUrl({ camera: c.id }); flyToCamera(c) }} />
        <Button size="sm" variant="ghost" title="Measure distance; cameras along the line"
          onClick={() => { if (measure.active) measure.stop(); else { leaveGlobe(); closePopup(); measure.start() } }}
          className={cn("map-glass map-glass-hover h-9 rounded-[12px] text-white hover:bg-white/10 hover:text-white", measure.active && "!border-sky-300/60 text-sky-200")}>
          <Ruler className="size-4" /> Measure
        </Button>
        {has3d && (
          <Button size="sm" variant="ghost" onClick={toggle3d} title="3D terrain and tilt"
            className={cn("map-glass map-glass-hover h-9 rounded-[12px] text-white hover:bg-white/10 hover:text-white", view3d && "!border-sky-300/60 text-sky-200")}>
            <Box className="size-4" /> {view3d ? "3D" : "2D"}
          </Button>
        )}
        <Popover>
          <PopoverTrigger asChild>
            <Button size="sm" variant="ghost" className="map-glass map-glass-hover h-9 rounded-[12px] text-white hover:bg-white/10 hover:text-white">
              <Layers className="size-4" /> Layers
            </Button>
          </PopoverTrigger>
          <PopoverContent align="end" className="map-glass w-64 space-y-3 border-white/15 bg-transparent p-3 text-white">
            <div className="text-xs font-medium uppercase tracking-wide text-muted-foreground">Base map</div>
            <div className="grid grid-cols-3 gap-1">
              {config.styles.map((s) => (
                <button
                  key={s.key}
                  type="button"
                  onClick={() => setLayers((l) => ({ ...l, style: s.key }))}
                  className={cn(
                    "rounded-lg border px-2 py-1.5 text-xs transition-colors",
                    s.key === styleDef?.key ? "border-sky-300/60 bg-sky-300/15 text-sky-200" : "border-white/12 hover:bg-white/10",
                  )}
                >
                  {s.name}
                </button>
              ))}
            </div>
            <div className="text-xs font-medium uppercase tracking-wide text-muted-foreground">Layers</div>
            {levels.map((lv) => (
              <LayerRow
                key={lv.id}
                label={`${lv.name}s`}
                count={levelCount(lv.id)}
                checked={levelShown(layers, lv.id)}
                onChange={(on) => setLayers((l) => ({ ...l, levels: { ...l.levels, [String(lv.id)]: on } }))}
              />
            ))}
            <LayerRow
              label="Cameras"
              count={shownCams.length}
              checked={layers.cameras}
              onChange={(on) => setLayers((l) => ({ ...l, cameras: on }))}
            />
            {config.boundaries && (
              <>
                <LayerRow label="State borders" count={config.boundaries.states} checked={layers.borders}
                  onChange={(on) => setLayers((l) => ({ ...l, borders: on }))} />
                {layers.borders && (
                  <LayerRow label="State names" checked={layers.stateNames}
                    onChange={(on) => setLayers((l) => ({ ...l, stateNames: on }))} />
                )}
              </>
            )}
            {!!data?.unplaced && (
              <Link to="/locations" className="flex items-center gap-2 border-t pt-2 text-xs text-muted-foreground hover:text-foreground">
                <MapPinOff className="size-3.5" /> {data.unplaced} camera{data.unplaced === 1 ? "" : "s"} not on the map
              </Link>
            )}
          </PopoverContent>
        </Popover>
      </div>

      {/* measure panel */}
      {measure.active && (
        <div className="pointer-events-none absolute bottom-20 left-3 top-[4.25rem] z-20 flex items-start">
          <MeasurePanel m={measure} onOpen={(id) => {
            const c = camById.get(id)
            setUrl({ camera: id })
            if (c) flyToCamera(c, 18)
          }} />
        </div>
      )}

      {/* camera card */}
      {selected && (
        <div className="pointer-events-none absolute bottom-3 right-3 top-14 z-20 flex justify-end">
          <CameraCard
            key={selected.id}
            cam={selected}
            node={selectedNode}
            pathIds={selectedNode ? [...selectedNode.ancestors, selectedNode.id] : selected.ancestors}
            onClose={() => setUrl({ camera: null })}
            onZoom={() => flyToCamera(selected, 18)}
            onPlace={(id) => setUrl({ place: id })}
          />
        </div>
      )}

      {/* on the spinning globe: down to the cameras */}
      {atGlobe && styleState === "ready" && (
        <div className="pointer-events-none absolute inset-x-0 bottom-16 z-20 flex justify-center">
          <button type="button" onClick={goToCameras}
            className="map-glass map-glass-hover pointer-events-auto flex items-center gap-2 rounded-full px-5 py-2.5 text-sm font-medium text-white">
            <Navigation className="size-4 text-sky-300" />
            Go to cameras
            {data && <span className="text-xs font-normal text-white/60">{data.cameras.length} on the map</span>}
          </button>
        </div>
      )}

      {/* legend */}
      {layers.cameras && (
        <div className="map-glass pointer-events-none absolute bottom-10 left-3 z-10 flex gap-3 px-3 py-1.5 text-xs">
          <Legend color={COLORS.ok} label="All online" />
          <Legend color={COLORS.some} label="Some offline" />
          <Legend color={COLORS.down} label="Offline" />
        </div>
      )}

      {styleState === "loading" && (
        <div className="pointer-events-none absolute inset-x-0 bottom-20 z-10 flex justify-center">
          <span className="flex items-center gap-2 rounded-full bg-background/85 px-3 py-1 text-xs shadow">
            <Loader2 className="size-3.5 animate-spin" /> Loading map…
          </span>
        </div>
      )}
      {styleState === "failed" && (
        <div className="absolute inset-x-0 top-16 z-10 mx-auto w-fit max-w-md">
          <ErrorState error="Map tiles are not reachable. The online map needs internet access from this browser." />
        </div>
      )}
      {error && (
        <div className="absolute inset-x-0 bottom-20 z-10 mx-auto w-fit max-w-md">
          <ErrorState error={error} />
        </div>
      )}

      {/* popup content (rendered into MapLibre's popup element) */}
      {popup && createPortal(
        popup.kind === "near" ? (
          <NearestPopup lat={popup.lngLat[1]} lon={popup.lngLat[0]} cameras={shownCams} onOpen={openCard}
            onCopy={copy}
            onPlay={can(Perm.LIVE) ? (ids) => navigate(`/live?cameras=${ids.join(",")}`) : undefined} />
        ) : popup.kind === "geo" ? (
          <PlacePopup name={popup.name} sub={popup.sub} lat={popup.lngLat[1]} lon={popup.lngLat[0]}
            cameras={data?.cameras ?? []} onOpen={openCard} />
        ) : popup.kind === "cams" ? (
          <CameraListPopup cameras={popup.ids.map((id) => camById.get(id)).filter((c): c is MapCamera => !!c)} title={popup.title} onOpen={openCard} />
        ) : nodeById.get(popup.nodeId) ? (
          <NodePopup
            node={nodeById.get(popup.nodeId)!}
            cameras={(data?.cameras ?? []).filter((c) => c.node_id === popup.nodeId)}
            onOpen={openCard}
            onPlay={can(Perm.LIVE) ? () => {
              const n = nodeById.get(popup.nodeId)!
              navigate(`/live?location=${n.id}&name=${encodeURIComponent(n.name)}`)
            } : undefined}
          />
        ) : null,
        popup.el,
      )}
    </div>
  )
}

function LayerRow({ label, count, checked, onChange }: { label: string; count?: number; checked: boolean; onChange: (on: boolean) => void }) {
  return (
    <label className="flex cursor-pointer items-center justify-between gap-2 text-sm">
      <span>
        {label}{count != null && <span className="tabular-nums text-muted-foreground"> ({count})</span>}
      </span>
      <Switch checked={checked} onCheckedChange={onChange} />
    </label>
  )
}

function Legend({ color, label }: { color: string; label: string }) {
  return (
    <span className="flex items-center gap-1.5">
      <span className="inline-block size-2.5 rounded-full border-2" style={{ borderColor: color }} />
      {label}
    </span>
  )
}

/** Our sources and layers. Called after every style load (a style switch removes them). */
function install(map: MlMap, camGeo: unknown, nodeGeo: unknown, camerasOn: boolean) {
  addIcons(map)
  map.addSource("nodes", {
    type: "geojson",
    data: nodeGeo as GeoData,
    cluster: true,
    clusterRadius: 36,
    clusterMaxZoom: 12,
  })
  map.addSource("cams", {
    type: "geojson",
    data: camGeo as GeoData,
    cluster: true,
    clusterRadius: 48,
    clusterMaxZoom: CAM_CLUSTER_MAX,
    maxzoom: 20,
    clusterProperties: { count: ["+", ["get", "count"]], offline: ["+", ["get", "offline"]] },
  })

  // poles (under the cameras)
  map.addLayer({
    id: "node-cluster", type: "circle", source: "nodes", filter: ["has", "point_count"],
    paint: { "circle-radius": ["step", ["get", "point_count"], 12, 20, 15, 100, 19], "circle-color": "#2b303b",
      "circle-stroke-color": COLORS.pole, "circle-stroke-width": 1.5, "circle-opacity": 0.92 },
  })
  map.addLayer({
    id: "node-cluster-text", type: "symbol", source: "nodes", filter: ["has", "point_count"],
    layout: { "text-field": ["get", "point_count_abbreviated"], "text-font": FONT, "text-size": 11, "text-allow-overlap": true },
    paint: { "text-color": COLORS.pole },
  })
  map.addLayer({
    id: "node-point", type: "symbol", source: "nodes", filter: ["!", ["has", "point_count"]],
    layout: {
      // a pin: its tip is the point; a little bigger close up (MAP_M2C_PLAN §3)
      "icon-image": "nvr-pole", "icon-anchor": "bottom", "icon-allow-overlap": true, "icon-ignore-placement": true,
      "icon-size": ["interpolate", ["linear"], ["zoom"], 8, 0.8, 12, 0.95, 18, 1.25],
      "text-field": ["step", ["zoom"], "", 14, ["get", "name"]], "text-font": FONT, "text-size": 11.5,
      "text-offset": [0, 1.4], "text-anchor": "top", "text-optional": true,
    },
    paint: { "text-color": "#f0e3c4", "text-halo-color": "#151a23", "text-halo-width": 1.4,
      "icon-translate": pinLift(camerasOn) },
  })

  // cameras: one halo per point / cluster, ring colour = health, icon, number badge when more than one
  const vis = camerasOn ? "visible" : "none"
  map.addLayer({
    id: "cam-halo", type: "circle", source: "cams", layout: { visibility: vis },
    paint: {
      "circle-radius": ["step", ["get", "count"], 14, 10, 17, 50, 21, 200, 25],
      "circle-color": COLORS.halo, "circle-opacity": 0.95,
      "circle-stroke-color": healthColor, "circle-stroke-width": 2.5,
    },
  })
  map.addLayer({
    id: "cam-icon", type: "symbol", source: "cams",
    layout: { visibility: vis, "icon-image": "nvr-camera", "icon-allow-overlap": true, "icon-ignore-placement": true },
  })
  map.addLayer({
    id: "cam-badge", type: "circle", source: "cams", filter: [">", ["get", "count"], 1], layout: { visibility: vis },
    paint: { "circle-radius": ["case", [">=", ["get", "count"], 1000], 12.5, [">=", ["get", "count"], 100], 11, [">=", ["get", "count"], 10], 9.5, 8.5],
      "circle-color": COLORS.badge, "circle-translate": [13, -13],
      "circle-stroke-color": COLORS.halo, "circle-stroke-width": 1.5 },
  })
  map.addLayer({
    id: "cam-badge-text", type: "symbol", source: "cams", filter: [">", ["get", "count"], 1],
    layout: { visibility: vis, "text-field": ["to-string", ["get", "count"]], "text-font": FONT,
      "text-size": ["case", [">=", ["get", "count"], 100], 9, 10],
      "text-allow-overlap": true, "text-ignore-placement": true },
    paint: { "text-color": "#10141c", "text-translate": [13, -13] },
  })
  map.addLayer({
    id: "cam-selected", type: "circle", source: "cams", filter: ["==", ["get", "key"], "-"], layout: { visibility: vis },
    paint: { "circle-radius": 23, "circle-color": "rgba(0,0,0,0)", "circle-stroke-color": COLORS.pick, "circle-stroke-width": 3 },
  })
}
