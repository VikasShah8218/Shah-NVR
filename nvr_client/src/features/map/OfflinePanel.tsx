// Offline chip + list (docs/MAP_M2B_PLAN.md §3.1): the shown cameras that are offline now, newest first.
import { ChevronRight, WifiOff } from "lucide-react"
import { useEffect, useState } from "react"
import type { MapCamera, MapNode } from "@/api/types"
import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { sinceText } from "./mapActivity"

export function OfflineChip({ cameras, since, nodeById, onPick }: {
  cameras: MapCamera[] // the offline ones among the shown cameras
  since: Record<number, string | null>
  nodeById: Map<number, MapNode>
  onPick: (c: MapCamera) => void
}) {
  const [open, setOpen] = useState(false)
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => { // "14 min" keeps counting while the list is open
    if (!open) return
    const t = setInterval(() => setNow(Date.now()), 30_000)
    return () => clearInterval(t)
  }, [open])
  if (!cameras.length) return null
  const rows = [...cameras].sort((a, b) => (since[b.id] ?? "").localeCompare(since[a.id] ?? "") || a.name.localeCompare(b.name))
  return (
    <Popover open={open} onOpenChange={(o) => { setOpen(o); if (o) setNow(Date.now()) }}>
      <PopoverTrigger asChild>
        <Button size="sm" variant="ghost" title="Cameras offline now"
          className="map-glass map-glass-hover h-9 rounded-[12px] !border-red-400/45 text-red-200 hover:bg-white/10 hover:text-red-100">
          <span className="relative flex size-2.5">
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-red-400 opacity-60" />
            <span className="relative inline-flex size-2.5 rounded-full bg-red-500" />
          </span>
          <span className="tabular-nums">{cameras.length}</span> offline
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="map-glass w-[22rem] border-white/15 bg-transparent p-2 text-white">
        <div className="flex items-center gap-2 px-1.5 pb-2 pt-0.5 text-[10.5px] font-semibold uppercase tracking-[0.08em] text-red-200/80">
          <WifiOff className="size-3.5" /> Offline now ({cameras.length})
        </div>
        <ul className="max-h-80 space-y-0.5 overflow-y-auto pr-1">
          {rows.map((c) => {
            const node = c.node_id != null ? nodeById.get(c.node_id) : undefined
            return (
              <li key={c.id}>
                <button type="button" onClick={() => { setOpen(false); onPick(c) }}
                  className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left transition-colors hover:bg-white/10">
                  <span className="size-2 shrink-0 rounded-full bg-red-500" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-mono text-[11.5px]" title={c.name}>{c.name}</span>
                    {node && <span className="block truncate text-[10.5px] text-white/45" title={node.path}>{node.path}</span>}
                  </span>
                  <span className="shrink-0 text-[11px] tabular-nums text-white/55">{sinceText(since[c.id], now)}</span>
                  <ChevronRight className="size-3.5 shrink-0 text-white/35" />
                </button>
              </li>
            )
          })}
        </ul>
      </PopoverContent>
    </Popover>
  )
}
