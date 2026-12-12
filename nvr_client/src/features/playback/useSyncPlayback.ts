import { useCallback, useEffect, useRef, useState } from "react"
import { type ClockAnchor, clockAt, nextRecordedAny, type Range, reanchor, recordedAt } from "./syncClock"
import type { TileReport } from "./SyncTile"
import { usesTrick } from "./transport"

/** A loading tile holds the others for at most this long, then they go on without it (plan S5). */
export const HOLD_LIMIT_MS = 3000
/**
 * Tiles hold the clock only right after a start / play / seek / speed change ("armed"), never for a stall in the
 * middle of playing: at 8x / 16x six keyframe tiles stall often, and holding for each made the clock crawl at ~1x
 * while the speed showed 16x (2026-12-10). The arm ends once no tile has loaded for this long after it.
 */
export const HOLD_ARM_MIN_MS = 600
const DISPLAY_MS = 250

/**
 * The master clock of synchronized playback (docs/SYNC_PLAYBACK_PLAN.md §2): T (wall ms) + play / pause / speed.
 * Tiles read T through `getT`. Extra rules:
 * - a visible tile that is loading holds the clock for up to 3 s ("Waiting for Lobby…"), then it is ignored until it
 *   plays again;
 * - when every visible tile is in a recording gap, T jumps to the next recording of any of them (nothing more today →
 *   pause);
 * - T stops at `endAt()` (end of the day, or now).
 * Keyframes only (`trick`): at 8x / 16x (playing or paused: a pause must not reload six playlists, and the play after
 * it must not reload them again), and while the playhead is dragged (scrubStart / scrubTo / scrubEnd: the clock pauses,
 * tiles show the keyframe at T; on release it plays again if it was playing). A frame step (`exactFrames`) switches to
 * the full playlist until the next play or speed change.
 */
