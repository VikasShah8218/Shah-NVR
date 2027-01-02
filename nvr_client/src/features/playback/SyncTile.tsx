import Hls from "hls.js"
import { Loader2, Star, Volume2 } from "lucide-react"
import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react"
import { centralHlsConfig } from "@/api/client"
import { saveRecordedFrame, type SnapshotResult } from "@/lib/snapshot"
import { fmtTime } from "@/lib/time"
import { cn } from "@/lib/utils"
import { driftAction, type Frag, mediaTimeFor, nextRecorded, type Range, recordedAt, trickDriftAction, wallFor } from "./syncClock"
import { frameStepTarget } from "./transport"

/** What a tile tells the page (only on change): its state and the decoded picture size (load warning). */
export interface TileReport {
  state: "idle" | "loading" | "playing" | "gap" | "error"
  width: number
  height: number
}

export interface SyncTileHandle {
  /** Pause and step `frames` frames; resolves with the tile's new wall time (ms) or null. */
  stepFrame: (frames: number) => Promise<number | null>
  /** Save the picture on screen; refused while an old picture is hidden behind "No recording" or an error. */
  snapshot: () => Promise<SnapshotResult>
}

const TICK_MS = 250
const RELOAD_THROTTLE_MS = 3000
/** Keyframes only: a step of the keyframe on screen longer than this is a jump, not a GOP. */
const MAX_GOP_MS = 12_000
const HEVC_TYPES = ['video/mp4; codecs="hvc1.1.6.L120.90"', 'video/mp4; codecs="hev1.1.6.L120.90"']

export const browserPlaysHevc = () =>
  typeof MediaSource !== "undefined" && HEVC_TYPES.some((t) => MediaSource.isTypeSupported(t))

/**
 * One camera of synchronized playback (docs/SYNC_PLAYBACK_PLAN.md §4.3): an hls.js player without its own controls
 * that follows the page's master clock. Every 250 ms: in a recording gap → wait on "No recording"; else compare its
 * wall time (EXT-X-PROGRAM-DATE-TIME) with T and seek or nudge its speed (syncClock.driftAction). A tile that is not
 * visible stops decoding and loading. Above 4x and while the playhead is dragged (`trick`) it plays the keyframes-only
 * playlist of the whole day instead (docs/IFRAME_SCRUBBING_PLAN.md): one reload on each switch, no audio.
 */
