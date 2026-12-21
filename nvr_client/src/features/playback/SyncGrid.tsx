import { ChevronLeft, ChevronRight, FastForward, LayoutGrid, Maximize, Pause, Play, Rewind, SkipBack, SkipForward, TriangleAlert, Volume2, VolumeX } from "lucide-react"
import { type KeyboardEvent, useCallback, useMemo, useRef, useState } from "react"
import { Button } from "@/components/ui/button"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { fmtDateTime } from "@/lib/time"
import { cn } from "@/lib/utils"
import { arrange, heavyWarning, LAYOUT_TITLES, LAYOUTS, type LayoutId, type Range } from "./syncClock"
import { KeyframesBadge } from "./KeyframesBadge"
import { SnapshotButton } from "./SnapshotButton"
import { SyncTile, type SyncTileHandle } from "./SyncTile"
import { RATES } from "./transport"
import type { SyncPlayback } from "./useSyncPlayback"

export interface SyncCamera {
  id: number
  name: string
  ranges: Range[] | null // null = timeline not loaded yet
  hevc: boolean
  srcFor: (from: Date) => string
  /** keyframes only, the whole day (above 4x, playhead dragging) */
  trickSrcFor: () => string
  audioSrcFor: ((from: Date) => string) | null
}

/**
 * 2–6 cameras played in sync (docs/SYNC_PLAYBACK_PLAN.md §4): the layout (auto or picked), focus ★ (click),
 * enlarge (double-click, Esc back), drag a tile onto another to swap, one control bar, the heavy-load warning.
 */
