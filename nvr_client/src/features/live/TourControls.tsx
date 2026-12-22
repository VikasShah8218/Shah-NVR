import { AlertTriangle, ChevronLeft, ChevronRight, Pause, Play, Repeat, Settings2, Square, X } from "lucide-react"
import { useMemo, useState } from "react"
import { useCamerasByIds } from "@/api/queries"
import { CameraPicker } from "@/components/CameraPicker"
import { GroupPicker } from "@/components/GroupPicker"
import { LocationPicker } from "@/components/LocationPicker"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Switch } from "@/components/ui/switch"
import { cn } from "@/lib/utils"
import {
  formatLeft, SOURCE_LABEL, TOUR_MAX_LIST, TOUR_MAX_SECONDS, TOUR_MIN_SECONDS, TOUR_PRESETS, tourLabel, type TourSettings, type TourSource, validateTour,
} from "./tour"
import type { Tour } from "./useTour"


const presetLabel = (s: number) => (s < 60 ? `${s} s` : `${s / 60} min`)

/**
 * Live toolbar tour controls (docs/CUSTOM_GRID_PLAN.md Phase 2): "▶ Tour" + ⚙ settings; while running
 * "Tour · page 3 / 7 · 42 s" with ⏸ / ▶, ‹ ›, ⏹.
 */
export function TourControls({ tour, lastSettings, compact, hasLocations, onStart }: {
  tour: Tour
  /** settings shown when the user opens ⚙ (the last ones used) */
  lastSettings: TourSettings
  compact?: boolean
  hasLocations: boolean
  onStart: (s: TourSettings) => void
}) {
  const [open, setOpen] = useState(false)
  const settingsButton = (
    <PopoverTrigger asChild>
      {tour.running ? (
        <Button variant="ghost" size="icon-sm" title="Tour settings" aria-label="Tour settings"><Settings2 /></Button>
      ) : (
        <Button variant="outline" size="sm" title="Camera tour: show the next cameras every few seconds, in a loop" data-testid="tour-open">
          <Repeat className="size-4" /> {!compact && "Tour"}
        </Button>
      )}
    </PopoverTrigger>
  )
  const popover = (
    <Popover open={open} onOpenChange={setOpen}>
      {settingsButton}
      <PopoverContent align="start" className="w-80">
        {open && (
          <TourForm initial={tour.settings ?? lastSettings} running={tour.running} hasLocations={hasLocations}
            onStart={(s) => { setOpen(false); onStart(s) }} />
        )}
      </PopoverContent>
    </Popover>
  )
  if (!tour.running) return popover

  const pausedText = tour.paused === "manual" ? "paused" : tour.paused === "use" ? "paused while in use" : formatLeft(tour.secondsLeft)
  return (
    <div className="flex items-center gap-0.5 rounded-lg border border-primary/40 bg-primary/10 px-0.5" data-testid="tour-bar"
      title={`Tour of ${tourLabel(tour.settings)}: the grid shows the next cameras every ${presetLabel(tour.settings!.seconds)}`}>
      {tour.paused === "manual" ? (
        <Button variant="ghost" size="icon-sm" aria-label="Resume the tour" title="Resume" onClick={tour.resume}><Play /></Button>
      ) : (
        <Button variant="ghost" size="icon-sm" aria-label="Pause the tour" title="Pause" onClick={tour.pause}><Pause /></Button>
      )}
      <Button variant="ghost" size="icon-sm" aria-label="Previous tour page" title="Previous cameras" onClick={tour.prev}><ChevronLeft /></Button>
      <span className="min-w-[7.5rem] text-center text-xs tabular-nums" data-testid="tour-status">
        {!compact && <span className="font-medium text-primary">Tour · </span>}
        {tour.pages ? `${tour.page} / ${tour.pages}` : "…"} · <span className={cn(tour.paused && "text-muted-foreground")}>{pausedText}</span>
      </span>
      <Button variant="ghost" size="icon-sm" aria-label="Next tour page" title="Next cameras now" onClick={tour.next}><ChevronRight /></Button>
      {tour.error && <span title={tour.error} role="img" aria-label={tour.error}><AlertTriangle className="mx-1 size-4 text-warning" /></span>}
      {popover}
      <Button variant="ghost" size="icon-sm" aria-label="Stop the tour" title="Stop the tour" onClick={tour.stop} data-testid="tour-stop"><Square /></Button>
    </div>
  )
}

