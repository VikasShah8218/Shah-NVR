import { Perm } from "@/lib/auth/permissions"
import { useAuth } from "@/lib/auth/useAuth"
import {
  Camera as CameraIcon,
  ChevronLeft,
  ChevronRight,
  Folder,
  History,
  Maximize,
  PanelLeftClose,
  PanelLeftOpen,
  Play,
  SquareArrowOutUpRight,
  Plus,
  Search,
  Settings2,
  Loader2,
  Trash2,
  X,
} from "lucide-react"
import { useQuery } from "@tanstack/react-query"
import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { Link, useLocation, useNavigate, useSearchParams } from "react-router"
import { toast } from "sonner"
import { ApiError, unwrap } from "@/api/client"
import { useCameraOptions, useCamerasByIds, useCentral, useGroupSearch, useHierarchySchema } from "@/api/queries"
import type { CameraGroup, CameraOption, GroupDetail, LocationNodeDetail } from "@/api/types"
import { EmptyState, ErrorState, Loading } from "@/components/common"
import { DigitalZoom } from "@/components/DigitalZoom"
import { StatusDot } from "@/components/StatusBadge"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { GroupTree } from "@/features/groups/GroupTree"
import { LocationTree } from "@/features/hierarchy/LocationTree"
import { useTreeExpanded } from "@/features/groups/useTreeExpanded"
import { revealKeys } from "@/lib/groupTree"
import { type Paged, pageCount } from "@/lib/pager"
import {
  announcePtz, type HandedGrid, onGridBack, onRemotePtz, popOut, screenTitle, sendBack, setMainTiles, setPopoutInfo,
  takeHandover, useScreens,
} from "@/lib/screens"
import { type LiveProtocol, readStored, useSettings, writeStored } from "@/lib/settings"
import { useMediaQuery } from "@/lib/useMediaQuery"
import { useDebounced } from "@/lib/usePaged"
import { cn } from "@/lib/utils"
import { FALLBACK_LAYOUT_ID, findLayout, type GridLayout, cssArea, isBigTile } from "./layouts"
import { LayoutEditor } from "./LayoutEditor"
import { LayoutPicker } from "./LayoutPicker"
import { LivePlayer } from "./LivePlayer"
import { copyFrame } from "./liveResume"
import {
  addView, type GridScope, type LiveState, migrateState, readLayouts, readState, readViews, removeLayout, removeView,
  renameView, readTour, type SavedView, stateFromView, updateView, upsertLayout, viewsUsingLayout, writeLayouts, writeState,
  writeTour, writeViews,
} from "./liveStore"
import { cleanTour, type TourSettings } from "./tour"
import { ScreenControls } from "./ScreenControls"
import { TourControls } from "./TourControls"
import { useTour } from "./useTour"
import { FieldBadge, LiveTile } from "./LiveTile"
import { ViewsMenu } from "./ViewsMenu"
import { PtzOverlay } from "./PtzOverlay"
import { playbackLinkFor } from "../playback/syncUrl"

const STORAGE_KEY = "shah-nvr.live"
const MOBILE_STORAGE_KEY = "shah-nvr.live.mobile"
/** a pop-out window's grid and tour: in its own sessionStorage (F5 keeps it, closing the window ends it) */
const SCREEN_KEY = "shah-nvr.live.screen"
const SCREEN_TOUR_KEY = "shah-nvr.live.screen.tour"

function readScreenTour(): TourSettings | null {
  try {
    return cleanTour(JSON.parse(sessionStorage.getItem(SCREEN_TOUR_KEY) ?? "null"))
  } catch {
    return null
  }
}

/** A pop-out's first grid: the one handed over by the main window, else the one saved before an F5. */
function screenStart(): { state: LiveState; tour: TourSettings | null } {
  const handed = takeHandover()
  if (handed) {
    const state = migrateState(handed.state, "2x2")
    writeState(sessionStorage, SCREEN_KEY, state)
    return { state, tour: cleanTour(handed.tour) }
  }
  return { state: readState(sessionStorage, SCREEN_KEY, "2x2"), tour: readScreenTour() }
}

const SIDEBAR_TAB_KEY = "shah-nvr.live.sidebarTab"
type SidebarTab = "groups" | "locations" | "all"

const scopeParams = (scope?: GridScope) => (!scope ? {}
  : scope.locationId != null ? { location_node_id: scope.locationId }
    : { group_id: scope.groupId, recursive: true })
const scopeKey = (scope?: GridScope) => (!scope ? null : scope.locationId != null ? `loc-${scope.locationId}` : `grp-${scope.groupId}`)

type OptionsPage = Paged<CameraOption>

/** Enabled cameras by name, one grid page at a time: ‹ › fill the grid with the next cameras (one per tile).
 *  With a group scope only that group's cameras (and its sub-groups') are paged. */