export function SyncGrid({ cameras, order, focus, layout, sync, started, onFocus, onSwap, onLayout }: {
  cameras: SyncCamera[]
  order: number[]
  focus: number | null
  layout: LayoutId
  sync: SyncPlayback
  started: boolean
  onFocus: (cameraId: number) => void
  onSwap: (a: number, b: number) => void
  onLayout: (layout: LayoutId) => void
}) {
  const [enlarged, setEnlarged] = useState<number | null>(null)
  const [muted, setMuted] = useState(true)
  const [dragFrom, setDragFrom] = useState<number | null>(null)
  const wrapRef = useRef<HTMLDivElement>(null)
  const tiles = useRef(new Map<number, SyncTileHandle>())
  const byId = useMemo(() => new Map(cameras.map((c) => [c.id, c])), [cameras])
  const shownOrder = order.filter((id) => byId.has(id))
  const big = enlarged != null && shownOrder.includes(enlarged) ? enlarged : null
  const a = arrange(big != null ? [big] : shownOrder, big ?? focus, big != null ? "1" : layout)
  const visible = new Set(a.cells.map((c) => c.cameraId))

  const sizes = shownOrder
    .filter((id) => visible.has(id))
    .map((id) => ({ name: byId.get(id)!.name, width: sync.reports.get(id)?.width ?? 0, height: sync.reports.get(id)?.height ?? 0 }))
    .filter((s) => s.width > 0)
  const heavy = heavyWarning(sizes)

  const stepFrame = useCallback(async (frames: number) => {
    sync.pause()
    sync.exactFrames() // 8x / 16x: the full playlist for exact frames (keyframes only otherwise)
    const tile = focus != null ? tiles.current.get(focus) : undefined
    const wall = tile ? await tile.stepFrame(frames) : null
    if (wall != null) sync.seek(wall) // the others align to the focused camera's frame
  }, [focus, sync])

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).closest("input, textarea, select, [role=combobox]")) return
    // Space / Enter on a focused button already clicks it: toggling here too made the play button toggle twice
    if ((e.key === " " || e.key === "Enter") && (e.target as HTMLElement).closest("button")) return
    if (e.key === " " || e.key === "k") sync.toggle()
    else if (e.key === ",") void stepFrame(-1)
    else if (e.key === ".") void stepFrame(1)
    else if (e.key === "ArrowLeft") sync.seekBy(-10)
    else if (e.key === "ArrowRight") sync.seekBy(10)
    else if (e.key === "Escape" && big != null) setEnlarged(null)
    else return
    e.preventDefault()
  }

  const disabled = !started
  const snapId = big ?? focus // the camera on screen when enlarged, else the ★ one
  const takeSnapshot = async () =>
    (snapId != null && await tiles.current.get(snapId)?.snapshot()) || { ok: false as const, reason: "Select a camera first" }
  return (
    <div ref={wrapRef} tabIndex={0} onKeyDown={onKeyDown} className="overflow-hidden rounded-lg border bg-video outline-none focus-visible:ring-2 focus-visible:ring-ring">
      <div className="relative mx-auto w-full" style={{ maxWidth: `calc(60vh * ${a.aspect})` }}>
        <div className="grid w-full gap-1 p-1" data-testid="sync-grid"
          style={{ gridTemplateColumns: a.columns, gridTemplateRows: a.rows, aspectRatio: String(a.aspect) }}>
          {shownOrder.map((id) => {
            const cam = byId.get(id)!
            const cell = a.cells.find((c) => c.cameraId === id)
            return (
              <SyncTile
                key={id}
                ref={(h) => { if (h) tiles.current.set(id, h); else tiles.current.delete(id) }}
                cameraId={id}
                name={cam.name}
                srcFor={cam.srcFor}
                trickSrcFor={cam.trickSrcFor}
                trick={sync.trick}
                audioSrcFor={id === focus && !muted ? cam.audioSrcFor : null}
                ranges={cam.ranges}
                hevc={cam.hevc}
                getT={sync.getT}
                playing={sync.playing && started}
                speed={sync.speed}
                visible={started && cell != null}
                focused={id === focus}
                big={cell?.big ?? false}
                onReport={sync.report}
                className={cell ? undefined : "hidden"}
                onClick={() => onFocus(id)}
                onDoubleClick={() => setEnlarged(big == null ? id : null)}
                dragProps={{
                  style: cell ? { gridColumn: `${cell.col} / span ${cell.colSpan}`, gridRow: `${cell.row} / span ${cell.rowSpan}` } : undefined,
                  draggable: big == null,
                  title: "Click: focus (audio, events, export) · double-click: enlarge · drag onto another camera: swap",
                  onDragStart: () => setDragFrom(id),
                  onDragEnd: () => setDragFrom(null),
                  onDragOver: (e) => { if (dragFrom != null && dragFrom !== id) e.preventDefault() },
                  onDrop: (e) => { e.preventDefault(); if (dragFrom != null && dragFrom !== id) onSwap(dragFrom, id); setDragFrom(null) },
                }}
              />
            )
          })}
        </div>
        {!started && (
          <div className="absolute inset-0 grid place-items-center text-sm text-muted-foreground">Click on the timeline to start playback</div>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-1 border-t bg-card/60 px-2 py-2 sm:gap-1.5 sm:px-3">
        <Button variant="ghost" size="icon" className="size-10 sm:size-8" onClick={() => sync.seekBy(-60)} title="Back 1 min" disabled={disabled}><SkipBack className="size-4" /></Button>
        <Button variant="ghost" size="icon" className="size-10 sm:size-8" onClick={() => sync.seekBy(-10)} title="Back 10 s (←)" disabled={disabled}><Rewind className="size-4" /></Button>
        <Button variant="ghost" size="icon" className="size-10 sm:size-8" onClick={() => void stepFrame(-1)} title="Previous frame of ★ ( , )" disabled={disabled}><ChevronLeft className="size-4" /></Button>
        <Button size="icon" className="size-11 rounded-full sm:size-9" onClick={sync.toggle} disabled={disabled} aria-label={sync.playing ? "Pause all" : "Play all"}>
          {sync.playing ? <Pause className="size-4" /> : <Play className="size-4" />}
        </Button>
        <Button variant="ghost" size="icon" className="size-10 sm:size-8" onClick={() => void stepFrame(1)} title="Next frame of ★ ( . )" disabled={disabled}><ChevronRight className="size-4" /></Button>
        <Button variant="ghost" size="icon" className="size-10 sm:size-8" onClick={() => sync.seekBy(10)} title="Forward 10 s (→)" disabled={disabled}><FastForward className="size-4" /></Button>
        <Button variant="ghost" size="icon" className="size-10 sm:size-8" onClick={() => sync.seekBy(60)} title="Forward 1 min" disabled={disabled}><SkipForward className="size-4" /></Button>
        <span className="order-last w-full px-1 pt-1 text-xs tabular-nums text-muted-foreground sm:order-none sm:ml-2 sm:w-auto sm:pt-0 sm:text-sm" data-testid="sync-clock" data-t={started ? sync.displayT ?? undefined : undefined}>
          {started && sync.displayT != null ? fmtDateTime(new Date(sync.displayT)) : "—"}
          {sync.waitingFor && <span className="ml-2 text-warning">Waiting for {sync.waitingFor}…</span>}
          {sync.ended && !sync.playing && <span className="ml-2 text-muted-foreground">End of recording</span>}
        </span>
        <div className="ml-auto flex items-center gap-1 sm:gap-2">
          <Select value={layout} onValueChange={(v) => { setEnlarged(null); onLayout(v as LayoutId) }}>
            <SelectTrigger size="sm" className="w-40" aria-label="Layout" title="Layout"><LayoutGrid className="size-3.5" /><SelectValue /></SelectTrigger>
            <SelectContent>
              {LAYOUTS.map((l) => <SelectItem key={l} value={l}>{LAYOUT_TITLES[l]}</SelectItem>)}
            </SelectContent>
          </Select>
          <Button variant="ghost" size="icon" className="size-10 sm:size-8" disabled={focus == null || !byId.get(focus)?.audioSrcFor}
            title={muted ? "Listen to the ★ camera's recorded audio" : "Mute"} onClick={() => setMuted((m) => !m)}>
            {muted ? <VolumeX className="size-4" /> : <Volume2 className="size-4" />}
          </Button>
          {started && sync.trick && <KeyframesBadge />}
          <Select value={String(sync.speed)} onValueChange={(v) => sync.setSpeed(Number(v))}>
            <SelectTrigger size="sm" className="w-20" aria-label="Speed"><SelectValue /></SelectTrigger>
            <SelectContent>{RATES.map((r) => <SelectItem key={r} value={String(r)}>{r}×</SelectItem>)}</SelectContent>
          </Select>
          <SnapshotButton camera={snapId != null ? byId.get(snapId)?.name : undefined} take={takeSnapshot} disabled={disabled} />
          <Button variant="ghost" size="icon" className="size-10 sm:size-8" onClick={() => wrapRef.current?.requestFullscreen?.()} title="Fullscreen"><Maximize className="size-4" /></Button>
        </div>
      </div>
      {heavy && (
        <div className={cn("flex items-center gap-2 border-t px-3 py-1.5 text-xs text-warning")} data-testid="sync-heavy">
          <TriangleAlert className="size-3.5 shrink-0" /> {heavy}
        </div>
      )}
      {big != null && <div className="border-t px-3 py-1 text-xs text-muted-foreground">One camera enlarged · double-click or Esc to go back to the grid</div>}
    </div>
  )
}
