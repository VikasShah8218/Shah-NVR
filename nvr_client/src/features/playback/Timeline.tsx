import { format } from "date-fns"
import { useEffect, useMemo, useRef, useState } from "react"
import { createPortal } from "react-dom"
import type { Segment } from "@/api/types"
import { cn } from "@/lib/utils"
import { placeMarkers, type TimelineMarker } from "./markers"
import { THUMB_DEBOUNCE_MS } from "./thumbs"

const MIN = 60_000
/** Playhead dragging: at most one scrub position per this many ms (the player seeks keyframes meanwhile). */
const SCRUB_MS = 120

/** Tick spacing for a visible span, aiming for ~8-14 labels. */
function tickStep(spanMs: number): number {
  const steps = [MIN, 2 * MIN, 5 * MIN, 10 * MIN, 15 * MIN, 30 * MIN, 60 * MIN, 120 * MIN, 180 * MIN]
  return steps.find((s) => spanMs / s <= 14) ?? 240 * MIN
}

/** Merge touching/overlapping segments into continuous recorded ranges (ms epoch). */
export function mergeRanges(segments: Segment[], toleranceMs = 2000): [number, number][] {
  const sorted = segments
    .map((s) => [new Date(s.start_time).getTime(), new Date(s.end_time).getTime()] as [number, number])
    .sort((a, b) => a[0] - b[0])
  const out: [number, number][] = []
  for (const r of sorted) {
    const last = out[out.length - 1]
    if (last && r[0] <= last[1] + toleranceMs) last[1] = Math.max(last[1], r[1])
    else out.push([...r])
  }
  return out
}

/**
 * Recording timeline: recorded ranges vs gaps for the visible window, hour/minute ticks,
 * a playhead and a "now" marker. Click to seek, drag to pan; drag the playhead itself to scrub (when `onScrubStart` is
 * given: onScrub at most every SCRUB_MS while moving, onScrubEnd on release, no onSeek).
 */
