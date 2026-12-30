import { ArrowUp, ChevronRight, Copy, Crosshair, Grid2x2, ImageOff, Navigation, Play } from "lucide-react"
import type { MapCamera, MapNode } from "@/api/types"
import { cameraType, nearestCameras } from "./mapFilter"
import { bearing, compass, formatDistance } from "./mapRoute"
import { useCameraPhotos } from "./mapPhotos"
import { host } from "@/lib/host"

const STATE_DOT: Record<MapCamera["state"], { color: string; label: string }> = {
  online: { color: "#4fbf87", label: "Online" },
  offline: { color: "#e5534b", label: "Offline" },
  disabled: { color: "#7b8494", label: "Disabled" },
}

/** The cameras of one point (a pole) or of a cluster that cannot split further. */
export function CameraListPopup({ cameras, title, onOpen }: { cameras: MapCamera[]; title?: string; onOpen: (id: number) => void }) {
  const sorted = [...cameras].sort((a, b) => a.name.localeCompare(b.name))
  const offline = cameras.filter((c) => c.state === "offline").length
  return (
    <div className="w-80 text-sm">
      <div className="mb-2 flex items-baseline justify-between gap-2">
        <div className="truncate font-semibold">{title ?? `${cameras.length} cameras`}</div>
        <div className="shrink-0 text-xs text-muted-foreground">
          {cameras.length} camera{cameras.length === 1 ? "" : "s"}{offline ? ` · ${offline} offline` : ""}
        </div>
      </div>
      <CameraRows cameras={sorted} onOpen={onOpen} />
    </div>
  )
}

export function NodePopup({ node, cameras, onOpen, onPlay }: {
  node: MapNode; cameras: MapCamera[]; onOpen: (id: number) => void; onPlay?: () => void
}) {
  return (
    <div className="w-80 text-sm">
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <div className="font-semibold">{node.name}{node.code && node.code !== node.name ? ` (${node.code})` : ""}</div>
          <div className="text-xs text-muted-foreground">{node.path}</div>
        </div>
        {onPlay && cameras.length > 0 && (
          <button type="button" onClick={onPlay} title="Play every camera of this pole on the Live page"
            className="map-glass-hover flex shrink-0 items-center gap-1 rounded-lg border border-white/15 bg-white/[0.06] px-2 py-1 text-xs hover:text-white">
            <Grid2x2 className="size-3.5" /> Play all
          </button>
        )}
      </div>
      <div className="mb-2 mt-0.5 font-mono text-[11px] text-muted-foreground">{node.lat.toFixed(6)}, {node.lon.toFixed(6)}</div>
      {cameras.length ? (
        <CameraRows cameras={[...cameras].sort((a, b) => a.name.localeCompare(b.name))} onOpen={onOpen} />
      ) : (
        <div className="text-xs text-muted-foreground">No cameras you can see on this location.</div>
      )}
    </div>
  )
}

function CameraRows({ cameras, onOpen }: { cameras: MapCamera[]; onOpen: (id: number) => void }) {
  const photos = useCameraPhotos(cameras.map((c) => c.id), 160)
  return (
    <ul className="max-h-72 space-y-1 overflow-y-auto pr-1">
      {cameras.map((c) => {
        const photo = photos.get(c.id)
        const type = cameraType(c.name)
        return (
          <li key={c.id}>
            <button type="button" onClick={() => onOpen(c.id)}
              className="flex w-full items-center gap-2 rounded-lg p-1 text-left transition-colors hover:bg-white/10">
              <span className="relative grid h-9 w-16 shrink-0 place-items-center overflow-hidden rounded bg-black/60">
                {photo ? <img src={photo.url} alt="" className="h-full w-full object-cover" loading="lazy" />
                  : <ImageOff className="size-3.5 text-muted-foreground" />}
                <span className="absolute left-0.5 top-0.5 size-2 rounded-full ring-1 ring-black/40"
                  style={{ background: STATE_DOT[c.state].color }} title={STATE_DOT[c.state].label} />
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate font-mono text-xs" title={c.name}>{c.name}</span>
                <span className="block text-[11px] text-muted-foreground">{[type, STATE_DOT[c.state].label].filter(Boolean).join(" · ")}</span>
              </span>
              <ChevronRight className="size-3.5 shrink-0 text-muted-foreground" />
            </button>
          </li>
        )
      })}
    </ul>
  )
}