export const SyncTile = forwardRef<SyncTileHandle, {
  cameraId: number
  name: string
  /** playlist from a wall time to the end of the day (or now) */
  srcFor: (from: Date) => string
  /** keyframes-only playlist of the whole day (to the same end) */
  trickSrcFor?: (() => string) | null
  /** play the keyframes-only playlist (above 4x, or the playhead is dragged) */
  trick?: boolean
  /** recorded audio of this camera (only the focused, unmuted tile gets one) */
  audioSrcFor?: ((from: Date) => string) | null
  /** recorded ranges of the day; null = not loaded yet */
  ranges: Range[] | null
  hevc: boolean
  getT: () => number
  playing: boolean
  speed: number
  visible: boolean
  focused: boolean
  big: boolean
  onReport: (cameraId: number, r: TileReport) => void
  onClick?: () => void
  onDoubleClick?: () => void
  className?: string
  dragProps?: React.HTMLAttributes<HTMLDivElement>
}>(function SyncTile(props, ref) {
  const { cameraId, name, srcFor, trickSrcFor, audioSrcFor, ranges, hevc, getT, playing, speed, visible, focused, big, onReport } = props
  const trick = !!props.trick && !!trickSrcFor
  const videoRef = useRef<HTMLVideoElement>(null)
  const audioRef = useRef<HTMLAudioElement>(null)
  const hlsRef = useRef<Hls | null>(null)
  const audioHlsRef = useRef<Hls | null>(null)
  const [src, setSrc] = useState<string | null>(null)
  const [state, setState] = useState<TileReport["state"]>("idle")
  const [error, setError] = useState<string | null>(null)
  const [wall, setWall] = useState<number | null>(null)
  const [nextAt, setNextAt] = useState<number | null>(null)
  const live = useRef({ playing, speed, visible, ranges, srcFor, getT, audioSrcFor, trick, trickSrcFor })
  live.current = { playing, speed, visible, ranges, srcFor, getT, audioSrcFor, trick, trickSrcFor }
  const gop = useRef({ ms: 0, lastWall: 0 }) // keyframes only: the smallest keyframe step seen
  const hasAudio = !!audioSrcFor
  const nudging = useRef(false)
  const lastReload = useRef(0)
  const stopped = useRef(false) // loading stopped while hidden
  const reported = useRef<TileReport | null>(null)
  const unsupported = hevc && !browserPlaysHevc()

  const report = (r: TileReport) => {
    const p = reported.current
    if (!p || p.state !== r.state || p.width !== r.width || p.height !== r.height) {
      reported.current = r
      onReport(cameraId, r)
    }
  }
  const size = () => ({ width: videoRef.current?.videoWidth ?? 0, height: videoRef.current?.videoHeight ?? 0 })

  // ---------------------------------------------------------------- the video playlist
  useEffect(() => {
    const video = videoRef.current
    if (!video || !src || unsupported) return
    setError(null)
    if (!Hls.isSupported()) {
      video.src = src // Safari: native HLS
      return () => { video.removeAttribute("src"); video.load() }
    }
    const hls = new Hls({ ...centralHlsConfig(), maxBufferLength: 20, backBufferLength: 10, enableWorker: true })
    hlsRef.current = hls
    stopped.current = false
    hls.on(Hls.Events.ERROR, (_e, data) => {
      if (!data.fatal) return
      if (data.response?.code === 404) setError("No recordings from this time.")
      else if (data.type === Hls.ErrorTypes.MEDIA_ERROR && hevc) setError("This browser can't play H.265 video.")
      else setError(`Playback error: ${data.details}`)
    })
    hls.loadSource(src)
    hls.attachMedia(video)
    return () => {
      hls.destroy()
      if (hlsRef.current === hls) hlsRef.current = null
      video.removeAttribute("src")
      video.load()
    }
  }, [src, hevc, unsupported])

  // ---------------------------------------------------------------- keyframes only on / off: one reload at T
  const [tileTrick, setTileTrick] = useState(trick)
  if (tileTrick !== trick) { // adjusting state during render (a playlist exists only once the tile started)
    setTileTrick(trick)
    if (src) {
      lastReload.current = performance.now()
      gop.current = { ms: 0, lastWall: 0 }
      setSrc(trick && trickSrcFor ? trickSrcFor() : srcFor(new Date(getT())))
    }
  }

  // ---------------------------------------------------------------- recorded audio (focused tile only)
  useEffect(() => {
    const audio = audioRef.current
    const audioFor = live.current.audioSrcFor
    if (!audio || !audioFor || !src || tileTrick || !Hls.isSupported()) return
    const hls = new Hls({ ...centralHlsConfig(), maxBufferLength: 20, enableWorker: true })
    audioHlsRef.current = hls
    hls.on(Hls.Events.ERROR, (_e, data) => { if (data.fatal) hls.destroy() })
    hls.loadSource(audioFor(new Date(live.current.getT())))
    hls.attachMedia(audio)
    return () => {
      hls.destroy()
      audioHlsRef.current = null
      audio.pause()
      audio.removeAttribute("src")
      audio.load()
    }
    // a new video playlist (a reload from T) reloads the audio too; new function identities alone don't
  }, [hasAudio, src, tileTrick])

  // pause at once (not at the next 250 ms tick): six tiles then stop together
  useEffect(() => {
    if (playing) return
    videoRef.current?.pause()
    audioRef.current?.pause()
  }, [playing])

  // ---------------------------------------------------------------- follow the master clock
  useEffect(() => {
    if (unsupported) {
      report({ state: "error", width: 0, height: 0 })
      return
    }
    const tick = () => {
      const video = videoRef.current
      if (!video) return
      const { playing: on, speed: rate, visible: shown, ranges: rec, getT: now, trick: keys, trickSrcFor: keysFor } = live.current
      const urlFor = (from: Date) => (keys && keysFor ? keysFor() : live.current.srcFor(from))
      const T = now()
      const audio = audioRef.current
      if (!shown) { // hidden: no decoding, no loading
        if (!video.paused) video.pause()
        audio?.pause()
        if (!stopped.current) { hlsRef.current?.stopLoad(); stopped.current = true }
        setState("idle")
        report({ state: "idle", ...size() })
        return
      }
      if (rec == null) { setState("loading"); report({ state: "loading", ...size() }); return } // timeline not loaded
      if (!recordedAt(rec, T)) { // a recording gap of this camera
        if (!video.paused) video.pause()
        audio?.pause()
        setNextAt(nextRecorded(rec, T))
        setState("gap")
        report({ state: "gap", ...size() })
        return
      }
      const hls = hlsRef.current
      const reload = () => {
        if (performance.now() - lastReload.current < RELOAD_THROTTLE_MS) return
        lastReload.current = performance.now()
        setSrc(urlFor(new Date(T)))
      }
      if (!src) { reload(); setState("loading"); report({ state: "loading", ...size() }); return }
      if (error) { setState("error"); report({ state: "error", ...size() }); return }
      if (stopped.current) { hls?.startLoad(); stopped.current = false }
      const level = hls ? hls.levels[Math.max(0, hls.currentLevel)] : undefined
      const frags: Frag[] = (level?.details?.fragments ?? []).map((f) => ({ start: f.start, duration: f.duration, programDateTime: f.programDateTime }))
      if (!frags.length) { setState("loading"); report({ state: "loading", ...size() }); return }
      const target = mediaTimeFor(frags, T)
      if ("miss" in target) {
        if (target.miss !== "gap") reload()
        if (!video.paused) video.pause()
        setState(target.miss === "gap" ? "gap" : "loading")
        report({ state: target.miss === "gap" ? "gap" : "loading", ...size() })
        return
      }
      // the tile's own wall time from its playlist position (hls.js playingDate lags while paused / seeking)
      const tileWall = video.seeking ? null : wallFor(frags, video.currentTime)
      if (tileWall != null) setWall(tileWall)
      if (keys && tileWall != null) { // the keyframe on screen changes in GOP steps (learnt while playing only:
        const g = gop.current          // a seek or a dragged playhead jumps much further)
        const step = tileWall - g.lastWall
        if (on && g.lastWall && step > 0 && step <= MAX_GOP_MS) g.ms = g.ms ? Math.min(g.ms, step) : step
        g.lastWall = tileWall
      }
      const action = video.seeking ? { kind: "none" as const, rate } : tileWall == null ? { kind: "seek" as const }
        : keys ? trickDriftAction(tileWall, T, rate, on, gop.current.ms)
        : driftAction(tileWall, T, rate, on, nudging.current)
      // defaultPlaybackRate too: a playlist (re)load resets playbackRate to it, which left a reloaded tile at 1x
      if (video.defaultPlaybackRate !== rate) video.defaultPlaybackRate = rate
      if (action.kind === "seek") {
        video.currentTime = target.time
        nudging.current = false
        video.playbackRate = rate
      } else {
        nudging.current = action.kind === "nudge"
        video.playbackRate = action.rate
      }
      if (on && video.paused) video.play().catch(() => {})
      if (!on && !video.paused) video.pause()
      // audio follows the video of this tile
      const aHls = audioHlsRef.current
      if (keys && audio && !audio.paused) audio.pause()
      if (!keys && audio && aHls) {
        audio.playbackRate = video.playbackRate
        const aLevel = aHls.levels[Math.max(0, aHls.currentLevel)]
        const aFrags: Frag[] = (aLevel?.details?.fragments ?? []).map((f) => ({ start: f.start, duration: f.duration, programDateTime: f.programDateTime }))
        const aWall = wallFor(aFrags, audio.currentTime)
        if (tileWall != null && aWall != null && Math.abs(aWall - tileWall) > 200 && Number.isFinite(audio.duration)) {
          audio.currentTime = Math.max(0, audio.currentTime + (tileWall - aWall) / 1000)
        }
        if (!video.paused && audio.paused) audio.play().catch(() => {})
        if (video.paused && !audio.paused) audio.pause()
      }
      const ready = video.readyState >= 2 && !video.seeking
      const s = ready ? "playing" : "loading"
      setState(s)
      report({ state: s, ...size() })
    }
    tick()
    const id = window.setInterval(tick, TICK_MS)
    return () => window.clearInterval(id)
    // the loop reads everything else from `live`
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [src, error, unsupported])

  useImperativeHandle(ref, () => ({
    snapshot: async () => {
      const { ranges: rec, getT: now, visible: shown } = live.current
      const state = reported.current?.state
      if ((rec && !recordedAt(rec, now())) || state === "gap") return { ok: false, reason: `${name}: no recording at this moment` }
      if (!shown || state === "error") return { ok: false, reason: `${name}: no picture` }
      return saveRecordedFrame(videoRef.current, name, () => {
        const hls = hlsRef.current
        const level = hls ? hls.levels[Math.max(0, hls.currentLevel)] : undefined
        const frags: Frag[] = (level?.details?.fragments ?? []).map((f) => ({ start: f.start, duration: f.duration, programDateTime: f.programDateTime }))
        return videoRef.current ? wallFor(frags, videoRef.current.currentTime) : null
      })
    },
    stepFrame: (frames: number) => new Promise<number | null>((resolve) => {
      const video = videoRef.current
      if (!video || !Number.isFinite(video.duration)) return resolve(null)
      video.pause()
      const done = () => {
        video.removeEventListener("seeked", done)
        window.clearTimeout(timer)
        const hls = hlsRef.current
        const level = hls ? hls.levels[Math.max(0, hls.currentLevel)] : undefined
        const frags: Frag[] = (level?.details?.fragments ?? []).map((f) => ({ start: f.start, duration: f.duration, programDateTime: f.programDateTime }))
        resolve(wallFor(frags, video.currentTime))
      }
      const timer = window.setTimeout(done, 1500)
      video.addEventListener("seeked", done)
      video.currentTime = frameStepTarget(video.currentTime, frames, video.duration)
    }),
  }), [name])

  const errorText = unsupported ? "This browser can't play H.265 video. Use Chrome / Edge with a GPU that decodes H.265, or the desktop app." : error
  return (
    <div {...props.dragProps}
      className={cn("relative min-h-0 min-w-0 overflow-hidden rounded-md bg-video ring-1 ring-border", focused && "ring-2 ring-primary", props.className)}
      onClick={props.onClick} onDoubleClick={props.onDoubleClick} data-testid={`sync-tile-${cameraId}`} data-state={state} data-wall={wall ?? undefined}>
      <video ref={videoRef} className="size-full object-contain" playsInline muted />
      <audio ref={audioRef} preload="none" />
      <div className="pointer-events-none absolute inset-x-0 top-0 flex items-center gap-1.5 bg-gradient-to-b from-black/60 to-transparent px-2 py-1 text-xs text-white">
        {focused && <Star className="size-3.5 fill-current text-warning" />}
        <span className={cn("truncate font-medium", big && "text-sm")}>{name}</span>
        {focused && hasAudio && <Volume2 className="size-3.5" />}
        <span className="ml-auto tabular-nums opacity-90">{wall != null && state === "playing" ? fmtTime(new Date(wall)) : ""}</span>
      </div>
      {state === "loading" && !errorText && (
        <div className="pointer-events-none absolute inset-0 grid place-items-center"><Loader2 className="size-5 animate-spin text-muted-foreground" /></div>
      )}
      {state === "gap" && (
        <div className="pointer-events-none absolute inset-0 grid place-items-center bg-video/80 p-2 text-center text-xs text-muted-foreground">
          <span>No recording{nextAt != null ? ` · next at ${fmtTime(new Date(nextAt))}` : " for the rest of the day"}</span>
        </div>
      )}
      {errorText && (
        <div className="pointer-events-none absolute inset-0 grid place-items-center bg-video/80 p-3 text-center text-xs text-muted-foreground">{errorText}</div>
      )}
    </div>
  )
})
