// Camera card on the map (docs/MAP_M2_PLAN.md §2.3 / §2.4): photo or live video, location, recording, streams,
// device and recent events, with actions. One card (and one live player) at a time.
import { formatDistanceToNowStrict } from "date-fns"
import {
  ArrowUpRight, Camera as CameraIcon, Copy, Grid2x2, Link2, History, ImageOff, Info, Loader2, Maximize2, Play, Square, X, ZoomIn,
} from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { useNavigate } from "react-router"
import { toast } from "sonner"
import { useCamera, useEvents } from "@/api/queries"
import type { MapCamera, MapNode } from "@/api/types"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Perm } from "@/lib/auth/permissions"
import { useAuth } from "@/lib/auth/useAuth"
import { host, type NativeVideo } from "@/lib/host"
import { Feature, useFeatures } from "@/lib/features"
import { useSettings } from "@/lib/settings"
import { cn } from "@/lib/utils"
import { LivePlayer } from "@/features/live/LivePlayer"
import { cameraType, liveStream, otherStream } from "./mapFilter"
import { useCameraPhotos } from "./mapPhotos"

const STATE = {
  online: { label: "Online", cls: "bg-emerald-500/90 text-white" },
  offline: { label: "Offline", cls: "bg-red-500/90 text-white" },
  disabled: { label: "Disabled", cls: "bg-slate-500/90 text-white" },
} as const

const fmt = (iso?: string | null) => (iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "—")
const ago = (iso?: string | null) => (iso ? `${formatDistanceToNowStrict(new Date(iso))} ago` : "—")

