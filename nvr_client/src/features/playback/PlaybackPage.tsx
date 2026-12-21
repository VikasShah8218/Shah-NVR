import { Perm } from "@/lib/auth/permissions"
import { useAuth } from "@/lib/auth/useAuth"
import { BookmarkPlus, CalendarDays, ChevronDown, ChevronLeft, ChevronRight, Copy, Crosshair, Download, FileVideo, Film, Plus, Star, X, FileArchive } from "lucide-react"
import { useCallback, useEffect, useMemo, useState } from "react"
import { Link, useSearchParams } from "react-router"
import { toast } from "sonner"
import { exportDownloadUrl, mediaFileUrl, playbackAudioUrl, playbackUrl } from "@/api/client"
import { useBookmarks, useCamera, useCameraOptions, useCamerasById, useCancelExport, useEvents, useExports, useMediaToken, useNodes, useTimeline, useTimelines } from "@/api/queries"
import type { Bookmark, NvrEvent, Segment } from "@/api/types"
import { CameraPicker } from "@/components/CameraPicker"
import { EmptyState, ErrorState, PageHeader } from "@/components/common"
import { Pager } from "@/components/Pager"
import { Button } from "@/components/ui/button"
import { Calendar } from "@/components/ui/calendar"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Progress } from "@/components/ui/progress"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { formatBytes, formatDuration } from "@/lib/format"
import { slicePage } from "@/lib/pager"
import { readStored, useSettings, writeStored } from "@/lib/settings"
import { nodeApiUrl, playbackAccess, selectedNodeAccess, useNodeAccessMap } from "@/lib/nodeAccess"
import { DAY, HOUR, fmtDay, fmtTime, startOfLocalDay } from "@/lib/time"
import { BookmarkDialog, BookmarksPanel } from "./BookmarksPanel"
import { EventsPanel, MarkEventButton } from "../events/EventsPanel"
import { bookmarkMarker, eventMarker } from "./markers"
import { thumbnailUrl, thumbTarget } from "./thumbs"
import { mergeRanges, Timeline } from "./Timeline"
import { SyncGrid, type SyncCamera } from "./SyncGrid"
import { isHevc, type LayoutId, MAX_SYNC_CAMERAS } from "./syncClock"
import { readPlaybackUrl, writePlaybackUrl } from "./syncUrl"
import { useSyncPlayback } from "./useSyncPlayback"
import { VodPlayer } from "./VodPlayer"
import { ExportDialog } from "./ExportDialog"

const CHUNKS_PER_PAGE = 50
const EXPORTS_PER_PAGE = 5
const CHUNKS_OPEN_KEY = "shah-nvr.playback.chunksOpen"

/** Lane colours of synchronized playback (camera order). */
const LANE_COLORS = ["#38bdf8", "#a78bfa", "#f472b6", "#fb923c", "#4ade80", "#facc15"]

const ZOOMS = [
  { label: "24h", ms: DAY },
  { label: "6h", ms: 6 * HOUR },
  { label: "1h", ms: HOUR },
  { label: "10m", ms: 10 * 60_000 },
]

