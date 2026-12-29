import { ChevronRight, Grid2x2, ImageOff } from "lucide-react"
import type { MapCamera, MapNode } from "@/api/types"
import { cameraType } from "./mapFilter"
import { useCameraPhotos } from "./mapPhotos"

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
