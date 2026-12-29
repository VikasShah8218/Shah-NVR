// Filter bar (docs/MAP_M2_PLAN.md §2.1): one cascading dropdown per non-geo level + search.
import { Camera, MapPin, Search, TowerControl, X } from "lucide-react"
import { useMemo, useRef, useState } from "react"
import type { MapFeatures } from "@/api/types"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { cn } from "@/lib/utils"
import { chainOf, choose, countsByPlace, deepest, filterLevels, type Hit, optionsFor, search } from "./mapFilter"

const ALL = "all"

export function MapFilterBar({
  data, placeId, onPlace, onHit,
}: {
  data: MapFeatures
  placeId: number | null
  onPlace: (id: number | null) => void
  onHit: (hit: Hit) => void
}) {
  const levels = useMemo(() => filterLevels(data.levels), [data.levels])
  const chain = useMemo(() => chainOf(placeId, data.places, data.levels), [placeId, data.places, data.levels])
  const counts = useMemo(() => countsByPlace(data.nodes, data.cameras), [data.nodes, data.cameras])
  const levelName = (id: number) => data.levels.find((l) => l.id === id)?.name ?? ""
  const [q, setQ] = useState("")
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(0)
  const hits = useMemo(() => search(q, data.cameras, data.nodes, data.places, levelName),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- levelName follows data.levels
    [q, data])
  const box = useRef<HTMLInputElement>(null)

  const pick = (h: Hit) => {
    onHit(h)
    setQ("")
    setOpen(false)
    box.current?.blur()
  }

  if (!levels.length && !data.cameras.length) return null
  return (
    <div className="map-glass pointer-events-auto inline-flex max-w-full flex-wrap items-center gap-1.5 p-1.5">
      {/* search */}
      <div className="relative">
        <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-sky-200/70" />
        <Input
          ref={box}
          value={q}
          placeholder="Search camera, pole, place…"
          className="map-glass-field h-8 w-64 rounded-[10px] pl-8 text-xs"
          onChange={(e) => { setQ(e.target.value); setOpen(true); setActive(0) }}
          onFocus={() => setOpen(true)}
          onBlur={() => setTimeout(() => setOpen(false), 150)}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(a + 1, hits.length - 1)) }
            if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)) }
            if (e.key === "Enter" && hits[active]) pick(hits[active])
            if (e.key === "Escape") { setQ(""); box.current?.blur() }
          }}
        />
        {open && q.trim().length >= 2 && (
          <div className="map-glass map-glass-nested absolute left-0 top-10 z-30 w-96 overflow-hidden p-1">
            {hits.length ? hits.map((h, i) => (
              <button
                key={`${h.kind}-${h.id}`}
                type="button"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => pick(h)}
                onMouseEnter={() => setActive(i)}
                className={cn("flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors", i === active && "bg-white/12")}
              >
                {h.kind === "camera" ? <Camera className="size-3.5 shrink-0 text-sky-400" />
                  : h.kind === "node" ? <TowerControl className="size-3.5 shrink-0 text-amber-400" />
                    : <MapPin className="size-3.5 shrink-0 text-emerald-400" />}
                <span className={cn("truncate", h.kind === "camera" && "font-mono")}>{h.label}</span>
                <span className="ml-auto max-w-[45%] shrink-0 truncate text-white/50">{h.sub}</span>
              </button>
            )) : <div className="px-3 py-2 text-xs text-white/55">Nothing found</div>}
          </div>
        )}
      </div>

      {/* cascading filter */}
      {levels.map((lv, i) => {
        const options = optionsFor(i, chain, data.places, data.levels)
        if (!options.length && chain[i] == null) return null
        return (
          <Select key={lv.id} value={chain[i] != null ? String(chain[i]) : ALL}
            onValueChange={(v) => onPlace(deepest(choose(chain, i, v === ALL ? null : Number(v))))}>
            <SelectTrigger size="sm" className={cn("map-glass-field h-8 max-w-48 rounded-[10px] text-xs", chain[i] != null && "!border-sky-300/60 text-sky-200")}>
              {/* the name only: the counts belong to the list */}
              <SelectValue placeholder={lv.name}>{chain[i] != null ? data.places.find((p) => p.id === chain[i])?.name : undefined}</SelectValue>
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>All {lv.name.toLowerCase()}s</SelectItem>
              {options.map((p) => {
                const n = counts.get(p.id)
                return (
                  <SelectItem key={p.id} value={String(p.id)}>
                    {p.name}
                    <span className="ml-2 text-muted-foreground">{n ? `${n.poles} poles · ${n.cameras} cams` : ""}</span>
                  </SelectItem>
                )
              })}
            </SelectContent>
          </Select>
        )
      })}
      {placeId != null && (
        <button type="button" title="Clear filter" onClick={() => onPlace(null)} className="rounded-lg p-1.5 text-white/60 transition-colors hover:bg-white/10 hover:text-white">
          <X className="size-4" />
        </button>
      )}
    </div>
  )
}
