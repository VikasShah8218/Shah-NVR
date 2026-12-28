// Base map styles (docs/MAP_PLAN.md D2/D3): load the chosen style, remove every boundary line
// (D3: no country borders, no disputed lines), add the globe and its atmosphere.
import type { LayerSpecification, StyleSpecification } from "maplibre-gl"
import type { MapStyleDef } from "@/api/types"

const cache = new Map<string, Promise<StyleSpecification>>()

function fetchStyle(url: string): Promise<StyleSpecification> {
  let p = cache.get(url)
  if (!p) {
    p = fetch(url).then((r) => {
      if (!r.ok) throw new Error(`Map style ${r.status}`)
      return r.json() as Promise<StyleSpecification>
    })
    p.catch(() => cache.delete(url))
    cache.set(url, p)
  }
  return p
}

/** Border lines and state / province labels (D3). OSM state labels name disputed areas (e.g. "Azad Kashmir"),
 *  which a J&K government deployment must not show; country and city labels stay. */
function isBoundary(layer: LayerSpecification): boolean {
  const sl = (layer as { "source-layer"?: string })["source-layer"] ?? ""
  if (sl === "boundary" || sl === "boundaries" || /boundar|disputed/i.test(layer.id)) return true
  return sl === "place" && /state|province|region/i.test(layer.id)
}

/** Label layers worth keeping on satellite imagery: places, water and road names. */
function isUsefulLabel(layer: LayerSpecification): boolean {
  if (layer.type !== "symbol") return false
  const sl = (layer as { "source-layer"?: string })["source-layer"] ?? ""
  return ["place", "water_name", "transportation_name", "mountain_peak"].includes(sl)
}

function globe(style: StyleSpecification): StyleSpecification {
  return {
    ...style,
    projection: { type: "globe" },
    sky: {
      "sky-color": "#1b2333",
      "horizon-color": "#4a6487",
      "fog-color": "#2a3547",
      "sky-horizon-blend": 0.6,
      "horizon-fog-blend": 0.5,
      "fog-ground-blend": 0.4,
      // the glow around the globe fades out as you zoom into a flat map
      "atmosphere-blend": ["interpolate", ["linear"], ["zoom"], 0, 1, 5, 1, 7, 0],
    },
  }
}

export async function buildStyle(def: MapStyleDef): Promise<StyleSpecification> {
  if (def.kind === "raster") {
    const labels = def.labels_url ? await fetchStyle(def.labels_url).catch(() => null) : null
    const style: StyleSpecification = {
      version: 8,
      glyphs: labels?.glyphs,
      sprite: labels?.sprite,
      sources: {
        ...(labels?.sources ?? {}),
        // Esri has no z19 over much of J&K (grey "Map data not yet available" tiles): stretch z18 instead
        imagery: { type: "raster", tiles: [def.url], tileSize: 256, maxzoom: 18, attribution: def.attribution },
      },
      layers: [
        { id: "imagery", type: "raster", source: "imagery" },
        ...(labels?.layers ?? []).filter((l) => isUsefulLabel(l) && !isBoundary(l)),
      ],
    }
    return globe(style)
  }
  const base = await fetchStyle(def.url)
  return globe({ ...base, layers: base.layers.filter((l) => !isBoundary(l)) })
}