export function PlaybackPage() {
  const { can } = useAuth()
  const [params, setParams] = useSearchParams()
  const { settings } = useSettings()
  // First page of the camera picker list: only used to pick a default camera and to detect "no cameras".
  const firstCameras = useCameraOptions("")
  const nodes = useNodes(30_000)
  const detected = useNodeAccessMap(nodes.data ?? [])

  const [fromUrl] = useState(() => readPlaybackUrl(params))
  const initialT = fromUrl.t
  // `cameraId` = the focused camera (★). `order` = every camera of synchronized playback (2–6), else [] (single).
  const [cameraId, setCameraId] = useState<number | null>(fromUrl.focus)
  const [order, setOrder] = useState<number[]>(fromUrl.cameras.length > 1 ? fromUrl.cameras : [])
  const [layout, setLayout] = useState<LayoutId>(fromUrl.layout)
  const syncMode = order.length > 1
  const [profile, setProfile] = useState(fromUrl.profile ?? "main")
  const [day, setDay] = useState(() => startOfLocalDay(initialT ?? new Date()))
  const [zoom, setZoom] = useState(DAY)
  const [viewStart, setViewStart] = useState(day.getTime())
  const [playFrom, setPlayFrom] = useState<Date | null>(initialT)
  // End of the loaded playlist, fixed when playback starts (end of day, or "now" for today).
  const [playTo, setPlayTo] = useState<Date>(() => new Date(Math.min(startOfLocalDay(initialT ?? new Date()).getTime() + DAY, Date.now())))
  const [playhead, setPlayhead] = useState<Date | null>(null)
  const [goto, setGoto] = useState("")
  const [exportOpen, setExportOpen] = useState(false)
  const [bookmarkOpen, setBookmarkOpen] = useState(false)
  // The chunk list is hidden until asked for (it can hold 1,440 rows a day), then shown 50 at a time.
  const [chunksOpen, setChunksOpen] = useState<boolean>(() => readStored(CHUNKS_OPEN_KEY, false))
  const [chunkPage, setChunkPage] = useState(1)
  const [exportPage, setExportPage] = useState(1)
  const toggleChunks = () => {
    setChunksOpen(!chunksOpen)
    writeStored(CHUNKS_OPEN_KEY, !chunksOpen)
  }

  // Default to the first camera (by name) once the list loads.
  const firstCameraId = firstCameras.data?.pages[0]?.items[0]?.id
  useEffect(() => {
    if (cameraId == null && firstCameraId != null) setCameraId(firstCameraId)
  }, [firstCameraId, cameraId])
  useEffect(() => { setChunkPage(1); setExportPage(1) }, [cameraId, profile])

  const cameraQuery = useCamera(cameraId ?? 0, cameraId != null)
  const camera = cameraQuery.data?.id === cameraId ? cameraQuery.data : undefined
  const profiles = useMemo(() => camera?.streams.map((s) => s.profile) ?? [], [camera])
  useEffect(() => {
    if (camera && !profiles.includes(profile)) setProfile(camera.streams.find((s) => s.record)?.profile ?? profiles[0])
  }, [camera, profile, profiles])

  const dayStart = day.getTime()
  const dayEnd = dayStart + DAY
  const isToday = startOfLocalDay(new Date()).getTime() === dayStart
  const timeline = useTimeline(cameraId, profile, new Date(dayStart), new Date(dayEnd), isToday ? 20_000 : 0)
  const exports = useExports(cameraId, { limit: EXPORTS_PER_PAGE, offset: (exportPage - 1) * EXPORTS_PER_PAGE })
  const cancelExport = useCancelExport()
  const segments: Segment[] = useMemo(() => timeline.data?.segments ?? [], [timeline.data])
  // MEDIA_AUTH on: thumbnails and MP4 downloads come straight from the node and need a signed token (null when off)
  const mediaToken = useMediaToken(cameraId != null ? [cameraId] : null)
  // This camera's bookmarks for the day (incl. camera-wide ones) -> timeline markers.
  const dayBookmarks = useBookmarks(
    { cameraId, profile, start: new Date(dayStart), end: new Date(dayEnd), limit: 1000 },
    cameraId != null,
  )
  // ... and its events (docs/EVENT_RECORDING_PLAN.md): coloured by type; a click plays from the pre-event seconds.
  const dayEvents = useEvents(
    { cameraId, start: new Date(dayStart), end: new Date(dayEnd), order: "asc", limit: 1000, refetch: isToday ? 20_000 : 0 },
    cameraId != null,
  )
  const markers = useMemo(
    () => [...(dayBookmarks.data?.items ?? []).map(bookmarkMarker), ...(dayEvents.data?.items ?? []).map((e) => eventMarker(e))],
    [dayBookmarks.data, dayEvents.data],
  )
  const access = playbackAccess(
    nodes.data ?? [], [...new Set(segments.map((segment) => segment.node_id))], settings.nodeAccess, detected.data,
  )
  const nodeUrl = useMemo(
    () => new Map((nodes.data ?? []).map((n) => [n.id, nodeApiUrl(n, selectedNodeAccess(n, settings.nodeAccess, detected.data))])),
    [nodes.data, settings.nodeAccess, detected.data],
  )

  // Timeline hover preview: the picture comes straight from the node holding that chunk.
  const thumbAt = useCallback((t: number) => {
    const target = thumbTarget(segments, t)
    const apiUrl = target && nodeUrl.get(target.nodeId)
    return target && apiUrl ? { url: thumbnailUrl(apiUrl, target.segmentId, target.atMs, 240, mediaToken), at: target.slotStart } : null
  }, [segments, nodeUrl, mediaToken])

  const viewEnd = viewStart + zoom
  // The browser plays the video track alone (audio: audioSrc); the VLC link keeps every track.
  const src = useMemo(
    () => (cameraId != null && playFrom ? playbackUrl(settings.centralUrl, cameraId, profile, playFrom, playTo, access, true) : null),
    [settings.centralUrl, cameraId, profile, playFrom, playTo, access],
  )
  // keyframes only, the whole day (so the playhead can be dragged back before playFrom): above 4x and while dragging
  const trickSrc = useMemo(
    () => (cameraId != null && playFrom ? playbackUrl(settings.centralUrl, cameraId, profile, new Date(dayStart), playTo, access, true, true) : null),
    [settings.centralUrl, cameraId, profile, playFrom, dayStart, playTo, access],
  )
  const [scrubAt, setScrubAt] = useState<number | null>(null)
  const hasRecordedAudio = segments.some((segment) =>
    !!segment.audio_codec || /(^|\+)(aac|opus|g711|g711a|g711u|g722|lpcm|g726)(\+|$)/i.test(segment.codec ?? ""),
  )
  const audioSrc = useMemo(
    () => (cameraId != null && playFrom && hasRecordedAudio ? playbackAudioUrl(settings.centralUrl, cameraId, profile, playFrom, playTo, access) : null),
    [settings.centralUrl, cameraId, profile, playFrom, playTo, hasRecordedAudio, access],
  )

  // ---------------------------------------------------------------- synchronized playback (docs/SYNC_PLAYBACK_PLAN.md)
  const syncTimelines = useTimelines(order, profile, new Date(dayStart), new Date(dayEnd), isToday ? 20_000 : 0)
  const syncCameraRows = useCamerasById(order)
  // the query arrays are new every render: recompute only when some camera's data changed
  const syncDataKey = [...syncTimelines, ...syncCameraRows].map((q) => q.dataUpdatedAt).join(",")
  const syncCameras: SyncCamera[] = useMemo(() => order.map((id, i) => {
    const segs = syncTimelines[i]?.data?.segments ?? []
    const cam = syncCameraRows[i]?.data
    const camProfile = !cam || cam.streams.some((st) => st.profile === profile)
      ? profile : cam.streams.find((st) => st.record)?.profile ?? profile
    const camAccess = playbackAccess(nodes.data ?? [], [...new Set(segs.map((sg) => sg.node_id))], settings.nodeAccess, detected.data)
    const until = () => new Date(Math.min(dayEnd, Date.now()))
    const audio = segs.some((sg) => !!sg.audio_codec)
    return {
      id,
      name: cam?.name ?? `Camera #${id}`,
      ranges: syncTimelines[i]?.data ? mergeRanges(segs) : null,
      hevc: segs.some((sg) => isHevc(sg.codec)),
      srcFor: (from: Date) => playbackUrl(settings.centralUrl, id, camProfile, from, until(), camAccess, true),
      trickSrcFor: () => playbackUrl(settings.centralUrl, id, camProfile, new Date(dayStart), until(), camAccess, true, true),
      audioSrcFor: audio ? (from: Date) => playbackAudioUrl(settings.centralUrl, id, camProfile, from, until(), camAccess) : null,
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }), [order, profile, dayStart, dayEnd, settings.centralUrl, settings.nodeAccess, nodes.data, detected.data, syncDataKey])
  const syncNames = useMemo(() => new Map(syncCameras.map((c) => [c.id, c.name])), [syncCameras])
  const syncRanges = useMemo(() => new Map(syncCameras.map((c) => [c.id, c.ranges])), [syncCameras])
  const sync = useSyncPlayback({
    startAt: syncMode ? playFrom : null,
    endAt: () => Math.min(dayEnd, Date.now()),
    rangesOf: (id) => syncRanges.get(id) ?? null,
    visibleIds: syncMode && playFrom ? order : [],
    names: syncNames,
  })
  const syncStarted = syncMode && playFrom != null
  /** The playhead: the master clock with several cameras, else the single player's wall clock. */
  const head = syncMode ? (syncStarted && sync.displayT != null ? new Date(sync.displayT) : null) : playhead
  const headMs = head?.getTime() ?? null
  const lanes = syncMode
    ? syncCameras.map((c, i) => ({ key: c.id, label: c.name, color: LANE_COLORS[i % LANE_COLORS.length], ranges: c.ranges ?? [] }))
    : []

  /** "+ Add camera": the first one turns the page into synchronized playback at the current moment. */
  const addCamera = (id: number) => {
    const base = syncMode ? order : cameraId != null ? [cameraId] : []
    if (base.includes(id) || base.length >= MAX_SYNC_CAMERAS) return
    const now = head ?? playFrom
    setOrder([...base, id])
    if (cameraId == null) setCameraId(id)
    if (now) {
      setPlayFrom(new Date(now.getTime()))
      setPlayTo(new Date(Math.min(dayEnd, Date.now())))
    }
  }
  const removeCamera = (id: number) => {
    const rest = order.filter((x) => x !== id)
    const t = syncStarted ? sync.getT() : null
    if (rest.length <= 1) { // back to the single player, at the same moment
      setOrder([])
      setCameraId(rest[0] ?? null)
      if (t != null) { setPlayFrom(new Date(t)); setPlayhead(new Date(t)) }
    } else {
      setOrder(rest)
      if (cameraId === id) setCameraId(rest[0])
    }
  }
  const swapCameras = (a: number, b: number) =>
    setOrder((cur) => cur.map((x) => (x === a ? b : x === b ? a : x)))

  // Keep the URL shareable / reload-safe.
  useEffect(() => {
    setParams(writePlaybackUrl({ cameras: syncMode ? order : cameraId != null ? [cameraId] : [], focus: cameraId, layout,
      profile, t: playFrom }), { replace: true })
  }, [cameraId, order, syncMode, layout, profile, playFrom, setParams])

  const changeDay = (d: Date) => {
    const s = startOfLocalDay(d)
    setDay(s)
    setViewStart(s.getTime())
    setZoom(DAY)
    setPlayFrom(null)
    setPlayhead(null)
  }

  const setZoomAround = (ms: number) => {
    const center = headMs ?? viewStart + zoom / 2
    setZoom(ms)
    setViewStart(Math.max(dayStart, Math.min(dayEnd - ms, center - ms / 2)))
  }

  const seek = (t: number) => {
    setPlayFrom(new Date(t))
    setPlayTo(new Date(Math.min(dayEnd, Date.now())))
    setPlayhead(new Date(t))
  }

  /** Open a bookmark from the search panel: switch camera/profile/day if needed and play from its start. */
  const openBookmark = (b: Bookmark) => {
    const t = new Date(b.start_time)
    if (syncMode && !order.includes(b.camera_id)) setOrder([]) // another camera: back to single playback
    if (b.camera_id !== cameraId) setCameraId(b.camera_id)
    // An unknown profile is corrected by the effect above once the camera has loaded.
    if (b.profile) setProfile(b.profile)
    const d = startOfLocalDay(t)
    if (d.getTime() !== dayStart) changeDay(d)
    // Not seek(): that caps the playlist at the *current* day's end, which may be another day.
    setPlayFrom(t)
    setPlayTo(new Date(Math.min(d.getTime() + DAY, Date.now())))
    setPlayhead(t)
  }

  /** Open an event: like a bookmark, but play from its pre-event seconds. */
  const openEvent = (e: NvrEvent) => {
    const t = new Date(Date.parse(e.start_time) - e.pre_seconds * 1000)
    if (syncMode && !order.includes(e.camera_id)) setOrder([])
    if (e.camera_id !== cameraId) setCameraId(e.camera_id)
    const d = startOfLocalDay(t)
    if (d.getTime() !== dayStart) changeDay(d)
    setPlayFrom(t)
    setPlayTo(new Date(Math.min(d.getTime() + DAY, Date.now())))
    setPlayhead(t)
  }

  // Keep the playhead visible while zoomed in.
  useEffect(() => {
    if (headMs == null || zoom === DAY) return
    const t = headMs
    if (t > viewStart + zoom * 0.9) setViewStart(Math.min(dayEnd - zoom, t - zoom * 0.1))
  }, [headMs, zoom, viewStart, dayEnd])

  const goToTime = () => {
    const m = goto.match(/^(\d{1,2}):(\d{2})(?::(\d{2}))?$/)
    if (!m) return toast.error("Use HH:MM or HH:MM:SS")
    seek(dayStart + (+m[1] * 3600 + +m[2] * 60 + +(m[3] ?? 0)) * 1000)
  }

  const copyVlc = () => {
    if (cameraId == null || !playFrom) return
    const url = playbackUrl(settings.centralUrl, cameraId, profile, playFrom, playTo, access)
    navigator.clipboard.writeText(url).then(() => toast.success("Playlist URL copied (open it in VLC)"), () => toast.message(url))
  }

  const windowSegments = segments.filter((s) => new Date(s.end_time).getTime() > viewStart && new Date(s.start_time).getTime() < viewEnd)
  const chunkRows = chunksOpen ? slicePage([...windowSegments].reverse(), chunkPage, CHUNKS_PER_PAGE) : []
  const latestExportEnd = Math.min(Date.now(), dayEnd)
  const exportEnd = new Date(playFrom ? Math.min(latestExportEnd, playFrom.getTime() + 15 * 60_000) : latestExportEnd)
  const exportStart = playFrom ?? new Date(Math.max(dayStart, exportEnd.getTime() - 15 * 60_000))

  if (firstCameras.data && firstCameras.data.pages[0]?.total === 0) {
    return (
      <div>
        <PageHeader title="Playback" />
        <EmptyState icon={Film} title="No cameras yet">Add a camera first; its recordings will appear here.</EmptyState>
      </div>
    )
  }

  return (
    <div className="space-y-4">
      <PageHeader title="Playback" description="Browse and play recordings. Click the timeline to play from that moment." />

      <div className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap sm:items-center">
        {syncMode ? (
          <div className="col-span-2 flex flex-wrap items-center gap-1.5 sm:col-span-1" data-testid="sync-cameras">
            {syncCameras.map((c, i) => (
              <span key={c.id} className={`inline-flex h-9 items-center gap-1 rounded-md border pl-2 text-sm ${c.id === cameraId ? "border-primary bg-primary/10" : ""}`}>
                <span className="size-2.5 rounded-sm" style={{ background: LANE_COLORS[i % LANE_COLORS.length] }} />
                <button type="button" className="flex max-w-36 items-center gap-1 truncate" onClick={() => setCameraId(c.id)}
                  title="Focus: audio, events, bookmarks and export of this camera">
                  {c.id === cameraId && <Star className="size-3.5 shrink-0 fill-current text-warning" />}
                  <span className="truncate">{c.name}</span>
                </button>
                <button type="button" className="grid size-7 place-items-center rounded hover:bg-accent" aria-label={`Remove ${c.name}`}
                  onClick={() => removeCamera(c.id)}><X className="size-3.5" /></button>
              </span>
            ))}
          </div>
        ) : (
          <CameraPicker className="col-span-2 w-full sm:w-56" value={cameraId} label={camera?.name}
            onChange={(c) => { setCameraId(c.id); setPlayFrom(null); setPlayhead(null) }} />
        )}
        <CameraPicker value={null} selected={(id) => (syncMode ? order.includes(id) : id === cameraId)}
          onChange={(c) => addCamera(c.id)}
          trigger={
            <Button variant="outline" className="w-full sm:w-auto" disabled={cameraId == null || order.length >= MAX_SYNC_CAMERAS}
              title={order.length >= MAX_SYNC_CAMERAS ? "Max 6 cameras (H.265 / 4K decoding load)" : "Play another camera at the same moment, in sync"}>
              <Plus className="size-4" /> Add camera
            </Button>
          } />
        <Select value={profile} onValueChange={(v) => { setProfile(v); setPlayFrom(null) }}>
          <SelectTrigger className="w-full sm:w-28">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {profiles.map((p) => (
              <SelectItem key={p} value={p}>
                {p}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <div className="flex min-w-0 items-center">
          <Button variant="outline" size="icon" className="rounded-r-none" onClick={() => changeDay(new Date(dayStart - DAY))}>
            <ChevronLeft className="size-4" />
          </Button>
          <Popover>
            <PopoverTrigger asChild>
              <Button variant="outline" className="min-w-0 flex-1 rounded-none border-x-0 px-2 sm:flex-none sm:px-4">
                <CalendarDays className="size-4" /> {fmtDay(day)}
              </Button>
            </PopoverTrigger>
            <PopoverContent className="w-auto p-0" align="start">
              <Calendar mode="single" selected={day} onSelect={(d) => d && changeDay(d)} disabled={{ after: new Date() }} />
            </PopoverContent>
          </Popover>
          <Button variant="outline" size="icon" className="rounded-l-none" disabled={isToday} onClick={() => changeDay(new Date(dayStart + DAY))}>
            <ChevronRight className="size-4" />
          </Button>
        </div>
        <div className="col-span-2 flex items-center gap-1 sm:col-span-1">
          <Input className="min-w-0 flex-1 sm:w-28 sm:flex-none" placeholder="HH:MM:SS" inputMode="numeric" value={goto} onChange={(e) => setGoto(e.target.value)} onKeyDown={(e) => e.key === "Enter" && goToTime()} />
          <Button variant="outline" onClick={goToTime}>
            Go
          </Button>
        </div>
        <div className="col-span-2 flex items-center gap-2 sm:col-span-1 sm:ml-auto">
          {can(Perm.BOOKMARKS_EDIT) && (
            <Button variant="outline" className="w-full sm:w-auto" onClick={() => setBookmarkOpen(true)} disabled={cameraId == null}
              title="Bookmark the moment at the playhead">
              <BookmarkPlus className="size-4" /> Bookmark
            </Button>
          )}
          <MarkEventButton className="w-full sm:w-auto" cameraId={cameraId} at={head} />
          {can(Perm.EXPORT) && (
            <Button className="w-full sm:w-auto" onClick={() => setExportOpen(true)} disabled={cameraId == null || segments.length === 0}>
              <FileVideo className="size-4" /> Export
            </Button>
          )}
          {can(Perm.EXPORT) && (
            <Button variant="outline" className="w-full sm:w-auto" asChild title="Several cameras over hours or days, one ZIP with hashes">
              <Link to={`/exports?new=1${cameraId != null ? `&camera=${cameraId}` : ""}`}><FileArchive className="size-4" /> Evidence export</Link>
            </Button>
          )}
          <Button variant="outline" className="w-full sm:w-auto" onClick={copyVlc} disabled={!src}>
            <Copy className="size-4" /> VLC URL
          </Button>
        </div>
      </div>

      {syncMode ? (
        <SyncGrid cameras={syncCameras} order={order} focus={cameraId} layout={layout} sync={sync} started={syncStarted}
          onFocus={setCameraId} onSwap={swapCameras} onLayout={setLayout} />
      ) : (
        <VodPlayer src={src} trickSrc={trickSrc} from={playFrom} scrubAt={scrubAt} audioSrc={audioSrc} onTime={setPlayhead}
          viewKey={`${cameraId}/${profile}/${day.getTime()}`} cameraName={camera?.name} />
      )}

      <Card className="gap-3 py-4">
        <CardContent className="space-y-3 px-4">
          <div className="flex flex-col gap-3 text-sm sm:flex-row sm:flex-wrap sm:items-center">
            <ToggleGroup type="single" variant="outline" size="sm" value={String(zoom)} onValueChange={(v) => v && setZoomAround(Number(v))}>
              {ZOOMS.map((z) => (
                <ToggleGroupItem key={z.label} value={String(z.ms)} className="px-3">
                  {z.label}
                </ToggleGroupItem>
              ))}
            </ToggleGroup>
            {isToday && (
              <Button variant="ghost" size="sm" onClick={() => setViewStart(Math.max(dayStart, Math.min(dayEnd - zoom, Date.now() - zoom * 0.8)))}>
                <Crosshair className="size-4" /> Now
              </Button>
            )}
            <span className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground sm:ml-auto sm:gap-4">
              <span className="flex items-center gap-1.5">
                <span className="size-2.5 rounded-sm bg-success/75" /> recorded
              </span>
              <span className="flex items-center gap-1.5">
                <span className="size-2.5 rounded-sm bg-muted ring-1 ring-border" /> no recording
              </span>
              {!!timeline.data?.offline_seconds && (
                <span className="flex items-center gap-1.5 text-warning">
                  <span className="size-2.5 rounded-sm bg-warning/40" /> storage offline
                </span>
              )}
              {timeline.data && (
                <span>
                  Coverage {timeline.data.coverage_percent.toFixed(1)}% · {formatBytes(timeline.data.total_size_bytes)}
                </span>
              )}
            </span>
          </div>
          {timeline.error ? (
            <ErrorState error={timeline.error} />
          ) : (
            <Timeline
              segments={segments}
              offline={timeline.data?.offline ?? []}
              viewStart={viewStart}
              viewEnd={viewEnd}
              bounds={[dayStart, dayEnd]}
              playhead={headMs}
              onSeek={seek}
              onPan={zoom < DAY ? setViewStart : undefined}
              markers={markers}
              thumbAt={thumbAt}
              height={64}
              lanes={lanes}
              onScrubStart={headMs != null ? () => (syncMode ? sync.scrubStart() : setScrubAt(headMs)) : undefined}
              onScrub={(t) => (syncMode ? sync.scrubTo(t) : setScrubAt(t))}
              onScrubEnd={(t) => {
                if (syncMode) sync.scrubEnd(t)
                else { setScrubAt(null); seek(t) }
              }}
            />
          )}
        </CardContent>
      </Card>

      <BookmarksPanel cameraId={cameraId} onOpen={openBookmark} />

      <EventsPanel cameraId={cameraId} onOpen={openEvent} />

      <Card className="gap-2">
        <CardHeader>
          <button type="button" onClick={toggleChunks} aria-expanded={chunksOpen}
            className="flex w-full items-center gap-2 text-left text-sm font-medium hover:text-primary">
            <ChevronDown className={chunksOpen ? "size-4 transition-transform" : "size-4 -rotate-90 transition-transform"} />
            Chunks in view <span className="font-normal text-muted-foreground">({windowSegments.length})</span>
            <span className="ml-auto text-xs font-normal text-muted-foreground">{chunksOpen ? "Hide" : "Show"}</span>
          </button>
        </CardHeader>
        {chunksOpen && <CardContent className="px-0">
          {windowSegments.length === 0 ? (
            <div className="px-6 pb-2 text-sm text-muted-foreground">No recordings in this window.</div>
          ) : (
            <>
            <div className="space-y-2 px-3 pb-3 md:hidden">
              {chunkRows.map((s) => {
                const start = new Date(s.start_time)
                const apiUrl = nodeUrl.get(s.node_id)
                return <button key={s.id} type="button" onClick={() => seek(start.getTime())} className="flex w-full items-center gap-3 rounded-lg border bg-background/30 p-3 text-left">
                  <div className="min-w-0 flex-1">
                    <div className="font-medium tabular-nums">{fmtTime(start)} – {fmtTime(new Date(s.end_time))}</div>
                    <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
                      <span>{formatDuration(s.duration_ms)}</span><span>{formatBytes(s.size_bytes)}</span><span>{s.audio_codec ? s.audio_codec.toUpperCase() : "No audio"}</span><span>node {s.node_id}</span>
                    </div>
                  </div>
                  {apiUrl && <a href={mediaFileUrl(apiUrl, s.id, mediaToken)} download title="Download MP4" aria-label="Download recording" onClick={(e) => e.stopPropagation()} className="grid size-11 shrink-0 place-items-center rounded-md hover:bg-accent"><Download className="size-4" /></a>}
                </button>
              })}
            </div>
            <div className="hidden md:block"><Table>
              <TableHeader>
                <TableRow className="hover:bg-transparent">
                  <TableHead className="pl-6">Start</TableHead>
                  <TableHead>End</TableHead>
                  <TableHead>Length</TableHead>
                  <TableHead>Size</TableHead>
                  <TableHead>Audio</TableHead>
                  <TableHead>Node</TableHead>
                  <TableHead />
                </TableRow>
              </TableHeader>
              <TableBody>
                {chunkRows.map((s) => {
                  const start = new Date(s.start_time)
                  const apiUrl = nodeUrl.get(s.node_id)
                  return (
                    <TableRow key={s.id} className="cursor-pointer" onClick={() => seek(start.getTime())}>
                      <TableCell className="pl-6 tabular-nums">{fmtTime(start)}</TableCell>
                      <TableCell className="tabular-nums">{fmtTime(new Date(s.end_time))}</TableCell>
                      <TableCell className="tabular-nums">{formatDuration(s.duration_ms)}</TableCell>
                      <TableCell className="tabular-nums">{formatBytes(s.size_bytes)}</TableCell>
                      <TableCell className="text-xs">{s.audio_codec ? s.audio_codec.toUpperCase() : "—"}</TableCell>
                      <TableCell className="text-muted-foreground">node {s.node_id}</TableCell>
                      <TableCell onClick={(e) => e.stopPropagation()}>
                        {apiUrl && (
                          <Button variant="ghost" size="icon" className="size-8" asChild>
                            <a href={mediaFileUrl(apiUrl, s.id, mediaToken)} download title="Download MP4">
                              <Download className="size-4" />
                            </a>
                          </Button>
                        )}
                      </TableCell>
                    </TableRow>
                  )
                })}
              </TableBody>
            </Table></div>
            <Pager className="px-6 pt-2" page={chunkPage} pageSize={CHUNKS_PER_PAGE} total={windowSegments.length} onPage={setChunkPage} />
            </>
          )}
        </CardContent>}
      </Card>

      {(exports.data?.total ?? 0) > 0 && <Card className="gap-2">
        <CardHeader><CardTitle className="text-sm font-medium">Exports <span className="font-normal text-muted-foreground">({exports.data!.total})</span></CardTitle></CardHeader>
        <CardContent className="space-y-2">
          {exports.data!.items.map(job => {
            const active = ["QUEUED", "CLAIMED", "PROCESSING", "FINALIZING"].includes(job.state)
            return <div key={job.id} className="flex flex-col gap-2 rounded-lg border p-3 sm:flex-row sm:items-center">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2 text-sm"><span className="font-medium">{job.mode === "original" ? "Original" : "Compressed"} · {job.profile}</span><span className="text-muted-foreground">{new Date(job.start_time).toLocaleString()} – {new Date(job.end_time).toLocaleTimeString()}</span><span className={job.state === "FAILED" ? "text-danger" : job.state === "READY" ? "text-success" : "text-muted-foreground"}>{job.state}</span></div>
                {active && <div className="mt-2 flex items-center gap-2"><Progress value={job.progress_percent} /><span className="text-xs tabular-nums">{job.progress_percent.toFixed(0)}%</span></div>}
                {job.error_message && <p className="mt-1 text-xs text-danger">{job.error_message}</p>}
                {job.gap_seconds > 2 && <p className="mt-1 text-xs text-warning">The requested interval contains {Math.round(job.gap_seconds)} seconds without recordings.</p>}
              </div>
              <div className="flex gap-2">
                {job.state === "READY" && <Button size="sm" asChild><a href={exportDownloadUrl(settings.centralUrl, job.id, access)}><Download className="size-4" /> Download {formatBytes(job.output_size_bytes)}</a></Button>}
                {active && <Button size="sm" variant="outline" onClick={() => cancelExport.mutate({ id: job.id, cameraId: job.camera_id })}><X className="size-4" /> Cancel</Button>}
              </div>
            </div>
          })}
          <Pager page={exportPage} pageSize={EXPORTS_PER_PAGE} total={exports.data!.total} onPage={setExportPage} />
        </CardContent>
      </Card>}

      {cameraId != null && bookmarkOpen && (
        <BookmarkDialog open onOpenChange={setBookmarkOpen} cameraId={cameraId} profile={profile}
          at={head ?? playFrom ?? undefined} />
      )}
      {cameraId != null && exportOpen && <ExportDialog open={exportOpen} onOpenChange={setExportOpen} cameraId={cameraId} profile={profile}
        initialStart={exportStart} initialEnd={exportEnd} />}
    </div>
  )
}