/** A place from the place search (docs/MAP_M2D_PLAN.md §1.3): what it is, and the cameras near it. */
export function PlacePopup({ name, sub, lat, lon, cameras, onOpen }: {
  name: string; sub: string; lat: number; lon: number; cameras: MapCamera[]; onOpen: (id: number) => void
}) {
  const { near, nearest } = nearestCameras(cameras, lat, lon)
  const photos = useCameraPhotos(near.map((n) => n.item.id), 160)
  return (
    <div className="w-80 text-sm">
      <div className="flex items-start gap-2">
        <Navigation className="mt-0.5 size-4 shrink-0 text-violet-300" />
        <div className="min-w-0">
          <div className="font-semibold">{name}</div>
          <div className="text-xs text-white/55">{sub}</div>
        </div>
      </div>
      <div className="mb-1.5 mt-2.5 text-[10.5px] font-semibold uppercase tracking-[0.08em] text-sky-200/70">
        {near.length ? `Cameras within 2 km (${near.length}${near.length === 10 ? "+" : ""})` : "No cameras within 2 km"}
      </div>
      {near.length ? (
        <ul className="max-h-64 space-y-1 overflow-y-auto pr-1">
          {near.map(({ item: c, m }) => {
            const photo = photos.get(c.id)
            return (
              <li key={c.id}>
                <button type="button" onClick={() => onOpen(c.id)} className="flex w-full items-center gap-2 rounded-lg p-1 text-left transition-colors hover:bg-white/10">
                  <span className="relative grid h-8 w-14 shrink-0 place-items-center overflow-hidden rounded bg-black/60">
                    {photo ? <img src={photo.url} alt="" className="h-full w-full object-cover" loading="lazy" /> : <ImageOff className="size-3 text-white/40" />}
                    <span className="absolute left-0.5 top-0.5 size-2 rounded-full ring-1 ring-black/40" style={{ background: STATE_DOT[c.state].color }} />
                  </span>
                  <span className="min-w-0 flex-1 truncate font-mono text-[11.5px]" title={c.name}>{c.name}</span>
                  <span className="shrink-0 text-[11px] tabular-nums text-white/55">{formatDistance(m)}</span>
                </button>
              </li>
            )
          })}
        </ul>
      ) : nearest ? (
        <button type="button" onClick={() => onOpen(nearest.item.id)} className="flex w-full items-center gap-2 rounded-lg p-1 text-left text-xs hover:bg-white/10">
          <span className="text-white/55">Nearest:</span>
          <span className="min-w-0 flex-1 truncate font-mono">{nearest.item.name}</span>
          <span className="shrink-0 tabular-nums text-white/55">{formatDistance(nearest.m)}</span>
          <ChevronRight className="size-3.5 shrink-0 text-white/40" />
        </button>
      ) : null}
    </div>
  )
}

/** Right-click anywhere (docs/MAP_M2B_PLAN.md §3.2): the 5 nearest cameras within 5 km of that spot. */
export function NearestPopup({ lat, lon, cameras, onOpen, onPlay, onCopy }: {
  lat: number; lon: number; cameras: MapCamera[]
  onOpen: (id: number) => void
  onPlay?: (ids: number[]) => void
  onCopy: (text: string) => void
}) {
  const { near, nearest } = nearestCameras(cameras, lat, lon, 5000, 5)
  const photos = useCameraPhotos(near.map((n) => n.item.id), 160)
  const point = `${lat.toFixed(6)}, ${lon.toFixed(6)}`
  return (
    <div className="w-80 text-sm">
      <div className="flex items-start gap-2">
        <Crosshair className="mt-0.5 size-4 shrink-0 text-sky-300" />
        <div className="min-w-0 flex-1">
          <div className="font-semibold">Nearest cameras</div>
          <button type="button" onClick={() => onCopy(point)} title="Copy this point"
            className="flex items-center gap-1 font-mono text-[11px] text-white/55 hover:text-white">
            {point} <Copy className="size-3" />
          </button>
        </div>
      </div>
      <div className="mb-1.5 mt-2.5 text-[10.5px] font-semibold uppercase tracking-[0.08em] text-sky-200/70">
        {near.length ? `Within 5 km (${near.length})` : "No cameras within 5 km"}
      </div>
      {near.length ? (
        <ul className="space-y-1">
          {near.map(({ item: c, m }) => {
            const photo = photos.get(c.id)
            const deg = bearing([lon, lat], [c.lon, c.lat])
            return (
              <li key={c.id}>
                <button type="button" onClick={() => onOpen(c.id)} className="flex w-full items-center gap-2 rounded-lg p-1 text-left transition-colors hover:bg-white/10">
                  <span className="relative grid h-8 w-14 shrink-0 place-items-center overflow-hidden rounded bg-black/60">
                    {photo ? <img src={photo.url} alt="" className="h-full w-full object-cover" loading="lazy" /> : <ImageOff className="size-3 text-white/40" />}
                    <span className="absolute left-0.5 top-0.5 size-2 rounded-full ring-1 ring-black/40" style={{ background: STATE_DOT[c.state].color }} />
                  </span>
                  <span className="min-w-0 flex-1 truncate font-mono text-[11.5px]" title={c.name}>{c.name}</span>
                  <span className="flex shrink-0 items-center gap-1 text-[11px] tabular-nums text-white/55" title={`${Math.round(deg)}° ${compass(deg)}`}>
                    <ArrowUp className="size-3 text-sky-300" style={{ transform: `rotate(${deg}deg)` }} />
                    {formatDistance(m)}
                  </span>
                </button>
              </li>
            )
          })}
        </ul>
      ) : nearest ? (
        <button type="button" onClick={() => onOpen(nearest.item.id)} className="flex w-full items-center gap-2 rounded-lg p-1 text-left text-xs hover:bg-white/10">
          <span className="text-white/55">Nearest:</span>
          <span className="min-w-0 flex-1 truncate font-mono">{nearest.item.name}</span>
          <span className="shrink-0 tabular-nums text-white/55">{formatDistance(nearest.m)}</span>
          <ChevronRight className="size-3.5 shrink-0 text-white/40" />
        </button>
      ) : null}
      {onPlay && near.length > 0 && (
        <button type="button" onClick={() => onPlay(near.map((n) => n.item.id))}
          className="mt-2 flex w-full items-center justify-center gap-1.5 rounded-lg border border-sky-300/40 bg-sky-400/15 px-3 py-1.5 text-xs font-medium text-sky-100 hover:bg-sky-400/25">
          <Play className="size-3.5" /> Play {near.length === 1 ? "it" : `these ${near.length}`} on Live
        </button>
      )}
      {host().browserMenu && <div className="mt-1.5 text-center text-[10px] text-white/35">Shift + right-click: browser menu</div>}
    </div>
  )
}
