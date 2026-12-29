// India state outlines on the map (docs/MAP_M2D_PLAN.md §2.3): our own layers from the official boundary file, drawn
// over the imagery and under the camera / pole layers. The base styles' borders stay removed (mapStyle.ts), so these
// are the only borders on the map.
import type { FilterSpecification, GeoJSONSource, Map as MlMap } from "maplibre-gl"

export type Boundaries = { type: "FeatureCollection"; features: unknown[] }
import { useEffect } from "react"

const LINE_LAYERS = ["india-outline-glow", "india-outline-casing", "india-outline", "india-state-casing", "india-state-lines"]
const NAME_LAYER = "india-state-names"
const UNDER = ["node-cluster", "node-cluster-text", "node-point", "cam-halo"] // ours go below the first one present
const EMPTY = { type: "FeatureCollection" as const, features: [] }

export function useBoundaries(mapRef: React.RefObject<MlMap | null>, styleTick: number, data: Boundaries | undefined,
  show: { borders: boolean; names: boolean }, font: string[]) {
  // source + layers, again after every style change
  useEffect(() => {
    const map = mapRef.current
    if (!map || !styleTick) return
    if (!map.getSource("india")) map.addSource("india", { type: "geojson", data: (data ?? EMPTY) as never, tolerance: 0.2 })
    const before = UNDER.find((id) => map.getLayer(id))
    const add = (spec: Parameters<MlMap["addLayer"]>[0]) => { if (!map.getLayer(spec.id)) map.addLayer(spec, before) }
    const lines: FilterSpecification = ["==", ["get", "layer"], "outline"]
    add({ id: "india-outline-glow", type: "line", source: "india", filter: lines, maxzoom: 12,
      layout: { "line-join": "round" },
      paint: { "line-color": "#ffffff", "line-width": ["interpolate", ["linear"], ["zoom"], 3, 4, 8, 8], "line-blur": 5, "line-opacity": 0.22 } })
    // a dark edge under the light line: readable on snow and desert as well as forest
    add({ id: "india-outline-casing", type: "line", source: "india", filter: lines, maxzoom: 12,
      layout: { "line-join": "round" },
      paint: { "line-color": "#0d1119", "line-width": ["interpolate", ["linear"], ["zoom"], 3, 2.6, 8, 4], "line-opacity": 0.6 } })
    add({ id: "india-state-casing", type: "line", source: "india", filter: ["==", ["get", "layer"], "state_line"], minzoom: 3.5, maxzoom: 12,
      layout: { "line-join": "round" },
      paint: { "line-color": "#0d1119", "line-width": ["interpolate", ["linear"], ["zoom"], 4, 1.8, 9, 3], "line-opacity": 0.35 } })
    add({ id: "india-outline", type: "line", source: "india", filter: lines, maxzoom: 12,
      layout: { "line-join": "round" },
      paint: { "line-color": "#f4f1e8", "line-width": ["interpolate", ["linear"], ["zoom"], 3, 1.1, 8, 2], "line-opacity": 0.85 } })
    add({ id: "india-state-lines", type: "line", source: "india", filter: ["==", ["get", "layer"], "state_line"], minzoom: 3.5, maxzoom: 12,
      layout: { "line-join": "round" },
      paint: { "line-color": "#f4f1e8", "line-width": ["interpolate", ["linear"], ["zoom"], 4, 0.6, 9, 1.3],
        "line-opacity": ["interpolate", ["linear"], ["zoom"], 3.5, 0.25, 6, 0.55] } })
    add({ id: NAME_LAYER, type: "symbol", source: "india", filter: ["==", ["get", "layer"], "state_label"], minzoom: 4, maxzoom: 9,
      layout: { "text-field": ["get", "name"], "text-font": font, "text-transform": "uppercase", "text-letter-spacing": 0.14,
        "text-size": ["interpolate", ["linear"], ["zoom"], 4, 9.5, 8, 12.5], "text-max-width": 7, "text-padding": 6 },
      paint: { "text-color": "#f4f1e8", "text-opacity": 0.8, "text-halo-color": "rgba(13,17,25,0.85)", "text-halo-width": 1.4 } })
  }, [mapRef, styleTick]) // eslint-disable-line react-hooks/exhaustive-deps -- data / font set below

  useEffect(() => {
    const src = mapRef.current?.getSource("india") as GeoJSONSource | undefined
    src?.setData((data ?? EMPTY) as never)
  }, [mapRef, styleTick, data])

  useEffect(() => {
    const map = mapRef.current
    if (!map || !styleTick) return
    for (const id of LINE_LAYERS) if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", show.borders ? "visible" : "none")
    if (map.getLayer(NAME_LAYER)) map.setLayoutProperty(NAME_LAYER, "visibility", show.borders && show.names ? "visible" : "none")
  }, [mapRef, styleTick, show.borders, show.names])
}
