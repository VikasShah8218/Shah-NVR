import { Copy, ExternalLink, Flag, ImageDown, Maximize, MoreVertical, RotateCw, X } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"
import { useNavigate } from "react-router"
import { toast } from "sonner"
import { useCreateEvent, useLive } from "@/api/queries"
import type { Camera } from "@/api/types"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Perm } from "@/lib/auth/permissions"
import { useAuth } from "@/lib/auth/useAuth"
import type { LiveProtocol } from "@/lib/settings"
import { cn } from "@/lib/utils"
import { LivePlayer, pickStream, saveSnapshot } from "./LivePlayer"

/** An ended field live stays this long on the grid with a notice, then the tile is cleared (plan 55). */
const FIELD_ENDED_TILE_MS = 6000

/** Field Streams (plan 51): a phone / drone feed shows whether it is live, waiting for the reconnect, or over. */
const FIELD_BADGE: Record<string, { label: string; tone: string }> = {
  waiting: { label: "WAITING", tone: "bg-muted-foreground/70" },
  live: { label: "LIVE", tone: "bg-success/85" },
  reconnecting: { label: "RECONNECTING", tone: "bg-warning/90 text-black" },
  ended: { label: "ENDED", tone: "bg-muted-foreground/70" },
  closed: { label: "ENDED", tone: "bg-muted-foreground/70" },
}

export function FieldBadge({ state, small }: { state?: string | null; small?: boolean }) {
  const b = state ? FIELD_BADGE[state] : undefined
  if (!b) return null
  return (
    <span className={cn("shrink-0 rounded px-1 font-semibold text-white", small ? "text-[9px]" : "text-[10px]", b.tone,
      state === "reconnecting" && "animate-pulse")}>
      {b.label}
    </span>
  )
}

