import "maplibre-gl/dist/maplibre-gl.css"
import "./map.css"
import * as maplibregl from "maplibre-gl"
// v6 finds its worker with a runtime URL that bundlers cannot see: hand it the (self-contained) worker file
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url"
import type { GeoJSONSource, Map as MlMap, MapGeoJSONFeature, MapMouseEvent, StyleSpecification } from "maplibre-gl"
import { Layers, MapPinOff, Loader2 } from "lucide-react"
import { useEffect, useMemo, useRef, useState } from "react"
import { createRoot, type Root } from "react-dom/client"
import { Link, useNavigate } from "react-router"
import { useMapConfig, useMapFeatures } from "@/api/queries"
import type { MapCamera, MapConfig, MapFeatures } from "@/api/types"
import { ErrorState, Loading } from "@/components/common"
import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { Switch } from "@/components/ui/switch"
import { cn } from "@/lib/utils"
import { addIcons } from "./icons"
import {
  boundsOf, groupByPoint, type LayerState, levelShown, nodeCollection, parseIds, readLayers, readView, writeLayers, writeView,
} from "./mapData"
import { buildStyle } from "./mapStyle"
import { CameraListPopup, NodePopup } from "./MapPopups"

maplibregl.setWorkerUrl(workerUrl)

/** Map view (docs/ESSI-Service-doc/70_MAP_PLAN.md): globe → J&K, geo locations (poles) and placed cameras, grouped
 *  per point and clustered when zoomed out, with a layers button. */
export function MapPage() {
  const cfg = useMapConfig()
  const feats = useMapFeatures()
  if (cfg.isPending) return <Loading />
  if (cfg.isError) return <ErrorState error={cfg.error} />
  return <MapView config={cfg.data} data={feats.data} error={feats.error} />
}

const COLORS = { ok: "#4fbf87", some: "#e8a838", down: "#e5534b", halo: "#232a37", badge: "#88c0d0", pole: "#c7a35a" }
const FONT = ["Noto Sans Bold"]
const FALLBACK_GLYPHS = "https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf"
const CAM_CLUSTER_MAX = 18 // above this, points that still overlap (poles 0.5 m apart) open one list
const CAM_LAYERS = ["cam-halo", "cam-icon", "cam-badge", "cam-badge-text"]
const START = { center: [76.5, 24] as [number, number], zoom: 1.7 } // globe over India

type GeoData = Parameters<GeoJSONSource["setData"]>[0]

const healthColor: maplibregl.ExpressionSpecification = [
  "case",
  ["<=", ["get", "offline"], 0], COLORS.ok,
  [">=", ["get", "offline"], ["get", "count"]], COLORS.down,
  COLORS.some,
]