function useGridPages(scope?: GridScope) {
  const { url, api, poll } = useCentral()
  const count = useQuery({
    queryKey: [url, "cameras", "options", "enabled-count", scopeKey(scope)],
    queryFn: () => unwrap<OptionsPage>(api.GET("/api/v1/cameras/options", {
      params: { query: { enabled: true, limit: 1, ...scopeParams(scope) } },
    })),
    refetchInterval: poll,
    retry: (n, err) => !(err instanceof ApiError && err.status === 404) && n < 2,
  })
  const fetchPage = (page: number, perPage: number, s: GridScope | undefined) =>
    unwrap<OptionsPage>(api.GET("/api/v1/cameras/options", {
      params: { query: { enabled: true, limit: perPage, offset: (page - 1) * perPage, ...scopeParams(s) } },
    }))
  return { total: count.data?.total, error: count.error, fetchPage }
}

/**
 * The Live page; with `screen` it is a pop-out Live window (docs/CUSTOM_GRID_PLAN.md §11): no menu, its own grid.
 * `away`: the page is kept alive but hidden after leaving Live (KeptLive, docs/LIVE_PAUSE_RESUME_PLAN.md): tiles
 * pause, the main-stream view closes and a running tour stops (as on the desktop).
 */
export function LivePage({ screen, away = false }: { screen?: { slot: number }; away?: boolean } = {}) {
  const { can, enabled: authEnabled, user } = useAuth()
  const { settings } = useSettings()
  const isMobile = useMediaQuery("(max-width: 767px)") && !screen
  const [screenFirst] = useState(() => (screen ? screenStart() : null))
  const [desktopState, setDesktopState] = useState<LiveState>(() => screenFirst?.state ?? readState(localStorage, STORAGE_KEY, "2x2"))
  const [mobileState, setMobileState] = useState<LiveState>(() => readState(localStorage, MOBILE_STORAGE_KEY, "1"))
  const state = isMobile ? mobileState : desktopState
  // custom layouts and views: per browser and per signed-in user (docs/CUSTOM_GRID_PLAN.md D1)
  const userKey = authEnabled && user?.id ? String(user.id) : null
  const [customLayouts, setCustomLayouts] = useState<GridLayout[]>(() => readLayouts(localStorage, userKey))
  const [views, setViews] = useState<SavedView[]>(() => readViews(localStorage, userKey))
  const [lastTour, setLastTour] = useState<TourSettings>(() => readTour(localStorage, userKey))
  useEffect(() => {
    setCustomLayouts(readLayouts(localStorage, userKey))
    setViews(readViews(localStorage, userKey))
    setLastTour(readTour(localStorage, userKey))
  }, [userKey])
  // another window (pop-out or main) saved layouts, views or the last tour: read them again
  useEffect(() => {
    const reread = (event: StorageEvent) => {
      if (!event.key?.startsWith("shah-nvr.live.")) return
      if (event.key.includes(".layouts")) setCustomLayouts(readLayouts(localStorage, userKey))
      else if (event.key.includes(".views")) setViews(readViews(localStorage, userKey))
      else if (event.key.includes(".tour")) setLastTour(readTour(localStorage, userKey))
    }
    window.addEventListener("storage", reread)
    return () => window.removeEventListener("storage", reread)
  }, [userKey])
  const [editor, setEditor] = useState<{ editing: GridLayout | null } | null>(null)
  const layout = findLayout(state.layoutId, customLayouts, FALLBACK_LAYOUT_ID)
  const perPage = layout.tiles.length
  const [selected, setSelected] = useState(0)
  const [protocol, setProtocol] = useState<LiveProtocol>(settings.liveProtocol)
  const [search, setSearch] = useState("")
  const [fullscreenCam, setFullscreenCam] = useState<number | null>(null)
  const [startFrame, setStartFrame] = useState<HTMLCanvasElement | null>(null)
  const [cameraPicker, setCameraPicker] = useState(false)
  const gridRef = useRef<HTMLDivElement>(null)
  const { api } = useCentral()
  const navigate = useNavigate()
  const [tab, setTabNow] = useState<SidebarTab>(() => {
    const t = readStored<string>(SIDEBAR_TAB_KEY, "groups")
    return t === "all" || t === "locations" ? t : "groups"
  })
  const hasLocations = (useHierarchySchema().data?.levels.length ?? 0) > 0
  const locationExpanded = useTreeExpanded("shah-nvr.live.locations.expanded")
  const setTab = (t: SidebarTab) => {
    setTabNow(t)
    writeStored(SIDEBAR_TAB_KEY, t)
  }
  const treeExpanded = useTreeExpanded("shah-nvr.live.groups.expanded")

  const save = useCallback((next: LiveState) => {
    if (screen) {
      setDesktopState(next)
      writeState(sessionStorage, SCREEN_KEY, next)
    } else if (isMobile) {
      setMobileState(next)
      writeState(localStorage, MOBILE_STORAGE_KEY, next)
    } else {
      setDesktopState(next)
      writeState(localStorage, STORAGE_KEY, next)
    }
  }, [isMobile, screen])

  // camera tour (Phase 2): the grid shows the next cameras every N seconds; a user change of the grid stops it
  const tour = useTour({
    tiles: perPage,
    hold: fullscreenCam != null,
    apply: (ids) => {
      const tiles: (number | null)[] = Array(16).fill(null)
      ids.slice(0, 16).forEach((id, i) => { tiles[i] = id })
      save({ ...state, tiles, page: undefined })
    },
  })
  const startTour = (s: TourSettings, tilesPerPage = perPage) => {
    setLastTour(s)
    writeTour(localStorage, userKey, s)
    setSelected(0)
    tour.start(s, tilesPerPage)
  }
  /** the operator used the grid: a running tour pauses (if its setting says so) */
  const touchTour = () => { if (tour.running) tour.touch() }
  // a pop-out keeps its running tour in its own sessionStorage (F5), and starts the one it was given
  useEffect(() => {
    if (!screen) return
    try {
      if (tour.running && tour.settings) sessionStorage.setItem(SCREEN_TOUR_KEY, JSON.stringify(tour.settings))
      else sessionStorage.removeItem(SCREEN_TOUR_KEY)
    } catch {
      /* ignore */
    }
  }, [screen, tour.running, tour.settings])
  const firstTourStarted = useRef(false)
  useEffect(() => {
    if (firstTourStarted.current || !screenFirst?.tour) return
    firstTourStarted.current = true
    startTour(screenFirst.tour)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, with the grid the window was given
  }, [])

  const pickLayout = (layoutId: string) => {
    tour.stop()
    save({ ...state, layoutId, page: undefined, viewId: undefined })
  }
  const saveLayouts = (list: GridLayout[]) => {
    setCustomLayouts(list)
    writeLayouts(localStorage, userKey, list)
  }
  const saveViews = (list: SavedView[]) => {
    setViews(list)
    writeViews(localStorage, userKey, list)
  }
  const openView = (v: SavedView) => {
    save(stateFromView(v))
    setSelected(0)
    if (v.tour) startTour(v.tour, findLayout(v.layoutId, customLayouts, FALLBACK_LAYOUT_ID).tiles.length)
    else tour.stop()
  }

  const visible = state.tiles.slice(0, perPage)

  // ---- pop-out windows (Phase 3)
  const screens = useScreens()
  const allowedWindows = settings.liveExtraWindows
  const canPopOut = !screen && !isMobile && allowedWindows > 0 && screens.available
  const atCap = screens.open >= allowedWindows
  const playing = visible.filter((id) => id != null).length
  const currentView = views.find((v) => v.id === state.viewId)
  const windowName = currentView?.name ?? layout.name
  useEffect(() => {
    if (screen) {
      setPopoutInfo(playing, windowName)
      document.title = screenTitle(screen.slot, windowName)
    } else {
      setMainTiles(away ? 0 : playing)
    }
  }, [screen, playing, windowName, away])
  useEffect(() => (screen ? undefined : () => setMainTiles(0)), [screen])
  const handGrid = (): HandedGrid => ({ state, tour: tour.running ? tour.settings : null })
  const openInWindow = async (grid: HandedGrid, move: boolean) => {
    const r = await popOut(grid, allowedWindows)
    if (!r.ok) {
      if (r.reason === "blocked") toast.error("The browser blocked the new window", { description: "Allow pop-ups for this site, then try again." })
      else if (r.reason === "cap") toast.info(`All ${allowedWindows} extra Live windows are open`, { description: "Close one, or allow more in Settings." })
      else toast.error("This browser cannot open Live windows")
      return
    }
    if (move) {
      // the grid moves (D9): this window is left empty, so no camera plays twice by accident
      tour.stop()
      save({ ...state, tiles: Array(16).fill(null), page: undefined, viewId: undefined, scope: undefined })
    }
    toast.success(`Opened Live ${r.slot}`, { description: "Drag that window to the other monitor." })
  }
  // the main window takes a grid back from a pop-out, but only into an empty grid
  const takeBackRef = useRef<(grid: HandedGrid) => boolean>(() => false)
  takeBackRef.current = (grid) => {
    if (visible.some((id) => id != null)) return false
    const next = migrateState(grid.state, "2x2")
    save(next)
    setSelected(0)
    const t = cleanTour(grid.tour)
    if (t) startTour(t, findLayout(next.layoutId, customLayouts, FALLBACK_LAYOUT_ID).tiles.length)
    else tour.stop()
    toast.info("A Live window moved back here")
    return true
  }
  useEffect(() => {
    if (screen) return
    onGridBack((grid) => takeBackRef.current(grid))
    return () => onGridBack(null)
  }, [screen])
  const backToMain = async () => {
    if (await sendBack(handGrid())) window.close()
    else toast.error("The main window can't take this grid", { description: "Open Live there and clear its grid first, or just close this window." })
  }
  const [sidebarOpen, setSidebarOpen] = useState(!screen)
  // one PTZ panel in the whole app (D12): a panel opened in another window hides this one
  const [ptzHidden, setPtzHidden] = useState(false)
  useEffect(() => onRemotePtz(() => setPtzHidden(true)), [])
  const leftLive = useRef(away)
  useEffect(() => { // left Live (page kept alive): close the main-stream view, stop a tour
    if (away === leftLive.current) return
    leftLive.current = away
    if (!away) return
    setFullscreenCam(null)
    if (tour.running) tour.stop()
  }, [away, tour])
  // phones: one column for "1", else two equal columns that scroll (spans are ignored on a small screen)
  const mobileCols = layout.id === "1" ? 1 : 2
  // Only the cameras on screen are loaded in full (never the whole camera list).
  const tileCameras = useCamerasByIds(visible.filter((id): id is number => id != null))
  const byId = useMemo(() => new Map((tileCameras.data ?? []).map((c) => [c.id, c])), [tileCameras.data])
  const query = useDebounced(search).trim()
  const searching = query !== ""
  // the flat list only loads when it is shown (All tab, or a search)
  const options = useCameraOptions(query, { active: tab === "all" || searching })
  const optionRows = useMemo(() => options.data?.pages.flatMap((p) => p.items) ?? [], [options.data])
  const optionTotal = options.data?.pages[0]?.total
  const grid = useGridPages(state.scope)
  const gridPages = grid.total != null ? pageCount(grid.total, perPage) : null
  const [paging, setPaging] = useState(false)
  const showGridPage = async (page: number, scope: GridScope | undefined = state.scope) => {
    tour.stop()
    let target = page
    if (scopeKey(scope) === scopeKey(state.scope)) {
      if (gridPages == null) return
      target = ((page - 1 + gridPages) % gridPages) + 1 // wraps around: last page › first page
    }
    setPaging(true)
    try {
      const rows = await grid.fetchPage(target, perPage, scope)
      if (rows.total === 0) {
        toast.info(scope ? `No enabled cameras in ${scope.name}` : "No enabled cameras")
        return
      }
      const tiles = Array(16).fill(null)
      rows.items.forEach((c, i) => { tiles[i] = c.id })
      save({ ...state, tiles, page: target, scope })
      setSelected(0)
    } catch (error) {
      toast.error(error instanceof Error ? error.message : String(error))
    } finally {
      setPaging(false)
    }
  }
  // Opened from the map (docs/MAP_M2_PLAN.md §2.4 / §2.6): /live?location=<id>&name=… plays a location,
  // /live?cameras=1,2,3 plays those cameras. The parameters are removed once used.
  const [linkParams, setLinkParams] = useSearchParams()
  const { pathname } = useLocation()
  useEffect(() => {
    if (pathname !== "/live") return
    const loc = Number(linkParams.get("location"))
    const cams = (linkParams.get("cameras") ?? "").split(",").map(Number).filter((n) => Number.isInteger(n) && n > 0)
    if (!loc && !cams.length) return
    setLinkParams({}, { replace: true })
    if (loc) {
      void showGridPage(1, { locationId: loc, name: linkParams.get("name") || "Location" })
    } else {
      tour.stop()
      const tiles = Array(16).fill(null)
      cams.slice(0, 16).forEach((id, i) => { tiles[i] = id })
      // a list from the map (cameras along a route): a grid that shows them all when the current one is too small
      const n = Math.min(cams.length, 16)
      const layoutId = n <= perPage ? state.layoutId : n <= 4 ? "2x2" : n <= 9 ? "3x3" : "4x4"
      save({ ...state, layoutId, viewId: undefined, tiles, page: 1, scope: undefined })
      setSelected(0)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- run once per link
  }, [pathname, linkParams])
  const playGroup = (g: { id: number; name: string }) => {
    setCameraPicker(false)
    void showGridPage(1, { groupId: g.id, name: g.name })
  }
  const playGroupById = async (groupId: number) => {
    try {
      playGroup(await unwrap<GroupDetail>(api.GET("/api/v1/groups/{group_id}", { params: { path: { group_id: groupId } } })))
    } catch (error) {
      toast.error(error instanceof Error ? error.message : String(error))
    }
  }
  const playLocation = (n: { id: number; name: string }) => {
    setCameraPicker(false)
    void showGridPage(1, { locationId: n.id, name: n.name })
  }
  const playLocationById = async (nodeId: number) => {
    try {
      playLocation(await unwrap<LocationNodeDetail>(api.GET("/api/v1/hierarchy/nodes/{node_id}", { params: { path: { node_id: nodeId } } })))
    } catch (error) {
      toast.error(error instanceof Error ? error.message : String(error))
    }
  }
  const revealGroup = (g: CameraGroup) => {
    treeExpanded.open([...revealKeys(g.path), String(g.id)])
    setTab("groups")
    setSearch("")
  }
  // the played group was deleted: back to all cameras
  const scopeGone = !!state.scope && grid.error instanceof ApiError && grid.error.status === 404
  useEffect(() => {
    if (!scopeGone) return
    toast.info(`"${state.scope?.name}" no longer exists: showing all cameras`)
    save({ ...state, scope: undefined, page: undefined })
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only when the scope disappears
  }, [scopeGone])

  const place = (cameraId: number, index?: number) => {
    tour.stop()
    const tiles = [...state.tiles]
    let target = index ?? (visible[selected] == null ? selected : visible.findIndex((t) => t == null))
    if (target < 0) target = selected
    tiles[target] = cameraId
    save({ ...state, tiles, page: undefined })
    setCameraPicker(false)
    setSelected(Math.min(perPage - 1, target + 1))
  }
  const clearTile = (index: number) => {
    touchTour()
    const tiles = [...state.tiles]
    tiles[index] = null
    save({ ...state, tiles })
  }

  const cameraList = (big: boolean) => (
    <CameraOptionList rows={optionRows} total={optionTotal} visible={visible} big={big} onPick={(id) => place(id)}
      loading={options.isLoading} error={options.error} hasMore={!!options.hasNextPage}
      loadingMore={options.isFetchingNextPage} onMore={() => void options.fetchNextPage()} searching={searching} />
  )

  const groupTree = (big: boolean) => (
    <GroupTree
      expanded={treeExpanded}
      showCameras
      showUngrouped
      countMode="online"
      onPickCamera={(c) => place(c.id)}
      dragGroups={!big}
      dragCameras={!big}
      actionsVisible={big}
      cameraBadge={(c) => (visible.includes(c.id) ? <span className="text-[10px] text-primary">on view</span> : null)}
      groupActions={(g) => (
        <>
          <Button variant="ghost" size="icon-sm" title={`Play ${g.name} on the grid`} aria-label={`Play ${g.name}`}
            disabled={g.cameras_total === 0} onClick={() => playGroup(g)}><Play /></Button>
          {!big && !screen && can(Perm.GROUPS_MANAGE) && (
            <Button variant="ghost" size="icon-sm" title="Manage group" aria-label={`Manage ${g.name}`}
              onClick={() => navigate(`/groups?group=${g.id}`)}><Settings2 /></Button>
          )}
        </>
      )}
      emptyText={<>No groups yet. <Link className="text-primary hover:underline" to="/groups">Create groups</Link> or use the All tab.</>}
    />
  )

  const locationTree = (big: boolean) => (
    <LocationTree
      expanded={locationExpanded}
      showCameras
      draggable={!big}
      onPickCamera={(c) => place(c.id)}
      cameraBadge={(c) => (visible.includes(c.id) ? <span className="text-[10px] text-primary">on view</span> : null)}
      actions={(n) => (
        <Button variant="ghost" size="icon-sm" title={`Play ${n.name} on the grid`} aria-label={`Play ${n.name}`}
          disabled={n.cameras_total === 0} onClick={() => playLocation(n)}><Play /></Button>
      )}
      emptyText={<>No locations yet. <Link className="text-primary hover:underline" to="/locations">Set up locations</Link>.</>}
    />
  )

  const sidebarBody = (big: boolean) => (
    searching ? (
      <>
        <GroupSearchResults q={query} big={big} onReveal={revealGroup} onPlay={playGroup} />
        {cameraList(big)}
      </>
    ) : tab === "groups" ? groupTree(big) : tab === "locations" && hasLocations ? locationTree(big) : cameraList(big)
  )

  const sidebarTabs = (
    <ToggleGroup type="single" variant="outline" size="sm" className="w-full" value={tab}
      onValueChange={(v) => v && setTab(v as SidebarTab)}>
      <ToggleGroupItem value="groups" className="flex-1">Groups</ToggleGroupItem>
      {hasLocations && <ToggleGroupItem value="locations" className="flex-1">Locations</ToggleGroupItem>}
      <ToggleGroupItem value="all" className="flex-1">{hasLocations ? "All" : "All cameras"}</ToggleGroupItem>
    </ToggleGroup>
  )

  return (
    <div className={screen ? "flex h-dvh" : "-m-3 flex min-h-full sm:-m-4 lg:-m-5 lg:h-[calc(100dvh-3.5rem)]"}>
      {/* camera list (hidden by default in a pop-out window) */}
      <aside className={cn("hidden w-64 shrink-0 flex-col border-r bg-card/30", sidebarOpen && "md:flex")} data-testid="live-sidebar">
        <div className="p-3">
          <div className="relative">
            <Search className="absolute top-2.5 left-2.5 size-4 text-muted-foreground" />
            <Input className="pl-8" placeholder="Search cameras or groups" value={search} onChange={(e) => setSearch(e.target.value)} />
          </div>
          {!searching && <div className="mt-2">{sidebarTabs}</div>}
        </div>
        <div className="flex-1 overflow-auto px-2 pb-3">{sidebarBody(false)}</div>
      </aside>

      {/* grid */}
      <section className="flex min-w-0 flex-1 flex-col">
        <div className="flex flex-wrap items-center gap-2 border-b px-2 py-2 sm:px-4 sm:py-2.5">
          <Button variant="outline" size="sm" className="md:hidden" onClick={() => setCameraPicker(true)}>
            <CameraIcon className="size-4" /> Cameras
          </Button>
          {screen && (
            <Button variant="outline" size="sm" className="hidden md:inline-flex" data-testid="screen-cameras"
              title={sidebarOpen ? "Hide the camera list" : "Show the camera list (drag cameras onto tiles)"}
              onClick={() => setSidebarOpen((o) => !o)}>
              {sidebarOpen ? <PanelLeftClose className="size-4" /> : <PanelLeftOpen className="size-4" />} Cameras
            </Button>
          )}
          <LayoutPicker current={layout} custom={customLayouts} compact={isMobile} onPick={pickLayout}
            onNew={() => setEditor({ editing: null })} onEdit={(l) => setEditor({ editing: l })} />
          <ViewsMenu
            views={views}
            currentId={state.viewId ?? null}
            tourRunning={tour.running}
            layoutOf={(v) => findLayout(v.layoutId, customLayouts, FALLBACK_LAYOUT_ID)}
            onOpen={openView}
            onOpenNew={canPopOut && !atCap ? (v) => void openInWindow({ state: stateFromView(v), tour: v.tour }, false) : undefined}
            onSave={(name, includeTour) => {
              const r = addView(views, name, state, includeTour ? tour.settings : null)
              if ("error" in r) return r.error
              saveViews(r.list)
              save({ ...state, viewId: r.id })
              toast.success(`View “${name.trim()}” saved`)
              return null
            }}
            onUpdate={(v) => {
              saveViews(updateView(views, v.id, state, tour.running ? tour.settings : undefined))
              toast.success(`View “${v.name}” updated`)
            }}
            onRename={(v, name) => {
              const r = renameView(views, v.id, name)
              if ("error" in r) return r.error
              saveViews(r.list)
              return null
            }}
            onDelete={(v) => {
              saveViews(removeView(views, v.id))
              if (state.viewId === v.id) save({ ...state, viewId: undefined })
            }}
          />
          <Select value={protocol} onValueChange={(v) => setProtocol(v as LiveProtocol)}>
            <SelectTrigger size="sm" className="min-w-0 flex-1 sm:w-48 sm:flex-none">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="auto">Auto (WebRTC → HLS)</SelectItem>
              <SelectItem value="webrtc">WebRTC only</SelectItem>
              <SelectItem value="hls">LL-HLS only</SelectItem>
            </SelectContent>
          </Select>
          {!screen && can(Perm.PLAYBACK) && visible.some((id) => id != null) && (
            <Button variant="outline" size="sm" data-testid="live-to-playback"
              title="Play the recordings of the cameras on this grid (first 6) in sync, from 1 minute ago"
              onClick={() => navigate(playbackLinkFor(visible.filter((id): id is number => id != null), new Date(Date.now() - 60_000)))}>
              <History className="size-4" /> Playback these cameras
            </Button>
          )}
          {state.scope && (
            <span className="flex items-center gap-1 rounded-lg border bg-accent/40 py-0.5 pr-0.5 pl-2 text-xs" title="Grid pages run through this group (and its sub-groups)">
              <Folder className="size-3.5 shrink-0 text-primary/80" />
              <span className="max-w-40 truncate">{state.scope.name}</span>
              <Button variant="ghost" size="icon-sm" aria-label="Stop playing this group"
                onClick={() => save({ ...state, scope: undefined, page: undefined })}><X /></Button>
            </span>
          )}
          <TourControls tour={tour} lastSettings={lastTour} compact={isMobile} hasLocations={hasLocations} onStart={(s) => startTour(s)} />
          {!tour.running && gridPages != null && grid.total! > 0 && (
            <div className="flex items-center gap-0.5 rounded-lg border px-0.5"
              title={state.scope ? `Fill the grid with the next cameras of ${state.scope.name}` : "Fill the grid with the next cameras (by name)"}>
              <Button variant="ghost" size="icon-sm" aria-label="Previous cameras" disabled={paging}
                onClick={() => void showGridPage((state.page ?? 1) - 1)}><ChevronLeft /></Button>
              <span className="min-w-[4.5rem] text-center text-xs tabular-nums text-muted-foreground">
                {paging ? <Loader2 className="mx-auto size-3.5 animate-spin" /> : state.page ? `Page ${state.page} / ${gridPages}` : `${gridPages} pages`}
              </span>
              <Button variant="ghost" size="icon-sm" aria-label="Next cameras" disabled={paging}
                onClick={() => void showGridPage(state.page ? state.page + 1 : 1)}><ChevronRight /></Button>
            </div>
          )}
          <div className="ml-auto flex gap-1 sm:gap-2">
            {canPopOut && (
              <Button variant="outline" size="sm" data-testid="live-pop-out" disabled={atCap}
                title={atCap ? `All ${allowedWindows} extra Live windows are open (Settings → Live on more screens)`
                  : "Move this grid into its own window, for another monitor"}
                onClick={() => void openInWindow(handGrid(), true)}>
                <SquareArrowOutUpRight className="size-4" /> <span className="hidden sm:inline">Pop out</span>
              </Button>
            )}
            <Button variant="outline" size="sm" onClick={() => { tour.stop(); save({ ...state, tiles: Array(16).fill(null), page: undefined }) }}>
              <Trash2 className="size-4" /> <span className="hidden sm:inline">Clear</span>
            </Button>
            <Button variant="outline" size="sm" onClick={() => gridRef.current?.requestFullscreen?.()}>
              <Maximize className="size-4" /> <span className="hidden sm:inline">Fullscreen</span>
            </Button>
            {screen && <ScreenControls gridRef={gridRef} onBack={() => void backToMain()} />}
          </div>
        </div>

        {!state.scope && grid.total === 0 && !searching && (tab === "groups" || optionTotal === 0) ? (
          <div className="p-6">
            <EmptyState icon={CameraIcon} title="No cameras yet">
              Add a camera on the Cameras page, then come back here to watch it live.
            </EmptyState>
          </div>
        ) : (
          <div
            ref={gridRef}
            data-testid="live-grid"
            data-layout={layout.id}
            className="grid min-h-0 flex-1 auto-rows-[minmax(12rem,calc((100vw-0.75rem)*9/16))] content-start gap-1 overflow-y-auto bg-background p-1 md:auto-rows-auto md:overflow-hidden"
            style={isMobile ? { gridTemplateColumns: `repeat(${mobileCols}, minmax(0, 1fr))` }
              : { gridTemplateColumns: `repeat(${layout.cols}, minmax(0, 1fr))`, gridTemplateRows: `repeat(${layout.rows}, minmax(0, 1fr))` }}
          >
            {visible.map((camId, i) => {
              const cam = camId != null ? byId.get(camId) : undefined
              return (
                <div
                  key={i}
                  style={isMobile ? undefined : cssArea(layout.tiles[i])}
                  onClick={() => setSelected(i)}
                  onPointerDown={touchTour}
                  onDragOver={(e) => e.preventDefault()}
                  onDrop={(e) => {
                    const id = Number(e.dataTransfer.getData("text/camera-id"))
                    if (id) place(id, i)
                    const groupId = Number(e.dataTransfer.getData("text/group-id"))
                    if (groupId) void playGroupById(groupId)
                    const locationId = Number(e.dataTransfer.getData("text/location-id"))
                    if (locationId) void playLocationById(locationId)
                  }}
                  className={cn(
                    "relative min-h-0 overflow-hidden rounded-md ring-1 ring-border",
                    selected === i && "ring-2 ring-primary",
                  )}
                >
                  {cam ? (
                    <LiveTile
                      camera={cam}
                      // big tiles (more than a quarter of the grid) play main; smaller ones sub when the camera has it
                      profile={!isBigTile(layout, i) && cam.streams.some((s) => s.profile === "sub") ? "sub" : "main"}
                      protocol={protocol}
                      suspended={fullscreenCam != null || away}
                      onRemove={() => clearTile(i)}
                      onExpand={(video) => {
                        setStartFrame(copyFrame(video)) // the view starts from this tile's frame (plan Phase C)
                        setFullscreenCam(cam.id)
                        setPtzHidden(false)
                        if (cam.has_ptz && can(Perm.PTZ)) announcePtz() // one PTZ panel in the whole app (D12)
                      }}
                    />
                  ) : camId != null && tileCameras.isFetching ? (
                    <div className="grid size-full place-items-center bg-video"><Loading /></div>
                  ) : (
                    <div className="grid size-full place-items-center bg-video text-xs text-muted-foreground">
                      <span className="flex items-center gap-1.5">
                        <Plus className="size-4" /> Click a camera or drop it (or a group) here
                      </span>
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        )}
      </section>

      <LayoutEditor
        open={editor != null}
        onOpenChange={(o) => !o && setEditor(null)}
        editing={editor?.editing ?? null}
        start={layout}
        custom={customLayouts}
        viewsUsing={(id) => viewsUsingLayout(views, id)}
        onSave={(draft) => {
          const r = upsertLayout(customLayouts, draft)
          if ("error" in r) return r.error
          saveLayouts(r.list)
          pickLayout(r.id)
          toast.success(`Layout “${draft.name.trim()}” saved`)
          return null
        }}
        onDelete={(id) => {
          saveLayouts(removeLayout(customLayouts, id))
          if (state.layoutId === id) pickLayout("2x2")
        }}
      />

      <Sheet open={cameraPicker} onOpenChange={setCameraPicker}>
        <SheetContent side="bottom" className="max-h-[82dvh] rounded-t-2xl pb-[env(safe-area-inset-bottom)] md:hidden">
          <SheetHeader className="border-b px-4 pb-3">
            <SheetTitle>Choose a camera</SheetTitle>
            <SheetDescription>Camera will be placed in selected tile {selected + 1}.</SheetDescription>
          </SheetHeader>
          <div className="space-y-2 px-4"><div className="relative"><Search className="absolute top-3 left-3 size-4 text-muted-foreground" /><Input className="h-11 pl-9" placeholder="Search cameras or groups" value={search} onChange={(e) => setSearch(e.target.value)} /></div>{!searching && sidebarTabs}</div>
          <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-4">{sidebarBody(true)}</div>
        </SheetContent>
      </Sheet>

      <Dialog open={fullscreenCam != null} onOpenChange={(o) => !o && setFullscreenCam(null)}>
        <DialogContent className="flex h-dvh max-h-dvh w-screen max-w-none flex-col gap-3 overflow-hidden rounded-none p-3 sm:h-[96dvh] sm:max-h-[96dvh] sm:max-w-[min(96vw,1600px)] sm:rounded-lg sm:p-6">
          <DialogHeader className="shrink-0 pr-10">
            <DialogTitle>{fullscreenCam != null ? byId.get(fullscreenCam)?.name : ""} · main stream</DialogTitle>
          </DialogHeader>
          {fullscreenCam != null && (
            <div className="relative flex min-h-0 flex-1 overflow-hidden">
              <DigitalZoomPlayer key={fullscreenCam} cameraId={fullscreenCam} protocol={protocol} startFrame={startFrame} />
              {byId.get(fullscreenCam)?.has_ptz && can(Perm.PTZ) && !ptzHidden && <PtzOverlay key={`ptz-${fullscreenCam}`} cameraId={fullscreenCam} />}
            </div>
          )}
        </DialogContent>
      </Dialog>
    </div>
  )
}

/** Groups matching the sidebar search (top 8, with their path): click shows it in the tree, ▶ plays it. */
function GroupSearchResults({ q, big, onReveal, onPlay }: {
  q: string
  big: boolean
  onReveal: (g: CameraGroup) => void
  onPlay: (g: CameraGroup) => void
}) {
  const found = useGroupSearch(q, 8)
  const rows = found.data?.items ?? []
  if (rows.length === 0) return null
  return (
    <div className="mb-2 border-b pb-2">
      <div className="px-2.5 pb-1 text-[11px] font-medium tracking-wide text-muted-foreground uppercase">
        Groups{found.data!.total > rows.length ? ` (${rows.length} of ${found.data!.total})` : ""}
      </div>
      {rows.map((g) => (
        <div key={g.id} className={cn("flex items-center gap-1 rounded-md hover:bg-accent", big ? "min-h-12 px-2" : "px-1")}>
          <button type="button" onClick={() => onReveal(g)} title="Show in the group tree"
            className="flex min-w-0 flex-1 items-start gap-2 py-1.5 pl-1.5 text-left text-sm">
            <Folder className="mt-0.5 size-4 shrink-0 text-primary/80" />
            <span className="min-w-0">
              <span className="block truncate">{g.name}</span>
              <span className="block truncate text-[11px] text-muted-foreground">
                {g.path_label}{g.cameras_total ? ` · ${g.online_total}/${g.cameras_total}` : ""}
              </span>
            </span>
          </button>
          <Button variant="ghost" size="icon-sm" aria-label={`Play ${g.name}`} title="Play on the grid"
            disabled={g.cameras_total === 0} onClick={() => onPlay(g)}><Play /></Button>
        </div>
      ))}
    </div>
  )
}

/** Searchable camera list (sidebar and mobile sheet): small rows from the server, 50 at a time. */
function CameraOptionList({
  rows, total, visible, big, onPick, loading, error, hasMore, loadingMore, onMore, searching,
}: {
  rows: CameraOption[]
  total: number | undefined
  visible: (number | null)[]
  big: boolean
  onPick: (id: number) => void
  loading: boolean
  error: unknown
  hasMore: boolean
  loadingMore: boolean
  onMore: () => void
  searching: boolean
}) {
  return (
    <>
      {loading && <Loading />}
      {error != null && <ErrorState error={error} />}
      {rows.map((c) => (
        <button
          key={c.id}
          type="button"
          draggable={!big}
          onDragStart={(e) => e.dataTransfer.setData("text/camera-id", String(c.id))}
          onClick={() => onPick(c.id)}
          disabled={!c.enabled}
          className={cn(
            "flex w-full items-center text-left hover:bg-accent disabled:opacity-50",
            big ? "min-h-12 gap-3 rounded-lg px-3" : "gap-2.5 rounded-md px-2.5 py-2 text-sm",
          )}
          title={big ? undefined : "Click or drag onto a tile"}
        >
          <StatusDot status={c.status} />
          <span className="min-w-0 flex-1">
            <span className="flex min-w-0 items-center gap-1.5"><span className="truncate">{c.name}</span>{c.kind === "mobile" && <FieldBadge state={c.field_state} small />}</span>
            {searching && c.group_path && <span className="block truncate text-[11px] text-muted-foreground">{c.group_path}</span>}
          </span>
          {visible.includes(c.id) && <span className={cn("text-primary", big ? "text-xs" : "text-[10px]")}>on view</span>}
        </button>
      ))}
      {!loading && total === 0 && (
        <div className="p-3 text-sm text-muted-foreground">{searching ? "No cameras match." : "No cameras."}</div>
      )}
      {hasMore && (
        <Button variant="ghost" size="sm" className="mt-1 w-full text-muted-foreground" disabled={loadingMore} onClick={onMore}>
          {loadingMore ? <Loader2 className="size-3.5 animate-spin" /> : `Load more (${rows.length} of ${total})`}
        </Button>
      )}
    </>
  )
}

function DigitalZoomPlayer({ cameraId, protocol, startFrame }: { cameraId: number; protocol: LiveProtocol; startFrame: HTMLCanvasElement | null }) {
  return (
    <DigitalZoom className="min-h-0 w-full flex-1 rounded-md bg-video">
      {(videoStyle) => <LivePlayer cameraId={cameraId} profile="main" protocol={protocol} className="size-full" videoStyle={videoStyle} showRefresh startFrame={startFrame} />}
    </DigitalZoom>
  )
}