export function LiveTile({
  camera,
  profile,
  protocol: gridProtocol,
  suspended,
  onRemove,
  onExpand,
}: {
  camera: Camera
  profile: string
  protocol: LiveProtocol
  /** The main-stream dialog is open: freeze this tile (no network, no decode). */
  suspended: boolean
  onRemove: () => void
  /** Open the main-stream view; gets this tile's video so the view can start from its last frame. */
  onExpand: (video: HTMLVideoElement | null) => void
}) {
  const navigate = useNavigate()
  const { can } = useAuth()
  const markEvent = useCreateEvent()
  // Field Streams (plan 55): an ended phone live is over: no player, no reconnects; the tile leaves the grid soon
  const fieldEnded = camera.kind === "mobile" && (camera.field_state === "ended" || camera.field_state === "closed")
  const live = useLive(fieldEnded ? null : camera.id)
  useEffect(() => {
    if (!fieldEnded) return
    const t = window.setTimeout(onRemove, FIELD_ENDED_TILE_MS)
    return () => window.clearTimeout(t)
  }, [fieldEnded]) // eslint-disable-line react-hooks/exhaustive-deps -- onRemove is a new closure every render
  const [override, setOverride] = useState<LiveProtocol | null>(null)
  const videoEl = useRef<HTMLVideoElement | null>(null)
  const setVideo = useCallback((v: HTMLVideoElement | null) => {
    videoEl.current = v
  }, [])
  const protocol = override ?? gridProtocol
  const recording = camera.streams.some((s) => s.record && s.status === "RECORDING")
  const standby = !recording && camera.streams.some((s) => s.record && s.status === "EVENT_STANDBY")
  const [reconnects, setReconnects] = useState(0) // ↻: bump = fresh connection

  const copyRtsp = () => {
    const url = pickStream(live.data, profile)?.rtsp
    if (!url) return toast.error("Stream URL not available")
    navigator.clipboard.writeText(url).then(() => toast.success("RTSP URL copied (open it in VLC)"), () => toast.message(url))
  }

  return (
    <div className="group relative size-full" onDoubleClick={() => onExpand(videoEl.current)}>
      {fieldEnded ? (
        <div className="grid size-full place-items-center bg-video px-3 text-center text-sm text-white/80">
          <span>Live ended by the field user<span className="mt-1 block text-xs text-white/50">Recording stays in Playback · removing this tile…</span></span>
        </div>
      ) : (
        <LivePlayer cameraId={camera.id} profile={profile} protocol={protocol} suspended={suspended} className="size-full" onVideo={setVideo}
          reconnectSignal={reconnects} />
      )}
      <div className="pointer-events-none absolute inset-x-0 top-0 flex min-w-0 items-center gap-2 overflow-hidden bg-gradient-to-b from-black/60 to-transparent px-2 py-1.5 text-xs text-white">
        <span className="min-w-0 flex-1 truncate font-medium">{camera.name}</span>
        <FieldBadge state={camera.kind === "mobile" ? camera.field_state : null} />
        {recording && (
          <span className="flex shrink-0 items-center gap-1 rounded bg-danger/80 px-1 text-[10px] font-semibold">
            <span className="size-1.5 animate-pulse rounded-full bg-white" /> REC
          </span>
        )}
        {standby && (
          <span className="shrink-0 rounded bg-warning/80 px-1 text-[10px] font-semibold text-black" title="Event recording: video is kept only around events">
            EVENT
          </span>
        )}
        <span className="shrink-0 text-white/60">{profile}</span>
        <div className="pointer-events-auto flex shrink-0 opacity-100 transition-opacity md:opacity-0 md:group-hover:opacity-100 md:group-focus-within:opacity-100">
          {!suspended && (
            <Button variant="ghost" size="icon" className="size-9 text-white hover:bg-white/15 hover:text-white md:size-6"
              title="Reconnect (fresh connection)" aria-label="Reconnect"
              onDoubleClick={(e) => e.stopPropagation()} onClick={() => setReconnects((n) => n + 1)}>
              <RotateCw className="size-3.5" />
            </Button>
          )}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon" className="size-9 text-white hover:bg-white/15 hover:text-white md:size-6">
                <MoreVertical className="size-4" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuLabel className="text-xs">Protocol</DropdownMenuLabel>
              <DropdownMenuRadioGroup value={override ?? "grid"} onValueChange={(v) => setOverride(v === "grid" ? null : (v as LiveProtocol))}>
                <DropdownMenuRadioItem value="grid">Same as grid</DropdownMenuRadioItem>
                <DropdownMenuRadioItem value="webrtc">WebRTC</DropdownMenuRadioItem>
                <DropdownMenuRadioItem value="hls">LL-HLS</DropdownMenuRadioItem>
              </DropdownMenuRadioGroup>
              <DropdownMenuSeparator />
              <DropdownMenuItem onClick={() => onExpand(videoEl.current)}>
                <Maximize className="size-4" /> Open main stream
              </DropdownMenuItem>
              <DropdownMenuItem disabled={suspended} onClick={() => setReconnects((n) => n + 1)}>
                <RotateCw className="size-4" /> Reconnect
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => saveSnapshot(videoEl.current, camera.name) || toast.error("No video frame yet")}>
                <ImageDown className="size-4" /> Snapshot
              </DropdownMenuItem>
              {can(Perm.BOOKMARKS_EDIT) && (
                <DropdownMenuItem onClick={() => markEvent.mutate({ cameraId: camera.id, body: { type: "manual", duration_seconds: 0, ongoing: false } })}>
                  <Flag className="size-4" /> Mark event now
                </DropdownMenuItem>
              )}
              <DropdownMenuItem onClick={copyRtsp}>
                <Copy className="size-4" /> Copy RTSP URL
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => navigate(`/cameras/${camera.id}`)}>
                <ExternalLink className="size-4" /> Camera details
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem onClick={onRemove}>
                <X className="size-4" /> Remove from view
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>
    </div>
  )
}
