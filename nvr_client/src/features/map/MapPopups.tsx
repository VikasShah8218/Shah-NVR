import { History, Info } from "lucide-react"
import type { NavigateFunction } from "react-router"
import type { MapCamera, MapNode } from "@/api/types"

const STATE_DOT: Record<MapCamera["state"], { color: string; label: string }> = {
  online: { color: "#4fbf87", label: "Online" },
  offline: { color: "#e5534b", label: "Offline" },
  disabled: { color: "#7b8494", label: "Disabled" },
}

/** The cameras of one point (a pole) or of a cluster that cannot split further. */
export function CameraListPopup({ cameras, title, onNavigate }: { cameras: MapCamera[]; title?: string; onNavigate: NavigateFunction }) {
  const sorted = [...cameras].sort((a, b) => a.name.localeCompare(b.name))
  const offline = cameras.filter((c) => c.state === "offline").length
  return (
    <div className="w-72 text-sm">
      <div className="mb-2 flex items-baseline justify-between gap-2">
        <div className="truncate font-semibold">{title ?? `${cameras.length} cameras`}</div>
        <div className="shrink-0 text-xs text-muted-foreground">
          {cameras.length} camera{cameras.length === 1 ? "" : "s"}{offline ? ` · ${offline} offline` : ""}
        </div>
      </div>
      <CameraRows cameras={sorted} onNavigate={onNavigate} />
    </div>
  )
}

export function NodePopup({ node, cameras, onNavigate }: { node: MapNode; cameras: MapCamera[]; onNavigate: NavigateFunction }) {
  return (
    <div className="w-72 text-sm">
      <div className="font-semibold">{node.name}{node.code && node.code !== node.name ? ` (${node.code})` : ""}</div>
      <div className="mb-1 text-xs text-muted-foreground">{node.path}</div>
      <div className="mb-2 font-mono text-[11px] text-muted-foreground">{node.lat.toFixed(6)}, {node.lon.toFixed(6)}</div>
      {cameras.length ? (
        <CameraRows cameras={[...cameras].sort((a, b) => a.name.localeCompare(b.name))} onNavigate={onNavigate} />
      ) : (
        <div className="text-xs text-muted-foreground">No cameras you can see on this location.</div>
      )}
    </div>
  )
}

function CameraRows({ cameras, onNavigate }: { cameras: MapCamera[]; onNavigate: NavigateFunction }) {
  return (
    <ul className="max-h-64 space-y-0.5 overflow-y-auto pr-1">
      {cameras.map((c) => (
        <li key={c.id} className="flex items-center gap-2 rounded-md px-1.5 py-1 hover:bg-accent/60">
          <span className="inline-block size-2 shrink-0 rounded-full" style={{ background: STATE_DOT[c.state].color }} title={STATE_DOT[c.state].label} />
          <span className="min-w-0 flex-1 truncate font-mono text-xs" title={c.name}>{c.name}</span>
          <button type="button" title="Camera details" className="rounded p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
            onClick={() => onNavigate(`/cameras/${c.id}`)}>
            <Info className="size-3.5" />
          </button>
          <button type="button" title="Recordings" className="rounded p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
            onClick={() => onNavigate(`/playback?camera=${c.id}`)}>
            <History className="size-3.5" />
          </button>
        </li>
      ))}
    </ul>
  )
}