export function Timeline({
  segments,
  viewStart,
  viewEnd,
  bounds,
  playhead,
  onSeek,
  onPan,
  markers = [],
  thumbAt,
  height = 56,
  lanes = [],
  offline = [],
  onScrubStart,
  onScrub,
  onScrubEnd,
}: {
  segments: Segment[]
  viewStart: number
  viewEnd: number
  bounds: [number, number]
  playhead: number | null
  onSeek: (t: number) => void
  onPan?: (newViewStart: number) => void
  /** Bookmarks today; motion / ONVIF events later. Clicking one seeks to its start. */
  markers?: TimelineMarker[]
  /** Hover preview: picture URL + the time it shows for a hovered time, or null (gap / unknown node). */
  thumbAt?: (t: number) => { url: string; at: number } | null
  height?: number
  /** Synchronized playback: one thin bar per camera (where it has video), under the main bar */
  lanes?: { key: string | number; label: string; color: string; ranges: [number, number][] }[]
  /** Recorded, but on a storage volume that is offline now: shown, not playable (TEST_REPORT_FIX_PLAN D, F-032) */
  offline?: { start_time: string; end_time: string }[]
  /** Playhead dragging (keyframes follow the mouse; the exact frame plays on release) */
  onScrubStart?: () => void
  onScrub?: (t: number) => void
  onScrubEnd?: (t: number) => void
}) {
  const ref = useRef<SVGSVGElement>(null)
  const drag = useRef<{ x: number; start: number; moved: boolean; scrub?: boolean } | null>(null)
  const [scrubT, setScrubT] = useState<number | null>(null)
  const [overHead, setOverHead] = useState(false)
  const scrubSent = useRef({ at: 0, timer: 0 })
  const [hover, setHover] = useState<number | null>(null)
  // Screen position of the hover (for the preview, which is drawn in a portal so the card can't clip it).
  const [anchor, setAnchor] = useState<{ x: number; top: number } | null>(null)
  // Debounced hover time for the preview picture (see thumbs.ts).
  const [settled, setSettled] = useState<number | null>(null)
  const [dragging, setDragging] = useState(false)
  useEffect(() => {
    if (hover == null || !thumbAt) return
    const id = window.setTimeout(() => setSettled(hover), THUMB_DEBOUNCE_MS)
    return () => window.clearTimeout(id)
  }, [hover, thumbAt])
  const thumb = hover != null && settled != null && !dragging ? thumbAt?.(settled) ?? null : null
  const span = viewEnd - viewStart
  const ranges = useMemo(() => mergeRanges(segments.filter((segment) => segment.origin !== "CAMERA_SD")), [segments])
  const backfillRanges = useMemo(() => mergeRanges(segments.filter((segment) => segment.origin === "CAMERA_SD")), [segments])
  const placed = useMemo(() => placeMarkers(markers, viewStart, viewEnd), [markers, viewStart, viewEnd])
  const now = Date.now()
  const barHeight = height
  const LANE = 7
  height = barHeight + (lanes.length ? lanes.length * (LANE + 2) + 2 : 0)
  const laneTop = (i: number) => barHeight + 2 + i * (LANE + 2)

  const pct = (t: number) => ((t - viewStart) / span) * 100
  const shownHead = scrubT ?? playhead
  const timeAt = (clientX: number) => {
    const rect = ref.current!.getBoundingClientRect()
    return viewStart + ((clientX - rect.left) / rect.width) * span
  }

  const step = tickStep(span)
  const ticks: number[] = []
  // Align ticks to local clock time (e.g. 00:00, 02:00 in UTC+05:30), not to UTC multiples.
  const tz = new Date(viewStart).getTimezoneOffset() * MIN
  for (let t = Math.ceil((viewStart - tz) / step) * step + tz; t <= viewEnd; t += step) ticks.push(t)

  const nearPlayhead = (clientX: number) => {
    if (!onScrubStart || playhead == null || playhead < viewStart || playhead > viewEnd || !ref.current) return false
    const rect = ref.current.getBoundingClientRect()
    return Math.abs(clientX - (rect.left + ((playhead - viewStart) / span) * rect.width)) <= 8
  }
  const sendScrub = (t: number) => {
    const s = scrubSent.current
    window.clearTimeout(s.timer)
    const wait = SCRUB_MS - (performance.now() - s.at)
    if (wait <= 0) { s.at = performance.now(); onScrub?.(t) }
    else s.timer = window.setTimeout(() => { s.at = performance.now(); onScrub?.(t) }, wait)
  }
  const onPointerDown = (e: React.PointerEvent) => {
    ;(e.target as Element).setPointerCapture(e.pointerId)
    const scrub = nearPlayhead(e.clientX)
    drag.current = { x: e.clientX, start: viewStart, moved: false, scrub }
    if (scrub && playhead != null) {
      setScrubT(playhead)
      setDragging(true)
      onScrubStart?.()
    }
  }
  const onPointerMove = (e: React.PointerEvent) => {
    setOverHead(nearPlayhead(e.clientX))
    if (drag.current?.scrub) {
      const t = Math.max(bounds[0], Math.min(bounds[1], timeAt(e.clientX)))
      setScrubT(t)
      setHover(t)
      sendScrub(t)
      return
    }
    setHover(timeAt(e.clientX))
    setAnchor({ x: e.clientX, top: ref.current!.getBoundingClientRect().top })
    const d = drag.current
    if (!d || !onPan) return
    const dx = e.clientX - d.x
    if (Math.abs(dx) > 3 && !d.moved) { d.moved = true; setDragging(true) }
    if (d.moved) {
      const width = ref.current!.getBoundingClientRect().width
      const next = d.start - (dx / width) * span
      onPan(Math.max(bounds[0], Math.min(bounds[1] - span, next)))
    }
  }
  const onPointerUp = (e: React.PointerEvent) => {
    const d = drag.current
    drag.current = null
    setDragging(false)
    if (d?.scrub) {
      window.clearTimeout(scrubSent.current.timer)
      const t = Math.max(bounds[0], Math.min(bounds[1], timeAt(e.clientX)))
      setScrubT(null)
      onScrubEnd?.(t)
      return
    }
    if (!d || d.moved) return
    // A click on a marker seeks exactly to its start, not to the pixel under the pointer.
    const markerT = (e.target as Element).closest?.("[data-marker-t]")?.getAttribute("data-marker-t")
    const t = markerT != null ? Number(markerT) : timeAt(e.clientX)
    onSeek(Math.max(bounds[0], Math.min(bounds[1], t)))
  }

  return (
    <div className="relative select-none py-1">
      {thumb && anchor && createPortal(<ThumbPopover key={thumb.url} url={thumb.url} at={thumb.at} {...anchor} />, document.body)}
      <svg
        ref={ref}
        className={cn("w-full touch-none", scrubT != null || overHead ? "cursor-ew-resize"
          : onPan ? "cursor-grab active:cursor-grabbing" : "cursor-pointer")}
        style={{ height }}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={() => {
          if (drag.current?.scrub && scrubT != null) { window.clearTimeout(scrubSent.current.timer); onScrubEnd?.(scrubT) }
          drag.current = null
          setDragging(false)
          setScrubT(null)
        }}
        onPointerLeave={() => { setHover(null); setSettled(null); setAnchor(null) }}
      >
        <defs>
          <pattern id="camera-sd-backfill" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <rect width="8" height="8" fill="var(--info)" opacity="0.45" />
            <rect width="3" height="8" fill="var(--info)" opacity="0.9" />
          </pattern>
          <pattern id="storage-offline" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(-45)">
            <rect width="8" height="8" fill="var(--warning)" opacity="0.18" />
            <rect width="2.5" height="8" fill="var(--warning)" opacity="0.6" />
          </pattern>
        </defs>
        {/* gaps (background) */}
        <rect x="0" y="18" width="100%" height={barHeight - 26} rx="4" fill="var(--muted)" />
        {/* future */}
        {now < viewEnd && (
          <rect x={`${Math.max(0, pct(now))}%`} y="18" width={`${100 - Math.max(0, pct(now))}%`} height={barHeight - 26} fill="var(--background)" opacity="0.6" />
        )}
        {/* recorded */}
        {ranges
          .filter(([a, b]) => b > viewStart && a < viewEnd)
          .map(([a, b], i) => (
            <rect
              key={i}
              x={`${Math.max(0, pct(a))}%`}
              y="18"
              width={`${Math.max(0.15, pct(Math.min(b, viewEnd)) - Math.max(0, pct(a)))}%`}
              height={barHeight - 26}
              fill="var(--success)"
              opacity="0.75"
            />
          ))}
        {/* footage recovered from camera edge storage */}
        {backfillRanges
          .filter(([a, b]) => b > viewStart && a < viewEnd)
          .map(([a, b], i) => (
            <rect key={`sd-${i}`} x={`${Math.max(0, pct(a))}%`} y="18"
              width={`${Math.max(0.15, pct(Math.min(b, viewEnd)) - Math.max(0, pct(a)))}%`}
              height={barHeight - 26} fill="url(#camera-sd-backfill)">
              <title>Filled from camera SD storage</title>
            </rect>
          ))}
        {/* recorded on a storage volume that is offline now */}
        {offline
          .map((r) => [new Date(r.start_time).getTime(), new Date(r.end_time).getTime()] as [number, number])
          .filter(([a, b]) => b > viewStart && a < viewEnd)
          .map(([a, b], i) => (
            <rect key={`off-${i}`} x={`${Math.max(0, pct(a))}%`} y="18"
              width={`${Math.max(0.15, pct(Math.min(b, viewEnd)) - Math.max(0, pct(a)))}%`}
              height={barHeight - 26} fill="url(#storage-offline)" data-testid="timeline-offline">
              <title>Recorded – storage offline (plays again when the disk or share is back)</title>
            </rect>
          ))}
        {/* synchronized playback: one lane per camera */}
        {lanes.map((lane, i) => (
          <g key={lane.key} data-testid="timeline-lane">
            <title>{lane.label}</title>
            <rect x="0" y={laneTop(i)} width="100%" height={LANE} rx="2" fill="var(--muted)" />
            {lane.ranges.filter(([a, b]) => b > viewStart && a < viewEnd).map(([a, b], j) => (
              <rect key={j} x={`${Math.max(0, pct(a))}%`} y={laneTop(i)}
                width={`${Math.max(0.15, pct(Math.min(b, viewEnd)) - Math.max(0, pct(a)))}%`} height={LANE} rx="1.5" fill={lane.color} opacity="0.85" />
            ))}
          </g>
        ))}
        {/* ticks */}
        {ticks.map((t) => (
          <g key={t}>
            <line x1={`${pct(t)}%`} x2={`${pct(t)}%`} y1="14" y2={height - 8} stroke="var(--border)" strokeWidth="1" />
            <text
              x={`${pct(t)}%`}
              y="10"
              fontSize="10"
              fill="var(--muted-foreground)"
              textAnchor={pct(t) < 2 ? "start" : pct(t) > 98 ? "end" : "middle"}
            >
              {format(t, "HH:mm")}
            </text>
          </g>
        ))}
        {/* markers (bookmarks, later events): ranges as a band under the bar, points as a pin */}
        {placed.map((m) => {
          const color = m.color ?? "var(--primary)"
          return (
            <g key={m.id} data-marker-t={m.seekT ?? m.t} className="cursor-pointer">
              <title>{m.label ?? m.kind}</title>
              {m.width != null ? (
                <rect x={`${m.x}%`} y={barHeight - 12} width={`${m.width}%`} height="5" rx="2" fill={color} opacity="0.85" />
              ) : (
                <>
                  <line x1={`${m.x}%`} x2={`${m.x}%`} y1="16" y2={barHeight - 6} stroke={color} strokeWidth="2" />
                  <circle cx={`${m.x}%`} cy={barHeight - 7} r="3.5" fill={color} />
                  {/* wider invisible hit area so a 2px pin is easy to click */}
                  <line x1={`${m.x}%`} x2={`${m.x}%`} y1="14" y2={barHeight} stroke="transparent" strokeWidth="10" />
                </>
              )}
            </g>
          )
        })}
        {/* now */}
        {now > viewStart && now < viewEnd && (
          <line x1={`${pct(now)}%`} x2={`${pct(now)}%`} y1="14" y2={height - 4} stroke="var(--info)" strokeDasharray="3 3" />
        )}
        {/* hover */}
        {hover != null && (
          <g pointerEvents="none">
            <line x1={`${pct(hover)}%`} x2={`${pct(hover)}%`} y1="14" y2={height - 4} stroke="var(--foreground)" strokeOpacity="0.4" />
          </g>
        )}
        {/* playhead */}
        {shownHead != null && shownHead >= viewStart && shownHead <= viewEnd && (
          <g pointerEvents="none" data-testid="timeline-playhead">
            <line x1={`${pct(shownHead)}%`} x2={`${pct(shownHead)}%`} y1="12" y2={height} stroke="var(--warning)" strokeWidth="2" />
            <circle cx={`${pct(shownHead)}%`} cy="13" r={scrubT != null || overHead ? 6 : 4} fill="var(--warning)" />
          </g>
        )}
      </svg>
      <div className="mt-1 flex justify-between text-[11px] text-muted-foreground tabular-nums">
        <span>{format(viewStart, "dd MMM HH:mm")}</span>
        <span>{hover != null ? format(hover, "HH:mm:ss") : ""}</span>
        <span>{format(viewEnd, "dd MMM HH:mm")}</span>
      </div>
    </div>
  )
}

