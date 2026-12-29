// Filter bar (docs/MAP_M2_PLAN.md §2.1): one cascading dropdown per non-geo level + search.
import { Camera, Globe2, Link2, Loader2, MapPin, Navigation, Search, TowerControl, X } from "lucide-react"
import { useMemo, useRef, useState } from "react"
import { useMapPlaces } from "@/api/queries"
import type { MapFeatures } from "@/api/types"
import { useDebounced } from "@/lib/usePaged"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { cn } from "@/lib/utils"
import { chainOf, choose, countsByPlace, deepest, filterLevels, type Hit, optionsFor, search } from "./mapFilter"

const ALL = "all"

export function MapFilterBar({
  data, placeId, onPlace, onHit, places, placesOnline, near, onCopyLink,
}: {
  /** copy a link to this view (filter, camera, 2D / 3D, base style) */
  onCopyLink?: () => void
  data: MapFeatures
  placeId: number | null
  onPlace: (id: number | null) => void
  onHit: (hit: Hit) => void
  /** place-search entries installed on central (0 = no town / village search) */
  places: number
  placesOnline: boolean
  /** the map centre [lat, lon]: nearer places first */
  near: () => [number, number] | null
}) {
  const levels = useMemo(() => filterLevels(data.levels), [data.levels])
  const chain = useMemo(() => chainOf(placeId, data.places, data.levels), [placeId, data.places, data.levels])
  const counts = useMemo(() => countsByPlace(data.nodes, data.cameras), [data.nodes, data.cameras])
  const levelName = (id: number) => data.levels.find((l) => l.id === id)?.name ?? ""
  const [q, setQ] = useState("")
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(0)
  const local = useMemo(() => search(q, data.cameras, data.nodes, data.places, levelName),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- levelName follows data.levels
    [q, data])
  // towns, villages, landmarks from central's place list (MAP_M2D_PLAN §1.3), after our own names
  const term = useDebounced(q.trim(), 250)
  const [online, setOnline] = useState(false)
  const [centre, setCentre] = useState<[number, number] | null>(null)
  const geo = useMapPlaces(term, centre, false, places > 0 && open)
  const web = useMapPlaces(term, null, true, placesOnline && online && open)
  const geoHits = useMemo((): Hit[] => {
    const seen = new Set<string>()
    return [...(geo.data?.items ?? []), ...(online ? web.data?.items ?? [] : [])].filter((p) => {
      const key = `${p.name.toLowerCase()}|${p.lat.toFixed(3)}|${p.lon.toFixed(3)}`
      return !seen.has(key) && seen.add(key)
    }).map((p) => ({ kind: "geo", id: p.id, label: p.name, sub: [p.kind_label, p.sub].filter(Boolean).join(" · "),
      lat: p.lat, lon: p.lon, code: p.kind, online: p.source === "online" }))
  }, [geo.data, web.data, online])
  const hits = useMemo(() => [...local.slice(0, 7), ...geoHits.slice(0, 8)], [local, geoHits])
  const firstGeo = local.slice(0, 7).length
  const busy = (geo.isFetching || (online && web.isFetching)) && term.length >= 2
  const box = useRef<HTMLInputElement>(null)

  const pick = (h: Hit) => {
    onHit(h)
    setQ("")
    setOnline(false)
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
          onChange={(e) => { setQ(e.target.value); setOpen(true); setActive(0); setOnline(false) }}
          onFocus={() => { setOpen(true); setCentre(near()) }}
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
            {hits.map((h, i) => (
              <div key={`${h.kind}-${h.id}`}>
              {i === firstGeo && (
                <div className="mt-1 flex items-center gap-1.5 border-t border-white/10 px-2.5 pb-0.5 pt-1.5 text-[10px] font-semibold uppercase tracking-[0.08em] text-white/40">
                  Places {busy && <Loader2 className="size-3 animate-spin" />}
                </div>
              )}
              <button
                type="button"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => pick(h)}
                onMouseEnter={() => setActive(i)}
                className={cn("flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors", i === active && "bg-white/12")}
              >
                {h.kind === "camera" ? <Camera className="size-3.5 shrink-0 text-sky-400" />
                  : h.kind === "node" ? <TowerControl className="size-3.5 shrink-0 text-amber-400" />
                    : h.kind === "geo" ? (h.online ? <Globe2 className="size-3.5 shrink-0 text-violet-300" /> : <Navigation className="size-3.5 shrink-0 text-violet-300" />)
                      : <MapPin className="size-3.5 shrink-0 text-emerald-400" />}
                <span className={cn("truncate", h.kind === "camera" && "font-mono")}>{h.label}</span>
                <span className="ml-auto max-w-[50%] shrink-0 truncate text-white/50">{h.sub}</span>
              </button>
              </div>
            ))}
            {!hits.length && (
              <div className="flex items-center gap-2 px-3 py-2 text-xs text-white/55">
                {busy ? <><Loader2 className="size-3.5 animate-spin" /> Searching places…</> : "Nothing found"}
              </div>
            )}
            {placesOnline && !online && term.length >= 2 && geoHits.length < 3 && (
              <button type="button" onMouseDown={(e) => e.preventDefault()} onClick={() => setOnline(true)}
                className="mt-1 flex w-full items-center gap-2 rounded-lg border-t border-white/10 px-2.5 py-1.5 text-left text-xs text-violet-200 hover:bg-white/10">
                <Globe2 className="size-3.5" /> Search online for “{term}”
              </button>
            )}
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
      {onCopyLink && (
        <button type="button" title="Copy a link to this view" onClick={onCopyLink} className="rounded-lg p-1.5 text-white/60 transition-colors hover:bg-white/10 hover:text-white">
          <Link2 className="size-4" />
        </button>
      )}
    </div>
  )
}