function TourForm({ initial, running, hasLocations, onStart }: {
  initial: TourSettings
  running: boolean
  hasLocations: boolean
  onStart: (s: TourSettings) => void
}) {
  const [s, setS] = useState<TourSettings>(initial)
  const custom = !TOUR_PRESETS.includes(s.seconds)
  const error = validateTour(s)
  const change = (next: Partial<TourSettings>) => setS((v) => ({ ...v, ...next }))
  const ids = useMemo(() => s.ids ?? [], [s.ids])
  const known = useCamerasByIds(s.source === "list" ? ids : [])
  const names = useMemo(() => new Map((known.data ?? []).map((c) => [c.id, c.name])), [known.data])

  return (
    <div className="grid gap-3 text-sm">
      <div className="font-medium">Camera tour</div>
      <div className="space-y-1.5">
        <Label>Cameras</Label>
        <Select value={s.source} onValueChange={(v) => change({ source: v as TourSource, name: undefined })}>
          <SelectTrigger size="sm" className="w-full" data-testid="tour-source"><SelectValue /></SelectTrigger>
          <SelectContent>
            {(Object.keys(SOURCE_LABEL) as TourSource[]).filter((k) => k !== "location" || hasLocations).map((k) => (
              <SelectItem key={k} value={k}>{SOURCE_LABEL[k]}</SelectItem>
            ))}
          </SelectContent>
        </Select>
        {s.source === "group" && (
          <GroupPicker value={s.groupId ?? null} placeholder="Pick a group (with its sub-groups)"
            onChange={(id, g) => change({ groupId: id, name: g?.name })} />
        )}
        {s.source === "location" && (
          <LocationPicker value={s.locationId ?? null} placeholder="Pick a location (with everything below)"
            onChange={(id, n) => change({ locationId: id, name: n?.name })} />
        )}
        {s.source === "list" && (
          <div className="space-y-1.5">
            <div className="flex max-h-32 flex-wrap gap-1 overflow-y-auto">
              {ids.map((id, i) => (
                <span key={id} className="flex items-center gap-1 rounded border bg-accent/40 py-0.5 pr-0.5 pl-1.5 text-xs">
                  <span className="text-muted-foreground tabular-nums">{i + 1}.</span>
                  <span className="max-w-28 truncate">{names.get(id) ?? `#${id}`}</span>
                  <button type="button" className="rounded p-0.5 hover:bg-accent" aria-label={`Remove ${names.get(id) ?? id}`}
                    onClick={() => change({ ids: ids.filter((x) => x !== id) })}><X className="size-3" /></button>
                </span>
              ))}
            </div>
            {ids.length < TOUR_MAX_LIST && (
              <CameraPicker value={null} selected={(id) => ids.includes(id)}
                trigger={<Button variant="outline" size="sm" data-testid="tour-add-camera">+ Add camera</Button>}
                onChange={(c) => {
                  if (ids.includes(c.id)) return
                  change({ ids: [...ids, c.id] })
                }} />
            )}
            <p className="text-[11px] text-muted-foreground">Shown in this order.</p>
          </div>
        )}
      </div>

      <div className="space-y-1.5">
        <Label>Time per page</Label>
        <div className="flex gap-2">
          <Select value={custom ? "custom" : String(s.seconds)}
            onValueChange={(v) => change({ seconds: v === "custom" ? (custom ? s.seconds : 45) : Number(v) })}>
            <SelectTrigger size="sm" className="flex-1" data-testid="tour-seconds"><SelectValue /></SelectTrigger>
            <SelectContent>
              {TOUR_PRESETS.map((p) => <SelectItem key={p} value={String(p)}>{presetLabel(p)}</SelectItem>)}
              <SelectItem value="custom">Other…</SelectItem>
            </SelectContent>
          </Select>
          {custom && (
            <div className="flex items-center gap-1">
              <Input type="number" className="h-8 w-20" min={TOUR_MIN_SECONDS} max={TOUR_MAX_SECONDS} value={s.seconds}
                aria-label="Seconds per page" onChange={(e) => change({ seconds: Math.round(Number(e.target.value)) })} />
              <span className="text-xs text-muted-foreground">s</span>
            </div>
          )}
        </div>
      </div>

      <label className="flex items-center justify-between gap-3">
        <span>Skip offline cameras</span>
        <Switch checked={s.skipOffline} onCheckedChange={(v) => change({ skipOffline: v })} />
      </label>
      <label className="flex items-center justify-between gap-3">
        <span>
          Pause while I use the grid
          <span className="block text-[11px] text-muted-foreground">Goes on by itself after one quiet interval</span>
        </span>
        <Switch checked={s.pauseOnUse} onCheckedChange={(v) => change({ pauseOnUse: v })} />
      </label>

      {error && <p className="text-xs text-danger" role="alert">{error}</p>}
      <Button size="sm" disabled={!!error} onClick={() => onStart(s)} data-testid="tour-start">
        <Play className="size-4" /> {running ? "Restart the tour" : "Start the tour"}
      </Button>
    </div>
  )
}