const THUMB_BOX_PX = 160

/**
 * Small preview frame just above the timeline, fixed to the viewport (rendered in a portal) so the
 * timeline card's overflow-hidden can't cut it off. Keyed by URL: a new slot starts in the loading state.
 */
function ThumbPopover({ url, at, x, top }: { url: string; at: number; x: number; top: number }) {
  const [state, setState] = useState<"loading" | "ok" | "error">("loading")
  // Centre on the pointer but keep the whole box inside the window.
  const left = Math.min(Math.max(8, x - THUMB_BOX_PX / 2), window.innerWidth - THUMB_BOX_PX - 8)
  return (
    <div className="pointer-events-none fixed z-50 overflow-hidden rounded-md border bg-card shadow-lg"
      style={{ left, top: top - 6, width: THUMB_BOX_PX, transform: "translateY(-100%)" }}>
      <div className="grid aspect-video place-items-center bg-video text-[11px] text-muted-foreground">
        {state !== "error" && (
          <img src={url} alt="" className={cn("size-full object-cover", state === "loading" && "opacity-0")}
            onLoad={() => setState("ok")} onError={() => setState("error")} />
        )}
        {state === "loading" && <span className="absolute">Loading…</span>}
        {state === "error" && <span>No preview</span>}
      </div>
      <div className="px-1.5 py-0.5 text-center text-[11px] tabular-nums text-muted-foreground">{format(at, "HH:mm:ss")}</div>
    </div>
  )
}
