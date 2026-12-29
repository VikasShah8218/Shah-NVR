// Expanding rings on the map (docs/MAP_M2B_PLAN.md §3.1 offline, §3.4 events): one small HTML marker per pulse,
// animated by CSS (`.map-pulse` in map.css) and removed after 6 s. Markers do not touch the map's sources, so the
// camera layers never re-tile (animating a GeoJSON source or a data-driven paint value made the icons flicker).
import * as maplibregl from "maplibre-gl"
import type { Map as MlMap } from "maplibre-gl"
import { useCallback, useEffect, useRef } from "react"

const LIFE_MS = 6000
const MAX = 50

export function usePulses(mapRef: React.RefObject<MlMap | null>) {
  const live = useRef(new Set<{ marker: maplibregl.Marker; timer: number }>())

  useEffect(() => {
    const all = live.current
    return () => { for (const p of all) { clearTimeout(p.timer); p.marker.remove() } all.clear() }
  }, [])

  return useCallback((items: { lon: number; lat: number; color: string }[]) => {
    const map = mapRef.current
    if (!map || !items.length || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return
    for (const it of items) {
      if (live.current.size >= MAX) break
      const el = document.createElement("div")
      el.className = "map-pulse"
      el.style.setProperty("--pulse", it.color)
      el.innerHTML = "<span></span><span></span>"
      const marker = new maplibregl.Marker({ element: el, pitchAlignment: "map", rotationAlignment: "map" })
        .setLngLat([it.lon, it.lat]).addTo(map)
      const entry = { marker, timer: 0 }
      entry.timer = window.setTimeout(() => { marker.remove(); live.current.delete(entry) }, LIFE_MS)
      live.current.add(entry)
    }
  }, [mapRef])
}
