/**
 * Camera tour hook (docs/CUSTOM_GRID_PLAN.md Phase 2, P2.2 / P2.3): a 1 s clock (`tour.ts`), page loading through
 * the camera options list, the next page loaded 10 s ahead (camera rows + live addresses into the query cache), and
 * D7: while the tab is hidden the countdown runs but nothing loads; the due page loads when the tab shows again.
 */

import { useQueryClient } from "@tanstack/react-query"
import { useCallback, useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { unwrap } from "@/api/client"
import { useCentral } from "@/api/queries"
import type { Camera, CameraOption, LiveInfo } from "@/api/types"
import type { Paged } from "@/lib/pager"
import { useSettings } from "@/lib/settings"
import {
  type ClockState, listPage, listTotal, nextPage, pageCount, pause as pauseClock, restart, resume as resumeClock,
  startClock, tick, touch as touchClock, type TourSettings, TOUR_MAX_LIST,
} from "./tour"

interface Prepared {
  page: number
  pages: number
  ids: number[]
}

export interface TourView {
  running: boolean
  settings: TourSettings | null
  page: number
  pages: number
  secondsLeft: number
  paused: "" | "manual" | "use"
  error: string | null
}

const IDLE: TourView = { running: false, settings: null, page: 0, pages: 0, secondsLeft: 0, paused: "", error: null }

export function useTour({ tiles, apply, hold }: {
  /** cameras per page (the layout's tile count) */
  tiles: number
  /** show these cameras on the grid (in tile order) */
  apply: (ids: number[]) => void
  /** something covers the grid (main-stream dialog): counts as using it while true */
  hold: boolean
}) {
  const { url, api } = useCentral()
  const { settings: appSettings } = useSettings()
  const queryClient = useQueryClient()
  const [view, setView] = useState<TourView>(IDLE)
  const run = useRef<{
    settings: TourSettings
    tiles: number
    clock: ClockState
    page: number
    pages: number
    prepared: Prepared | null
    /** hand-picked list: which cameras are online this loop (null = no filter) */
    online: number[] | null
    failures: number
    /** a switch came due while the tab was hidden */
    pending: boolean
    loading: boolean
    error: string | null
    token: number
  } | null>(null)
  const applyRef = useRef(apply)
  const holdRef = useRef(hold)
  useEffect(() => {
    applyRef.current = apply
    holdRef.current = hold
  })

  const publish = useCallback(() => {
    const r = run.current
    setView(r ? { running: true, settings: r.settings, page: r.page, pages: r.pages, secondsLeft: r.clock.secondsLeft,
      paused: r.clock.paused, error: r.error } : IDLE)
  }, [])

  /** Camera ids of one page (and the loop's total), from central. */
  const fetchPage = useCallback(async (s: TourSettings, perPage: number, page: number, online: number[] | null) => {
    if (s.source === "list") {
      const ids = s.ids ?? []
      let on = online
      if (s.skipOffline && (page === 1 || on == null)) {
        const rows = await unwrap<Paged<CameraOption>>(api.GET("/api/v1/cameras/options", {
          params: { query: { ids: ids.join(","), online: true, enabled: true, limit: TOUR_MAX_LIST } },
        }))
        on = rows.items.map((c) => c.id)
      }
      const total = listTotal(ids, on)
      const pages = pageCount(total, perPage)
      return { ids: listPage(ids, on, Math.min(page, Math.max(1, pages)), perPage), pages, online: on }
    }
    const scope = s.source === "group" ? { group_id: s.groupId!, recursive: true }
      : s.source === "location" ? { location_node_id: s.locationId! } : {}
    const rows = await unwrap<Paged<CameraOption>>(api.GET("/api/v1/cameras/options", {
      params: { query: { enabled: true, limit: perPage, offset: (page - 1) * perPage, ...(s.skipOffline ? { online: true } : {}), ...scope } },
    }))
    return { ids: rows.items.map((c) => c.id), pages: pageCount(rows.total, perPage), online: null }
  }, [api])

  /** Fill the query cache for a page: camera rows (same key as the grid) and each camera's live addresses. */
  const warm = useCallback((ids: number[]) => {
    if (ids.length === 0) return
    const key = [...new Set(ids)].sort((a, b) => a - b).join(",")
    void queryClient.prefetchQuery({
      queryKey: [url, "cameras", "ids", key],
      queryFn: async () => (await unwrap<Paged<Camera>>(api.GET("/api/v1/cameras", { params: { query: { ids: key, limit: 200 } } }))).items,
    })
    const access = appSettings.nodeAccess === "lan" ? "lan" : "public"
    for (const id of ids) {
      void queryClient.prefetchQuery({
        queryKey: [url, "live", id, access],
        queryFn: () => unwrap<LiveInfo>(api.GET("/api/v1/cameras/{camera_id}/live", {
          params: { path: { camera_id: id }, query: { access } },
        })),
      })
    }
  }, [api, url, queryClient, appSettings.nodeAccess])

  /** Load (or take the prepared) page `page` and show it. */
  const show = useCallback(async (page: number) => {
    const r = run.current
    if (!r || r.loading) return
    const token = r.token
    r.loading = true
    try {
      let target = r.prepared && r.prepared.page === page ? r.prepared : null
      if (!target || page === 1) {
        // page 1 starts a loop: read the total (and who is online) again
        const got = await fetchPage(r.settings, r.tiles, page, page === 1 ? null : r.online)
        if (run.current?.token !== token) return
        r.online = got.online
        target = { page: Math.min(page, Math.max(1, got.pages)), pages: got.pages, ids: got.ids }
      }
      if (target.pages === 0) {
        toast.info(r.settings.skipOffline ? "Tour stopped: no online cameras to show" : "Tour stopped: no cameras to show")
        run.current = null
        publish()
        return
      }
      r.page = target.page
      r.pages = target.pages
      r.prepared = null
      r.failures = 0
      r.error = null
      applyRef.current(target.ids)
      publish()
    } catch (error) {
      if (run.current?.token !== token) return
      r.failures += 1
      if (r.failures >= 2) r.error = "Tour: can't load the next cameras, retrying"
      publish()
      if (r.failures < 2) console.warn("[tour] page load failed", error)
    } finally {
      if (run.current?.token === token) r.loading = false
    }
  }, [fetchPage, publish])

  const prepare = useCallback(async () => {
    const r = run.current
    if (!r || document.hidden || r.pages === 0) return
    const token = r.token
    const page = nextPage(r.page, r.pages)
    if (page === 1) return // a new loop re-reads the total at the switch
    try {
      const got = await fetchPage(r.settings, r.tiles, page, r.online)
      if (run.current?.token !== token) return
      r.prepared = { page, pages: got.pages, ids: got.ids }
      warm(got.ids)
    } catch {
      /* tried again at the switch */
    }
  }, [fetchPage, warm])

  // the 1 s clock
  useEffect(() => {
    if (!view.running) return
    const timer = window.setInterval(() => {
      const r = run.current
      if (!r) return
      if (holdRef.current) r.clock = touchClock(r.clock)
      const { clock, due } = tick(r.clock)
      r.clock = clock
      if (due === "prefetch") void prepare()
      if (due === "switch") {
        const page = r.pages ? nextPage(r.page, r.pages) : 1 // the first page never loaded: try again
        if (document.hidden) {
          // D7: only the page number moves on; it loads when the tab shows again
          r.page = page
          r.prepared = null
          r.pending = true
        } else void show(page)
      }
      publish()
    }, 1000)
    return () => window.clearInterval(timer)
  }, [view.running, prepare, show, publish])

  useEffect(() => {
    const onVisible = () => {
      const r = run.current
      if (!r || document.hidden || !r.pending) return
      r.pending = false
      void show(r.page)
    }
    document.addEventListener("visibilitychange", onVisible)
    return () => document.removeEventListener("visibilitychange", onVisible)
  }, [show])

  const start = useCallback((s: TourSettings, perPage: number = tiles) => {
    run.current = { settings: s, tiles: perPage, clock: startClock(s.seconds, s.pauseOnUse), page: 0, pages: 0, prepared: null,
      online: null, failures: 0, pending: false, loading: false, error: null, token: (run.current?.token ?? 0) + 1 }
    publish()
    void show(1)
  }, [tiles, show, publish])

  const stop = useCallback(() => {
    if (!run.current) return
    run.current = null
    publish()
  }, [publish])

  const control = useCallback((fn: (c: ClockState) => ClockState) => {
    const r = run.current
    if (!r) return
    r.clock = fn(r.clock)
    publish()
  }, [publish])

  /** ⏭ / ‹ ›: jump a page and restart the countdown. */
  const step = useCallback((delta: 1 | -1) => {
    const r = run.current
    if (!r || r.pages === 0) return
    r.clock = restart(r.clock)
    const page = delta === 1 ? nextPage(r.page, r.pages) : r.page <= 1 ? r.pages : r.page - 1
    void show(page)
  }, [show])

  return {
    ...view,
    start,
    stop,
    pause: useCallback(() => control(pauseClock), [control]),
    resume: useCallback(() => control(resumeClock), [control]),
    touch: useCallback(() => control(touchClock), [control]),
    next: useCallback(() => step(1), [step]),
    prev: useCallback(() => step(-1), [step]),
  }
}

export type Tour = ReturnType<typeof useTour>