export function useSyncPlayback({ startAt, endAt, rangesOf, visibleIds, names }: {
  startAt: Date | null
  endAt: () => number
  /** recorded ranges of a camera's day; null = not loaded yet */
  rangesOf: (cameraId: number) => Range[] | null
  visibleIds: number[]
  names: Map<number, string>
}) {
  const anchor = useRef<ClockAnchor>({ wall: startAt?.getTime() ?? 0, perf: performance.now(), speed: 1, playing: false })
  const [playing, setPlaying] = useState(false) // what the user asked for
  const [speed, setSpeedState] = useState(1)
  const [displayT, setDisplayT] = useState<number | null>(startAt?.getTime() ?? null)
  const [waitingFor, setWaitingFor] = useState<string | null>(null)
  const [scrubbing, setScrubbing] = useState(false)
  const [exact, setExact] = useState(false) // full playlist while paused at 8x / 16x (frame step)
  const [ended, setEnded] = useState(false) // stopped by itself at the end of the recordings / now
  const armedAt = useRef<number | null>(null) // set by a start / play / seek (arm)
  const scrubResume = useRef(false)
  const reports = useRef(new Map<number, TileReport>())
  const [reportVersion, setReportVersion] = useState(0)
  const holdSince = useRef<number | null>(null)
  const ignored = useRef(new Set<number>())
  const live = useRef({ endAt, rangesOf, visibleIds, names, playing })
  live.current = { endAt, rangesOf, visibleIds, names, playing }

  const getT = useCallback(() => clockAt(anchor.current, performance.now()), [])
  const set = (change: Partial<Omit<ClockAnchor, "perf">>) => {
    anchor.current = reanchor(anchor.current, performance.now(), change)
    setDisplayT(Math.round(anchor.current.wall))
  }
  /** Loading tiles may hold the clock again (a fresh start: each gets its HOLD_LIMIT_MS once). */
  const arm = () => {
    armedAt.current = performance.now()
    holdSince.current = null
    ignored.current.clear()
  }

  // a new start (timeline click, Go, opening a link): jump there and play
  useEffect(() => {
    if (!startAt) return
    anchor.current = { wall: startAt.getTime(), perf: performance.now(), speed: anchor.current.speed, playing: true }
    arm()
    setEnded(false)
    setPlaying(true)
    setDisplayT(startAt.getTime())
  }, [startAt])

  // live.current.playing is updated synchronously too, so two quick clicks never read a stale value
  const play = useCallback(() => {
    live.current.playing = true
    arm()
    setExact(false)
    setEnded(false)
    setPlaying(true)
    set({ playing: true })
  }, [])
  const pause = useCallback(() => {
    live.current.playing = false
    holdSince.current = null
    setPlaying(false)
    set({ playing: false })
  }, [])
  const toggle = useCallback(() => (live.current.playing ? pause() : play()), [play, pause])
  const setSpeed = useCallback((s: number) => { arm(); setExact(false); setSpeedState(s); set({ speed: s }) }, [])
  const seek = useCallback((t: number) => {
    arm()
    setEnded(false)
    set({ wall: Math.min(t, live.current.endAt()) })
  }, [])
  const exactFrames = useCallback(() => setExact(true), [])
  const seekBy = useCallback((seconds: number) => seek(getT() + seconds * 1000), [seek, getT])
  const scrubStart = useCallback(() => {
    scrubResume.current = live.current.playing
    setScrubbing(true)
    pause()
  }, [pause])
  const scrubEnd = useCallback((t: number) => {
    setScrubbing(false)
    seek(t)
    if (scrubResume.current) play()
  }, [seek, play])
  const trick = scrubbing || (usesTrick(speed) && !exact)
  // tiles reload their playlist on a trick switch: give them a fresh hold
  useEffect(() => { arm() }, [trick])

  // states are read by the clock loop (ref); only a new picture size re-renders the page (heavy-load warning)
  const report = useCallback((cameraId: number, r: TileReport) => {
    const before = reports.current.get(cameraId)
    reports.current.set(cameraId, r)
    if (!before || before.width !== r.width || before.height !== r.height) setReportVersion((v) => v + 1)
  }, [])

  // the clock loop: holds, gaps, end of day; and a 4 Hz display value for the timeline / clock text
  useEffect(() => {
    let raf = 0
    let lastDisplay = 0
    const frame = (now: number) => {
      raf = requestAnimationFrame(frame)
      const { endAt: end, rangesOf: rec, visibleIds: shown, names: nm, playing: want } = live.current
      let T = clockAt(anchor.current, now)
      if (want) {
        // S5: right after a start / play / seek, wait for loading tiles (each at most HOLD_LIMIT_MS)
        const armed = armedAt.current
        const loading = armed == null ? [] : shown.filter((id) => reports.current.get(id)?.state === "loading"
          && !ignored.current.has(id) && (rec(id) == null || recordedAt(rec(id)!, T)))
        if (loading.length) {
          holdSince.current ??= now
          if (now - holdSince.current > HOLD_LIMIT_MS) {
            loading.forEach((id) => ignored.current.add(id))
            holdSince.current = null
          }
        } else {
          holdSince.current = null
          if (armed != null && now - armed > HOLD_ARM_MIN_MS) armedAt.current = null // all started: stalls don't hold
        }
        const hold = holdSince.current != null
        if (hold && anchor.current.playing) anchor.current = reanchor(anchor.current, now, { playing: false })
        if (!hold && !anchor.current.playing) anchor.current = reanchor(anchor.current, now, { playing: true })
        setWaitingFor(hold ? (nm.get(loading[0]) ?? `camera ${loading[0]}`) : null)
        // every visible camera is in a gap: jump to the next recording
        // (only once every timeline is loaded: an unknown timeline is not a gap)
        const known = shown.map(rec)
        if (shown.length && known.every((r) => r != null) && known.every((r) => !recordedAt(r!, T))) {
          const next = nextRecordedAny(known as Range[][], T)
          if (next == null || next >= end()) {
            anchor.current = reanchor(anchor.current, now, { playing: false })
            live.current.playing = false
            setPlaying(false)
            setEnded(true)
          } else {
            anchor.current = reanchor(anchor.current, now, { wall: next })
            T = next
          }
        }
        // end of the day / now
        const limit = end()
        if (T >= limit) {
          anchor.current = reanchor(anchor.current, now, { wall: limit, playing: false })
          live.current.playing = false
          setPlaying(false)
          setEnded(true)
          T = limit
        }
      } else setWaitingFor(null)
      if (now - lastDisplay >= DISPLAY_MS) {
        lastDisplay = now
        setDisplayT(Math.round(T))
      }
    }
    raf = requestAnimationFrame(frame)
    return () => cancelAnimationFrame(raf)
  }, [])

  return {
    getT, playing, speed, displayT, waitingFor, reports: reports.current, reportVersion, trick, scrubbing, ended,
    play, pause, toggle, setSpeed, seek, seekBy, report, scrubStart, scrubTo: seek, scrubEnd, exactFrames,
  }
}

export type SyncPlayback = ReturnType<typeof useSyncPlayback>