export function CameraCard({
  cam, node, pathIds, onClose, onZoom, onPlace,
}: {
  cam: MapCamera
  node?: MapNode
  /** ids of the path segments (region … pole), same order as node.path */
  pathIds: number[]
  onClose: () => void
  onZoom: () => void
  onPlace: (placeId: number) => void
}) {
  const navigate = useNavigate()
  const { can } = useAuth()
  const features = useFeatures()
  const { settings } = useSettings()
  const detail = useCamera(cam.id)
  const photos = useCameraPhotos([cam.id])
  const photo = photos.get(cam.id)
  const [live, setLive] = useState<string | null>(null) // the profile playing, null = picture
  const [expanded, setExpanded] = useState(false)
  const [size, setSize] = useState<string | null>(null)
  const [since] = useState(() => new Date(Date.now() - 24 * 3600_000))
  const showEvents = features.has(Feature.EVENTS)
  const events = useEvents({ cameraId: cam.id, start: since, order: "desc", limit: 3 }, showEvents)

  const c = detail.data
  const streams = c?.streams ?? []
  // ▶ Live: the first working stream, whatever its size (MAP_M2C_PLAN §2); the switch goes to the next one
  const first = liveStream(streams) ?? "main"
  const other = live ? otherStream(streams, live) : null
  const label = (p: string) => (p === "main" ? "HD" : p === "sub" ? "SD" : p)
  const canLive = can(Perm.LIVE) && cam.state !== "disabled"
  const type = cameraType(cam.name, c?.has_ptz)
  const lastRecorded = c?.streams.map((s) => s.last_segment_at).filter(Boolean).sort().at(-1) ?? null
  const names = (node?.path ?? "").split(" / ").filter(Boolean)
  const state = STATE[cam.state]

  const onVideo = (v: HTMLVideoElement | null) => {
    if (!v) return
    const read = () => v.videoWidth >= 64 && setSize(`${v.videoWidth}×${v.videoHeight}`) // not the 2×2 placeholder before the first frame
    v.addEventListener("loadedmetadata", read)
    v.addEventListener("resize", read)
  }
  const copy = (text: string) => host().copy(text).then(() => toast.success("Copied"), () => {})
  const origin = host().origin
  const native = host().video

  return (
    <aside className="map-glass pointer-events-auto flex max-h-full w-[380px] max-w-[calc(100vw-1.5rem)] flex-col overflow-hidden text-white/90">
      {/* media */}
      <div className="relative aspect-video w-full shrink-0 bg-black">
        {live && native ? (
          // a native player covers what is under it: leave the badge / close row and the buttons row free
          <div className="absolute inset-x-0 bottom-11 top-10">
            <NativeLive video={native} cameraId={cam.id} profile={live} onSize={setSize} />
          </div>
        ) : live ? (
          <LivePlayer
            cameraId={cam.id}
            profile={live}
            protocol={settings.liveProtocol}
            className="h-full w-full"
            onVideo={onVideo}
          />
        ) : photo ? (
          <img src={photo.url} alt="" className="h-full w-full object-cover" />
        ) : (
          <div className="grid h-full place-items-center text-xs text-muted-foreground">
            {photos.size === 0 ? <Loader2 className="size-5 animate-spin" /> : <span className="flex items-center gap-1.5"><ImageOff className="size-4" /> No recent picture</span>}
          </div>
        )}
        <span className={cn("absolute left-2 top-2 rounded-full px-2 py-0.5 text-[11px] font-medium shadow", state.cls)}>
          {state.label}{live && size ? ` · ${size}` : ""}
        </span>
        <button type="button" onClick={onClose} title="Close (Esc)" className="absolute right-2 top-2 rounded-full bg-black/55 p-1 text-white hover:bg-black/75">
          <X className="size-4" />
        </button>
        {!live && photo && <span className="absolute bottom-2 left-2 rounded bg-black/55 px-1.5 py-0.5 text-[10px] text-white">Recorded {ago(photo.at)}</span>}
        {canLive && (
          <div className="absolute bottom-2 right-2 flex gap-1.5">
            {live && (
              <>
                {other && (
                  <Button size="sm" variant="secondary" className="h-7 px-2 text-xs" title={`Switch to the ${other} stream`}
                    onClick={() => { setLive(other); setSize(null) }}>
                    {label(other)}
                  </Button>
                )}
                <Button size="sm" variant="secondary" className="h-7 px-2" title="Bigger"
                  onClick={() => (native ? native.expand(cam.id, live) : setExpanded(true))}>
                  <Maximize2 className="size-3.5" />
                </Button>
              </>
            )}
            <Button size="sm" className="h-7 gap-1 px-2.5 text-xs" onClick={() => { setLive(live ? null : first); setSize(null) }}>
              {live ? <><Square className="size-3" /> Stop</> : <><Play className="size-3.5" /> Live</>}
            </Button>
          </div>
        )}
      </div>

      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3.5 text-sm">
        {/* title */}
        <div>
          <div className="flex items-start gap-2">
            <div className="min-w-0 flex-1 break-all font-mono text-[13px] font-semibold">{cam.name}</div>
            {type && <Badge variant="secondary" className="shrink-0">{type}</Badge>}
            {c?.has_ptz && type !== "PTZ" && <Badge variant="secondary" className="shrink-0">PTZ</Badge>}
          </div>
          {c?.description && <div className="mt-0.5 text-xs text-muted-foreground">{c.description}</div>}
          <div className="mt-2 flex gap-1.5">
            <button type="button" onClick={() => navigate(`/cameras/${cam.id}`)}
              className="map-glass-hover flex flex-1 items-center justify-between rounded-lg border border-white/15 bg-white/[0.06] px-3 py-1.5 text-xs font-medium hover:text-white">
              <span className="flex items-center gap-2"><Info className="size-3.5 text-sky-300" /> Open camera page</span>
              <ArrowUpRight className="size-3.5" />
            </button>
            {origin && (
              <button type="button" title="Copy a link that opens this camera on the map"
                onClick={() => copy(`${origin}/map?camera=${cam.id}`)}
                className="map-glass-hover flex items-center gap-1.5 rounded-lg border border-white/15 bg-white/[0.06] px-2.5 py-1.5 text-xs font-medium hover:text-white">
                <Link2 className="size-3.5 text-sky-300" /> Link
              </button>
            )}
          </div>
        </div>

        {/* location */}
        <Section title="Location">
          <div className="flex flex-wrap items-center gap-x-1 gap-y-0.5 text-xs">
            {names.map((n, i) => (
              <span key={i} className="flex items-center gap-1">
                {i > 0 && <span className="text-muted-foreground">›</span>}
                {pathIds[i] != null && i < names.length - 1
                  ? <button type="button" className="hover:text-primary hover:underline" onClick={() => onPlace(pathIds[i])}>{n}</button>
                  : <span className="font-medium">{n}</span>}
              </span>
            ))}
          </div>
          <Row label="Point">
            <span className="font-mono text-xs">{cam.lat.toFixed(6)}, {cam.lon.toFixed(6)}</span>
            <button type="button" title="Copy" className="ml-1 text-muted-foreground hover:text-foreground" onClick={() => copy(`${cam.lat},${cam.lon}`)}>
              <Copy className="inline size-3" />
            </button>
          </Row>
          {cam.heading != null && <Row label="Facing">{Math.round(cam.heading)}°</Row>}
          {cam.source === "own" && <Row label="Point from">camera's own position</Row>}
        </Section>

        {/* recording */}
        <Section title="Recording">
          {detail.isPending ? <Loader2 className="size-4 animate-spin text-muted-foreground" /> : c && (
            <>
              <Row label="Now">{c.recording_state === "continuous" ? "Continuous" : c.recording_state === "event" ? "On events" : "Off"}{c.recording_mode === "schedule" && c.recording_schedule_name ? ` · ${c.recording_schedule_name}` : ""}</Row>
              <Row label="Last recorded">{lastRecorded ? `${fmt(lastRecorded)} (${ago(lastRecorded)})` : "—"}</Row>
              <Row label="Keep">{c.retention_days ? `${c.retention_days} days` : "until storage is full"}</Row>
              <Row label="Recording server">{c.assignment?.node_name ?? "not assigned"}</Row>
            </>
          )}
        </Section>

        {/* streams */}
        {c && c.streams.length > 0 && (
          <Section title="Streams">
            {c.streams.map((s) => (
              <Row key={s.profile} label={s.profile}>
                <span className="capitalize">{s.status.toLowerCase().replaceAll("_", " ")}</span>
                {s.record && <span className="text-muted-foreground"> · recorded</span>}
                {s.audio_codec && <span className="text-muted-foreground"> · audio {s.audio_codec}</span>}
              </Row>
            ))}
          </Section>
        )}

        {/* device: managers only */}
        {c && can(Perm.CAMERAS_MANAGE) && (c.manufacturer || c.model || c.onvif_host) && (
          <Section title="Device">
            {(c.manufacturer || c.model) && <Row label="Model">{[c.manufacturer, c.model].filter(Boolean).join(" ")}</Row>}
            {c.firmware && <Row label="Firmware">{c.firmware}</Row>}
            {c.onvif_host && <Row label="Address">{c.onvif_host}</Row>}
            {c.mac && <Row label="MAC"><span className="font-mono text-xs">{c.mac}</span></Row>}
          </Section>
        )}

        {/* events */}
        {showEvents && (
          <Section title={`Events, last 24 h${events.data ? ` (${events.data.total})` : ""}`}>
            {events.data?.items.length ? events.data.items.map((e) => (
              <button key={e.id} type="button" className="flex w-full items-center gap-2 rounded px-1 py-0.5 text-left text-xs hover:bg-accent"
                onClick={() => navigate(`/playback?camera=${cam.id}&t=${new Date(Date.parse(e.start_time) - 5000).toISOString()}`)}>
                <span className="font-medium capitalize">{e.type.replaceAll("_", " ")}</span>
                {e.label && <span className="truncate text-muted-foreground">{e.label}</span>}
                <span className="ml-auto shrink-0 text-muted-foreground">{ago(e.start_time)}</span>
              </button>
            )) : <div className="text-xs text-muted-foreground">No events.</div>}
          </Section>
        )}
      </div>

      {/* actions */}
      <div className="flex shrink-0 gap-1 border-t border-white/10 p-2 [&>*]:flex-1">
        <Action icon={History} label="Recordings" onClick={() => navigate(`/playback?camera=${cam.id}&t=${new Date(Date.now() - 5 * 60_000).toISOString()}`)} />
        {can(Perm.LIVE) && <Action icon={CameraIcon} label="Live page" onClick={() => navigate(`/live?cameras=${cam.id}`)} />}
        <Action icon={ZoomIn} label="Zoom here" onClick={onZoom} />
        {node && can(Perm.LIVE) && <Action icon={Grid2x2} label="Play pole" onClick={() => navigate(`/live?location=${node.id}&name=${encodeURIComponent(node.name)}`)} />}
      </div>

      <Dialog open={expanded} onOpenChange={setExpanded}>
        <DialogContent className="max-w-5xl p-3">
          <DialogHeader><DialogTitle className="font-mono text-sm">{cam.name}</DialogTitle></DialogHeader>
          {expanded && (
            <LivePlayer cameraId={cam.id} profile={live ?? first} protocol={settings.liveProtocol} className="aspect-video w-full rounded-md bg-black" />
          )}
        </DialogContent>
      </Dialog>
    </aside>
  )
}

/** The desktop's native player over this box (QtWebEngine has no H.264): the box reports where it is, every frame
 *  while it moves; the player goes away with the box. */
function NativeLive({ video, cameraId, profile, onSize }: { video: NativeVideo; cameraId: number; profile: string; onSize: (s: string | null) => void }) {
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    let raf = 0
    let last = ""
    const tick = () => {
      const el = box.current
      if (el) {
        const r = el.getBoundingClientRect()
        const key = `${r.x},${r.y},${r.width},${r.height}`
        if (key !== last) {
          last = key
          video.show(cameraId, profile, { x: r.x, y: r.y, width: r.width, height: r.height })
        }
      }
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    const off = video.onInfo((id, text) => id === cameraId && onSize(text || null))
    return () => { cancelAnimationFrame(raf); off(); video.hide() }
  }, [video, cameraId, profile, onSize])
  return <div ref={box} className="h-full w-full bg-black" />
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-1 border-t border-white/[0.07] pt-2.5 first:border-t-0 first:pt-0">
      <div className="text-[10.5px] font-semibold uppercase tracking-[0.08em] text-sky-200/70">{title}</div>
      {children}
    </section>
  )
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex gap-2 text-xs">
      <span className="w-28 shrink-0 capitalize text-white/50">{label}</span>
      <span className="min-w-0 flex-1">{children}</span>
    </div>
  )
}

function Action({ icon: Icon, label, onClick }: { icon: typeof Info; label: string; onClick: () => void }) {
  return (
    <button type="button" onClick={onClick} className="flex flex-col items-center gap-0.5 rounded-lg py-1.5 text-[11px] text-white/60 transition-colors hover:bg-white/10 hover:text-white">
      <Icon className="size-4" /> {label}
    </button>
  )
}