function MapView({ config, data, error }: { config: MapConfig; data?: MapFeatures; error: Error | null }) {
  const navigate = useNavigate()
  const box = useRef<HTMLDivElement>(null)
  const mapRef = useRef<MlMap | null>(null)
  const popupRef = useRef<{ popup: maplibregl.Popup; root: Root } | null>(null)
  const flown = useRef(false)
  const [layers, setLayers] = useState<LayerState>(() => readLayers(localStorage, config.default_style))
  const [styleState, setStyleState] = useState<"loading" | "ready" | "failed">("loading")
  const [styleTick, setStyleTick] = useState(0) // bumps after each style load: sources exist again

  const styleDef = config.styles.find((s) => s.key === layers.style) ?? config.styles[0]
  const camById = useMemo(() => new Map((data?.cameras ?? []).map((c) => [c.id, c])), [data])
  const nodeById = useMemo(() => new Map((data?.nodes ?? []).map((n) => [n.id, n])), [data])
  const camGeo = useMemo(() => groupByPoint(data?.cameras ?? []), [data])
  const nodeGeo = useMemo(() => {
    const shown = new Set((data?.levels ?? []).filter((lv) => levelShown(layers, lv.id)).map((lv) => lv.id))
    return nodeCollection(data?.nodes ?? [], shown)
  }, [data, layers])

  // latest values for map callbacks (registered once)
  const live = useRef({ camGeo, nodeGeo, camById, nodeById, layers, navigate })
  useEffect(() => { live.current = { camGeo, nodeGeo, camById, nodeById, layers, navigate } })

  useEffect(() => writeLayers(localStorage, layers), [layers])

  // ------------------------------------------------------------ create the map once
  useEffect(() => {
    if (!box.current) return
    const saved = readView(localStorage)
    const map = new maplibregl.Map({
      container: box.current,
      style: { version: 8, sources: {}, layers: [], projection: { type: "globe" } } as StyleSpecification,
      center: saved?.center ?? START.center,
      zoom: saved?.zoom ?? START.zoom,
      bearing: saved?.bearing ?? 0,
      pitch: saved?.pitch ?? 0,
      maxZoom: 20,
      attributionControl: { compact: true },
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
      const c = map.getCenter()
      writeView(localStorage, { center: [c.lng, c.lat], zoom: map.getZoom(), bearing: map.getBearing(), pitch: map.getPitch() })
    })

    const interactive = ["cam-halo", "node-cluster", "node-point"]
    map.on("mousemove", (e: MapMouseEvent) => {
      const hit = map.queryRenderedFeatures(e.point, { layers: interactive.filter((l) => map.getLayer(l)) })
      map.getCanvas().style.cursor = hit.length ? "pointer" : ""
    })
    map.on("click", (e: MapMouseEvent) => {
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
        return showCameras(map, coords, leaves.flatMap((l) => parseIds(l.properties?.ids)))
      }
      showCameras(map, coords, parseIds(f.properties?.ids))
    }

    async function onNode(map: MlMap, f: MapGeoJSONFeature) {
      const coords = (f.geometry as unknown as { coordinates: [number, number] }).coordinates
      const clusterId = f.properties?.cluster_id
      if (clusterId !== undefined) {
        const zoom = await (map.getSource("nodes") as GeoJSONSource).getClusterExpansionZoom(clusterId)
        map.easeTo({ center: coords, zoom: zoom + 0.3 })
        return
      }
      const node = live.current.nodeById.get(Number(f.properties?.id))
      if (!node) return
      const cams = [...live.current.camById.values()].filter((c) => c.node_id === node.id)
      openPopup(map, coords, <NodePopup node={node} cameras={cams} onNavigate={live.current.navigate} />)
    }

    function showCameras(map: MlMap, coords: [number, number], ids: number[]) {
      const cams = ids.map((id) => live.current.camById.get(id)).filter((c): c is MapCamera => !!c)
      if (!cams.length) return
      const nodes = [...new Set(cams.map((c) => c.node_id).filter((id): id is number => id != null))]
      const title = nodes.length === 1 ? live.current.nodeById.get(nodes[0])?.name : undefined
      openPopup(map, coords, <CameraListPopup cameras={cams} title={title} onNavigate={live.current.navigate} />)
    }

    function openPopup(map: MlMap, coords: [number, number], content: React.ReactNode) {
      closePopup()
      const el = document.createElement("div")
      const root = createRoot(el)
      root.render(content)
      const popup = new maplibregl.Popup({ maxWidth: "340px", offset: 18, className: "nvr-map-popup" })
        .setLngLat(coords).setDOMContent(el).addTo(map)
      popup.on("close", () => {
        if (popupRef.current?.popup === popup) popupRef.current = null
        setTimeout(() => root.unmount(), 0)
      })
      popupRef.current = { popup, root }
    }

    function closePopup() {
      popupRef.current?.popup.remove()
      popupRef.current = null
    }

    return () => {
      closePopup()
      map.remove()
      mapRef.current = null
    }
  }, [])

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
  }, [layers.cameras, styleTick])

  // ------------------------------------------------------------ fly from the globe to the cameras, once
  useEffect(() => {
    const map = mapRef.current
    if (!map || flown.current || !data || styleState !== "ready") return
    flown.current = true
    const pts = data.cameras.length ? data.cameras : data.nodes
    const b = boundsOf(pts) ?? (config.bounds as [number, number, number, number])
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches
    map.fitBounds(b, { padding: 70, maxZoom: 12, duration: reduce ? 0 : 3200, essential: true })
  }, [data, styleState, config.bounds])

  const levels = data?.levels ?? []
  const levelCount = (id: number) => (data?.nodes ?? []).filter((n) => n.level_id === id).length

  return (
    <div className="relative h-full min-h-[480px] overflow-hidden rounded-xl border bg-[#0d1119]">
      <div className="absolute inset-0">
        {/* MapLibre sets position: relative on its container, so the container fills a positioned wrapper */}
        <div ref={box} className="nvr-map h-full w-full" />
      </div>

      {/* layers button */}
      <div className="absolute right-3 top-3 z-10">
        <Popover>
          <PopoverTrigger asChild>
            <Button size="sm" variant="secondary" className="shadow-lg">
              <Layers className="size-4" /> Layers
            </Button>
          </PopoverTrigger>
          <PopoverContent align="end" className="w-64 space-y-3 p-3">
            <div className="text-xs font-medium uppercase tracking-wide text-muted-foreground">Base map</div>
            <div className="grid grid-cols-3 gap-1">
              {config.styles.map((s) => (
                <button
                  key={s.key}
                  type="button"
                  onClick={() => setLayers((l) => ({ ...l, style: s.key }))}
                  className={cn(
                    "rounded-md border px-2 py-1.5 text-xs transition-colors",
                    s.key === styleDef?.key ? "border-primary bg-primary/15 text-primary" : "hover:bg-accent",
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
              count={data?.cameras.length ?? 0}
              checked={layers.cameras}
              onChange={(on) => setLayers((l) => ({ ...l, cameras: on }))}
            />
            {!!data?.unplaced && (
              <Link to="/locations" className="flex items-center gap-2 border-t pt-2 text-xs text-muted-foreground hover:text-foreground">
                <MapPinOff className="size-3.5" /> {data.unplaced} camera{data.unplaced === 1 ? "" : "s"} not on the map
              </Link>
            )}
          </PopoverContent>
        </Popover>
      </div>

      {/* legend */}
      {layers.cameras && (
        <div className="pointer-events-none absolute left-3 top-3 z-10 flex gap-3 rounded-lg bg-background/80 px-3 py-1.5 text-xs shadow backdrop-blur">
          <Legend color={COLORS.ok} label="All online" />
          <Legend color={COLORS.some} label="Some offline" />
          <Legend color={COLORS.down} label="Offline" />
        </div>
      )}

      {styleState === "loading" && (
        <div className="pointer-events-none absolute inset-x-0 bottom-10 z-10 flex justify-center">
          <span className="flex items-center gap-2 rounded-full bg-background/85 px-3 py-1 text-xs shadow">
            <Loader2 className="size-3.5 animate-spin" /> Loading map…
          </span>
        </div>
      )}
      {styleState === "failed" && (
        <div className="absolute inset-x-0 top-14 z-10 mx-auto w-fit max-w-md">
          <ErrorState error="Map tiles are not reachable. The online map needs internet access from this browser." />
        </div>
      )}
      {error && (
        <div className="absolute inset-x-0 bottom-10 z-10 mx-auto w-fit max-w-md">
          <ErrorState error={error} />
        </div>
      )}
    </div>
  )
}

function LayerRow({ label, count, checked, onChange }: { label: string; count: number; checked: boolean; onChange: (on: boolean) => void }) {
  return (
    <label className="flex cursor-pointer items-center justify-between gap-2 text-sm">
      <span>
        {label} <span className="tabular-nums text-muted-foreground">({count})</span>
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
      "icon-image": "nvr-pole", "icon-allow-overlap": true, "icon-ignore-placement": true,
      "text-field": ["step", ["zoom"], "", 14, ["get", "name"]], "text-font": FONT, "text-size": 11,
      "text-offset": [0, 1.3], "text-anchor": "top", "text-optional": true,
    },
    paint: { "text-color": "#f0e3c4", "text-halo-color": "#151a23", "text-halo-width": 1.4 },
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
}
