// Measure panel (docs/MAP_M2D_PLAN.md §3.1): total and legs, the cameras along the line, Play on Live, copy link.
import { ChevronRight, Grid2x2, ImageOff, Link2, Ruler, Trash2, X } from "lucide-react"
import { useLocation, useNavigate } from "react-router"
import { toast } from "sonner"
import { Perm } from "@/lib/auth/permissions"
import { useAuth } from "@/lib/auth/useAuth"
import { host } from "@/lib/host"
import { cn } from "@/lib/utils"
import { bearing, BUFFERS, compass, formatDistance, legLengths } from "./mapRoute"
import { useCameraPhotos } from "./mapPhotos"
import type { Measure } from "./useMeasure"

const LIVE_MAX = 16 // the Live page shows one page of 16

export function MeasurePanel({ m, onOpen }: { m: Measure; onOpen: (cameraId: number) => void }) {
  const navigate = useNavigate()
  const location = useLocation()
  const { can } = useAuth()
  const legs = legLengths(m.points)
  const total = legs.reduce((s, v) => s + v, 0)
  const photos = useCameraPhotos(m.along.slice(0, 50).map((a) => a.item.id), 160, m.along.length > 0)
  const offline = m.along.filter((a) => a.item.state !== "online").length

  const origin = host().origin
  const copy = () => host().copy(`${origin}${location.pathname}${location.search}`).then(() => toast.success("Link copied"), () => {})
  const playAll = () => {
    const ids = m.along.filter((a) => a.item.state !== "disabled").slice(0, LIVE_MAX).map((a) => a.item.id)
    if (ids.length) navigate(`/live?cameras=${ids.join(",")}`)
  }

  return (
    <div className="map-glass pointer-events-auto flex max-h-full w-[340px] max-w-[calc(100vw-1.5rem)] flex-col overflow-hidden">
      <div className="flex items-center gap-2 border-b border-white/10 px-3.5 py-2.5">
        <Ruler className="size-4 text-sky-300" />
        <div className="flex-1 text-sm font-semibold">Measure</div>
        {m.points.length > 0 && (
          <button type="button" title="Clear (Esc)" onClick={m.clear} className="rounded-md p-1 text-white/60 hover:bg-white/10 hover:text-white">
            <Trash2 className="size-3.5" />
          </button>
        )}
        <button type="button" title="Close" onClick={m.stop} className="rounded-md p-1 text-white/60 hover:bg-white/10 hover:text-white">
          <X className="size-4" />
        </button>
      </div>

      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3.5 text-sm">
        {!m.done && (
          <p className="text-xs leading-relaxed text-white/60">
            Click on the map to add points. <b className="text-white/80">Double-click</b> or <b className="text-white/80">Enter</b> to
            finish, <b className="text-white/80">Backspace</b> removes the last point, <b className="text-white/80">Esc</b> clears.
          </p>
        )}
        {m.points.length >= 2 && (
          <div>
            <div className="text-2xl font-semibold tabular-nums tracking-tight">{formatDistance(total)}</div>
            <div className="text-xs text-white/55">
              {legs.length === 1 ? `straight line, heading ${Math.round(bearing(m.points[0], m.points[1]))}° ${compass(bearing(m.points[0], m.points[1]))}`
                : `${legs.length} legs, straight lines`}
              {m.done && " · drag a point to move it"}
            </div>
            {legs.length > 1 && (
              <div className="mt-1.5 grid grid-cols-2 gap-x-3 text-[11px] text-white/60">
                {legs.slice(0, 8).map((l, i) => <span key={i}>Leg {i + 1}: <span className="tabular-nums text-white/85">{formatDistance(l)}</span></span>)}
                {legs.length > 8 && <span>+{legs.length - 8} more</span>}
              </div>
            )}
          </div>
        )}

        {m.points.length >= 2 && (
          <section className="space-y-2 border-t border-white/[0.08] pt-3">
            <div className="flex items-center justify-between gap-2">
              <div className="whitespace-nowrap text-[10.5px] font-semibold uppercase tracking-[0.08em] text-sky-200/70">
                Along the line ({m.along.length}{m.along.length === 200 ? "+" : ""})
              </div>
              <div className="flex gap-0.5 rounded-lg bg-white/[0.06] p-0.5">
                {BUFFERS.map((b) => (
                  <button key={b} type="button" onClick={() => m.setBuffer(b)} title={`Within ${b} m of the line`}
                    className={cn("whitespace-nowrap rounded-md px-1.5 py-0.5 text-[10.5px] tabular-nums transition-colors",
                      b === m.buffer ? "bg-sky-300/20 text-sky-200" : "text-white/55 hover:text-white")}>
                    {b} m
                  </button>
                ))}
              </div>
            </div>
            {m.along.length ? (
              <>
                {offline > 0 && <div className="text-[11px] text-amber-300/80">{offline} of them offline or disabled</div>}
                <ul className="max-h-72 space-y-1 overflow-y-auto pr-1">
                  {m.along.map((a, i) => {
                    const photo = photos.get(a.item.id)
                    return (
                      <li key={a.item.id}>
                        <button type="button" onClick={() => onOpen(a.item.id)}
                          className="flex w-full items-center gap-2 rounded-lg p-1 text-left transition-colors hover:bg-white/10">
                          <span className="w-5 shrink-0 text-center text-[10px] font-semibold tabular-nums text-sky-200/80">{i + 1}</span>
                          <span className="relative grid h-8 w-14 shrink-0 place-items-center overflow-hidden rounded bg-black/60">
                            {photo ? <img src={photo.url} alt="" className="h-full w-full object-cover" loading="lazy" />
                              : <ImageOff className="size-3 text-white/40" />}
                            <span className={cn("absolute left-0.5 top-0.5 size-2 rounded-full ring-1 ring-black/40",
                              a.item.state === "online" ? "bg-emerald-400" : a.item.state === "offline" ? "bg-red-400" : "bg-slate-400")} />
                          </span>
                          <span className="min-w-0 flex-1">
                            <span className="block truncate font-mono text-[11.5px]" title={a.item.name}>{a.item.name}</span>
                            <span className="block text-[10.5px] tabular-nums text-white/50">at {formatDistance(a.at)} · {Math.round(a.off)} m off</span>
                          </span>
                          <ChevronRight className="size-3.5 shrink-0 text-white/40" />
                        </button>
                      </li>
                    )
                  })}
                </ul>
              </>
            ) : <div className="text-xs text-white/55">No cameras within {m.buffer} m of the line.</div>}
          </section>
        )}
      </div>

      {m.done && m.points.length >= 2 && (
        <div className="flex gap-1.5 border-t border-white/10 p-2">
          {can(Perm.LIVE) && m.along.length > 0 && (
            <button type="button" onClick={playAll}
              className="map-glass-hover flex flex-1 items-center justify-center gap-1.5 rounded-lg border border-sky-300/40 bg-sky-300/15 px-2 py-1.5 text-xs font-medium text-sky-100">
              <Grid2x2 className="size-3.5" /> Play {Math.min(LIVE_MAX, m.along.filter((a) => a.item.state !== "disabled").length)} on Live
            </button>
          )}
          {origin && (
            <button type="button" onClick={copy}
              className="map-glass-hover flex items-center justify-center gap-1.5 rounded-lg border border-white/15 bg-white/[0.06] px-2.5 py-1.5 text-xs">
              <Link2 className="size-3.5" /> Copy link
            </button>
          )}
        </div>
      )}
    </div>
  )
}
