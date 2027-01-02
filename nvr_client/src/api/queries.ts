import { keepPreviousData, useInfiniteQuery, useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query"
import { useRef } from "react"
import { toast } from "sonner"
import { accessToken, centralInit } from "@/lib/auth/session"
import { onvifErrorText } from "@/lib/onvif"
import { type NodeAccess, selectedNodeAccess, useNodeAccessMap } from "@/lib/nodeAccess"
import type { Paged } from "@/lib/pager"
import { useSettings } from "@/lib/settings"
import { ApiError, cancelExport, centralClient, createExport, listExports, nodeClient, nodeGet, unwrap } from "./client"
import type {
  EvidenceKey,
  LicenseInfo, VersionInfo,
  ExportPackage,
  ExportPackageDetail,
  PackageCreate,
  PackageEstimate,
  CameraEventsApply,
  ExtVideoCollectionDetail,
  ExtVideoCollectionPage,
  ExtVideoItem,
  ExtVideoLink,
  ExtVideoStatus,
  ExtVideoVaJob,
  ExtVideoVaMeetingIn,
  ExtVideoVaStatus,
  FieldBroadcastDetail,
  FieldBroadcastPage,
  FieldJob,
  FieldStatus,
  IntegrationTest,
  RuntimeEntry,
  RuntimeSettings,
  CertDetails,
  HierarchySchema,
  MapConfig,
  MapActivity,
  MapEvent,
  MapGeoPlace,
  MapFeatures,
  HierarchyTemplate,
  ImportResult,
  LocationNode,
  LocationNodeCreate,
  LocationNodeDetail,
  LocationNodeUpdate,
  Placement,
  PlacementIn,
  SchemaPlan,
  CameraEventsProbe,
  Assignment,
  AssignmentHistory,
  BackfillConfig,
  BackfillConfigUpdate,
  BackfillJob,
  BackfillJobCreate,
  BackfillProbe,
  Bookmark,
  BookmarkCreate,
  BookmarkUpdate,
  NvrEvent,
  NvrEventCreate,
  AlertPage,
  Camera,
  CameraCreate,
  CameraOption,
  CameraUpdate,
  CameraGroup,
  ClusterHealth,
  AccessGrants,
  AccessGrantsIn,
  ApiClient,
  ApiClientIn,
  ApiClientKey,
  ApiClientUpdate,
  ApiClientUsageRow,
  DuplicateName,
  AccessSubjects,
  AccessSummary,
  AuditEvent,
  GroupCreate,
  GroupDetail,
  GroupUpdate,
  LiveInfo,
  LocalSegment,
  MediaNode,
  MtxPath,
  NodeAssignment,
  NodeLogs,
  NodeStatus,
  NodeUpdate,
  OnvifCameraCreate,
  OnvifClock,
  OnvifDeviceIn,
  OnvifDeviceState,
  OnvifDiscovered,
  OnvifNtpIn,
  OnvifProbe,
  OnvifServer,
  OnvifServerUpdate,
  RecordingSchedule,
  ScheduleApply,
  ScheduleIn,
  ScheduleUpdate,
  SiteTime,
  StreamAdd,
  StorageVolume,
  StreamUpdate,
  Timeline,
  ExportCreate,
  ExportJob,
  VolumeCreate,
  VolumeUpdate,
} from "./types"

/** Central client + polling interval bound to the current settings. */
export function useCentral() {
  const { settings } = useSettings()
  return { url: settings.centralUrl, api: centralClient(settings.centralUrl), poll: settings.pollSeconds * 1000 }
}

// ================================================================ central: reads

export function useClusterHealth() {
  const { url, api, poll } = useCentral()
  return useQuery({
    queryKey: [url, "cluster-health"],
    queryFn: () => unwrap<ClusterHealth>(api.GET("/api/v1/cluster/health")),
    refetchInterval: poll,
    retry: 1,
  })
}

export function useNodes(refetchMs?: number) {
  const { url, api, poll } = useCentral()
  return useQuery({
    queryKey: [url, "nodes"],
    queryFn: () => unwrap<MediaNode[]>(api.GET("/api/v1/nodes")),
    refetchInterval: refetchMs ?? poll,
  })
}

export function useNode(nodeId: number, refetchMs?: number) {
  const { url, api, poll } = useCentral()
  return useQuery({
    queryKey: [url, "nodes", nodeId],
    queryFn: () => unwrap<MediaNode>(api.GET("/api/v1/nodes/{node_id}", { params: { path: { node_id: nodeId } } })),
    refetchInterval: refetchMs ?? poll,
  })
}

export function useOnvifServer(nodeId: number, refetchMs = 5000) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "onvif-server", nodeId],
    queryFn: () => unwrap<OnvifServer>(api.GET("/api/v1/nodes/{node_id}/onvif-server", { params: { path: { node_id: nodeId } } })),
    refetchInterval: refetchMs,
  })
}

/** Camera group filter of the camera lists: directly in a group, in its whole subtree, or in no group. */
export interface CameraScope {
  groupId?: number
  ungrouped?: boolean
  recursive?: boolean
  /** location hierarchy: at this location or anywhere below it */
  locationNodeId?: number
  /** on no location */
  unplaced?: boolean
  /** with locationNodeId: only cameras on that location itself, not below it */
  locationDirect?: boolean
}

const scopeQuery = (s: CameraScope) => ({
  group_id: s.groupId, ungrouped: s.ungrouped || undefined, recursive: s.recursive || undefined,
  location_node_id: s.locationNodeId, unplaced: s.unplaced || undefined, location_direct: s.locationDirect || undefined,
})

export interface CameraQuery extends CameraScope {
  q?: string
  enabled?: boolean
  nodeId?: number
  status?: Camera["streams"][number]["status"]
  limit: number
  offset: number
}

/** One page of full camera rows (Cameras page, node ONVIF tab). Keys start with [url, "cameras"], so every
 *  camera mutation still refreshes them. */
export function usePagedCameras(params: CameraQuery, enabled = true) {
  const { url, api, poll } = useCentral()
  const query = {
    q: params.q || undefined, enabled: params.enabled, node_id: params.nodeId, status: params.status,
    limit: params.limit, offset: params.offset, ...scopeQuery(params),
  }
  return useQuery({
    queryKey: [url, "cameras", "page", query],
    enabled,
    placeholderData: keepPreviousData,
    queryFn: () => unwrap<Paged<Camera>>(api.GET("/api/v1/cameras", { params: { query } })),
    refetchInterval: poll,
  })
}

/** Full rows for just these cameras (live tiles, the bulk-encoder list). Max 200 ids. */
export function useCamerasByIds(ids: number[]) {
  const { url, api, poll } = useCentral()
  const key = [...new Set(ids)].sort((a, b) => a - b).join(",")
  return useQuery({
    queryKey: [url, "cameras", "ids", key],
    enabled: key !== "",
    placeholderData: keepPreviousData,
    queryFn: async () =>
      (await unwrap<Paged<Camera>>(api.GET("/api/v1/cameras", { params: { query: { ids: key, limit: 200 } } }))).items,
    refetchInterval: poll,
  })
}

export const CAMERA_OPTIONS_PAGE = 50

const nextOffset = (last: Paged<unknown>) =>
  last.offset + last.items.length < last.total ? last.offset + last.items.length : undefined

/** Small searchable camera rows for pickers and the live sidebar, loaded 50 at a time ("Load more").
 *  `scope` limits it to a camera group (the group tree); `poll` keeps status dots fresh; `active: false` waits. */
export function useCameraOptions(
  q: string,
  opts: { enabled?: boolean; nodeId?: number; scope?: CameraScope; poll?: boolean; active?: boolean } = {},
) {
  const { url, api, poll } = useCentral()
  const query = {
    q: q.trim() || undefined, enabled: opts.enabled, node_id: opts.nodeId, limit: CAMERA_OPTIONS_PAGE,
    ...scopeQuery(opts.scope ?? {}),
  }
  return useInfiniteQuery({
    queryKey: [url, "cameras", "options", query],
    enabled: opts.active ?? true,
    initialPageParam: 0,
    placeholderData: opts.scope ? undefined : keepPreviousData,
    queryFn: ({ pageParam }) =>
      unwrap<Paged<CameraOption>>(api.GET("/api/v1/cameras/options", { params: { query: { ...query, offset: pageParam } } })),
    getNextPageParam: nextOffset,
    refetchInterval: opts.poll ? poll : undefined,
  })
}

/** One page of camera picker rows for a table (Groups page: cameras of a group, "Add cameras" dialog). */
export function useCameraOptionsPage(params: { q?: string; scope: CameraScope; limit: number; offset: number }) {
  const { url, api, poll } = useCentral()
  const query = { q: params.q?.trim() || undefined, limit: params.limit, offset: params.offset, ...scopeQuery(params.scope) }
  return useQuery({
    queryKey: [url, "cameras", "options", "page", query],
    placeholderData: keepPreviousData,
    queryFn: () => unwrap<Paged<CameraOption>>(api.GET("/api/v1/cameras/options", { params: { query } })),
    refetchInterval: poll,
  })
}

// ---------------------------------------------------------------- camera groups (lazy tree)

export const GROUP_PAGE = 50

/** Direct sub-groups of one group (or the top level), 50 at a time. Only mounted (= expanded) tree nodes poll. */
export function useGroupChildren(parentId: number | null, active = true) {
  const { url, api, poll } = useCentral()
  return useInfiniteQuery({
    queryKey: [url, "groups", "children", parentId],
    enabled: active,
    initialPageParam: 0,
    queryFn: ({ pageParam }) => unwrap<Paged<CameraGroup>>(api.GET("/api/v1/groups", {
      params: { query: { parent_id: parentId ?? undefined, limit: GROUP_PAGE, offset: pageParam } },
    })),
    getNextPageParam: nextOffset,
    refetchInterval: poll,
  })
}

/** One page of sub-groups for a table (Groups page). */
export function useGroupPage(parentId: number | null, limit: number, offset: number) {
  const { url, api, poll } = useCentral()
  return useQuery({
    queryKey: [url, "groups", "page", parentId, limit, offset],
    placeholderData: keepPreviousData,
    queryFn: () => unwrap<Paged<CameraGroup>>(api.GET("/api/v1/groups", {
      params: { query: { parent_id: parentId ?? undefined, limit, offset } },
    })),
    refetchInterval: poll,
  })
}

export function useGroup(groupId: number | null) {
  const { url, api, poll } = useCentral()
  return useQuery({
    queryKey: [url, "groups", "one", groupId],
    enabled: groupId != null,
    queryFn: () => unwrap<GroupDetail>(api.GET("/api/v1/groups/{group_id}", { params: { path: { group_id: groupId! } } })),
    refetchInterval: poll,
    retry: (count, err) => !(err instanceof ApiError && err.status === 404) && count < 2,
  })
}

/** Groups whose name matches, anywhere in the tree (with their full path label). */
export function useGroupSearch(q: string, limit = 20) {
  const { url, api } = useCentral()
  const term = q.trim()
  return useQuery({
    queryKey: [url, "groups", "search", term, limit],
    enabled: term !== "",
    placeholderData: keepPreviousData,
    queryFn: () => unwrap<Paged<CameraGroup>>(api.GET("/api/v1/groups/search", { params: { query: { q: term, limit } } })),
  })
}

/** Camera alerts built by central (danger first). Node alerts are still built in the dashboard. */
export function useAlerts(params: { level?: "danger" | "warning"; limit: number; offset: number }) {
  const { url, api, poll } = useCentral()
  return useQuery({
    queryKey: [url, "cluster-alerts", params],
    placeholderData: keepPreviousData,
    queryFn: () => unwrap<AlertPage>(api.GET("/api/v1/cluster/alerts", { params: { query: params } })),
    refetchInterval: poll,
  })
}

export function useCamera(cameraId: number, enabled = true) {
  const { url, api, poll } = useCentral()
  return useQuery({
    queryKey: [url, "cameras", cameraId],
    enabled,
    queryFn: () =>
      unwrap<Camera>(api.GET("/api/v1/cameras/{camera_id}", { params: { path: { camera_id: cameraId } } })),
    refetchInterval: poll,
  })
}

/** Several cameras by id (synchronized playback: names and recorded profiles), sharing useCamera's cache. */
export function useCamerasById(cameraIds: number[]) {
  const { url, api } = useCentral()
  return useQueries({
    queries: cameraIds.map((cameraId) => ({
      queryKey: [url, "cameras", cameraId],
      staleTime: 60_000,
      queryFn: () => unwrap<Camera>(api.GET("/api/v1/cameras/{camera_id}", { params: { path: { camera_id: cameraId } } })),
    })),
  })
}

/**
 * Signed media token for node URLs the app builds itself (timeline thumbnails, MP4 downloads). null while the
 * server's MEDIA_AUTH is off, so URLs stay as before. Refreshed well before its 2 h lifetime ends.
 */
export function useMediaToken(cameraIds: number[] | "*" | null): string | null {
  const { url, api } = useCentral()
  const key = cameraIds === "*" ? "*" : (cameraIds ?? []).slice().sort((a, b) => a - b).join(",")
  const q = useQuery({
    queryKey: [url, "media-token", key],
    enabled: !!key,
    queryFn: () => unwrap<{ token: string | null; expires_at: string | null }>(
      api.GET("/api/v1/media/token", { params: { query: { camera_ids: key } } })),
    staleTime: 60 * 60_000,
    refetchInterval: 60 * 60_000,
    retry: 1,
  })
  return q.data?.token ?? null
}

export function useLive(cameraId: number | null) {
  const { url, api } = useCentral()
  const { settings } = useSettings()
  const nodes = useNodes(30_000)
  const detected = useNodeAccessMap(nodes.data ?? [])
  const primaryAccess = settings.nodeAccess === "lan" ? "lan" : "public"
  const primary = useQuery({
    queryKey: [url, "live", cameraId, primaryAccess],
    enabled: cameraId != null,
    queryFn: () =>
      unwrap<LiveInfo>(api.GET("/api/v1/cameras/{camera_id}/live", {
        params: { path: { camera_id: cameraId! }, query: { access: primaryAccess } },
      })),
    refetchInterval: 15_000, // picks up a new owner after failover
    retry: false,
  })
  const node = nodes.data?.find((candidate) => candidate.id === primary.data?.node_id)
  const resolvedAccess = node ? selectedNodeAccess(node, settings.nodeAccess, detected.data) : primaryAccess
  const alternate = useQuery({
    queryKey: [url, "live", cameraId, resolvedAccess],
    enabled: cameraId != null && !!primary.data && resolvedAccess !== primaryAccess,
    queryFn: () =>
      unwrap<LiveInfo>(api.GET("/api/v1/cameras/{camera_id}/live", {
        params: { path: { camera_id: cameraId! }, query: { access: resolvedAccess } },
      })),
    refetchInterval: 15_000,
    retry: false,
  })
  return resolvedAccess !== primaryAccess && (alternate.data || alternate.error) ? alternate : primary
}

/** The lan/public choice for a camera's assigned node, matching how useLive resolves it. */
export function useResolvedAccess(cameraId: number | null): NodeAccess {
  const { settings } = useSettings()
  const nodes = useNodes(30_000)
  const detected = useNodeAccessMap(nodes.data ?? [])
  const live = useLive(cameraId)
  const node = nodes.data?.find((candidate) => candidate.id === live.data?.node_id)
  const fallback: NodeAccess = settings.nodeAccess === "lan" ? "lan" : "public"
  return node ? selectedNodeAccess(node, settings.nodeAccess, detected.data) : fallback
}

export function useTimeline(cameraId: number | null, profile: string, start: Date, end: Date, refetchMs = 30_000) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "timeline", cameraId, profile, start.toISOString(), end.toISOString()],
    enabled: cameraId != null,
    placeholderData: keepPreviousData,
    queryFn: () =>
      unwrap<Timeline>(
        api.GET("/api/v1/cameras/{camera_id}/recordings", {
          params: {
            path: { camera_id: cameraId! },
            query: { profile, start: start.toISOString(), end: end.toISOString() },
          },
        }),
      ),
    refetchInterval: refetchMs,
  })
}

/** Day timelines of several cameras (synchronized playback): one query each, same keys as useTimeline. */
export function useTimelines(cameraIds: number[], profile: string, start: Date, end: Date, refetchMs = 30_000) {
  const { url, api } = useCentral()
  return useQueries({
    queries: cameraIds.map((cameraId) => ({
      queryKey: [url, "timeline", cameraId, profile, start.toISOString(), end.toISOString()],
      placeholderData: keepPreviousData,
      refetchInterval: refetchMs,
      queryFn: () =>
        unwrap<Timeline>(
          api.GET("/api/v1/cameras/{camera_id}/recordings", {
            params: { path: { camera_id: cameraId }, query: { profile, start: start.toISOString(), end: end.toISOString() } },
          }),
        ),
    })),
  })
}

export function useBackfill(cameraId: number, enabled = true) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "backfill", cameraId],
    enabled,
    queryFn: () => unwrap<BackfillConfig>(api.GET("/api/v1/cameras/{camera_id}/backfill", {
      params: { path: { camera_id: cameraId } },
    })),
  })
}

export function useBackfillJobs(cameraId: number, enabled = true, page = { limit: 10, offset: 0 }) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "backfill-jobs", cameraId, page],
    enabled,
    placeholderData: keepPreviousData,
    queryFn: () => unwrap<Paged<BackfillJob>>(api.GET("/api/v1/cameras/{camera_id}/backfill/jobs", {
      params: { path: { camera_id: cameraId }, query: page },
    })),
    refetchInterval: 3000,
  })
}

export function useExports(cameraId: number | null, page = { limit: 10, offset: 0 }) {
  const { url } = useCentral()
  return useQuery({
    queryKey: [url, "exports", cameraId, page], enabled: cameraId != null,
    placeholderData: keepPreviousData,
    queryFn: () => listExports(url, cameraId!, page.limit, page.offset), refetchInterval: 3000,
  })
}

export function useCreateExport() {
  const { url } = useCentral()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: ExportCreate) => createExport(url, body),
    onSuccess: (job: ExportJob) => { qc.invalidateQueries({ queryKey: [url, "exports", job.camera_id] }); toast.success("Export queued") },
    onError: (error: Error) => toast.error(error.message),
  })
}

export function useCancelExport() {
  const { url } = useCentral()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id }: { id: string; cameraId: number }) => cancelExport(url, id),
    onSuccess: (_job, values) => { qc.invalidateQueries({ queryKey: [url, "exports", values.cameraId] }); toast.success("Export cancelled") },
    onError: (error: Error) => toast.error(error.message),
  })
}

// ---------------------------------------------------------------- evidence export packages (EVIDENCE_EXPORT_PLAN E1)
const PACKAGE_ACTIVE = new Set(["QUEUED", "RUNNING", "ASSEMBLING"])

export function useExportPackages(page = { limit: 25, offset: 0 }) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "export-packages", page],
    placeholderData: keepPreviousData,
    queryFn: () => unwrap<Paged<ExportPackage>>(api.GET("/api/v1/export-packages", { params: { query: page } })),
    refetchInterval: (q) => (q.state.data?.items.some((p) => PACKAGE_ACTIVE.has(p.state)) ? 3_000 : 15_000),
  })
}

export function useExportPackage(id: string | null) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "export-packages", "one", id],
    enabled: id != null,
    queryFn: () => unwrap<ExportPackageDetail>(api.GET("/api/v1/export-packages/{package_id}",
      { params: { path: { package_id: id! } } })),
    refetchInterval: (q) => (q.state.data && PACKAGE_ACTIVE.has(q.state.data.state) ? 3_000 : false),
  })
}

/** The key central signs evidence packages with (E2); public, so receivers can compare fingerprints. */
export function useEvidenceKey() {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "export-packages", "public-key"],
    staleTime: 3_600_000,
    queryFn: () => unwrap<EvidenceKey>(api.GET("/api/v1/export-packages/public-key")),
  })
}

// ---------------------------------------------------------------- license (docs/LICENSING_PLAN.md L4)

/** Version of the running server (Settings → About; the update bar polls it, docs/V2_COMPAT_PLAN.md). */
export function useVersion(refetchMs?: number) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "version"],
    staleTime: 60_000,
    retry: false,
    refetchInterval: refetchMs,
    refetchOnWindowFocus: true,
    queryFn: () => unwrap<VersionInfo>(api.GET("/api/v1/version")),
  })
}

export function useLicense() {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "license"],
    staleTime: 60_000,
    refetchInterval: 300_000,
    retry: 1,
    queryFn: () => unwrap<LicenseInfo>(api.GET("/api/v1/license")),
  })
}

/** Install or remove the key; everything is refetched, so pages unlock at once (no reload). */
export function useLicenseChange() {
  const { url, api } = useCentral()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (key: string | null) =>
      key === null
        ? unwrap<LicenseInfo>(api.DELETE("/api/v1/license"))
        : unwrap<LicenseInfo>(api.POST("/api/v1/license", { body: { key } })),
    onSuccess: (lic, key) => {
      qc.setQueryData([url, "license"], lic)
      void qc.invalidateQueries({ queryKey: [url] })
      toast.success(key === null ? "License key removed" : `License installed: ${lic.tier}`)
    },
  })
}

export function useEstimatePackage() {
  const { api } = useCentral()
  return useMutation({
    mutationFn: (body: PackageCreate) => unwrap<PackageEstimate>(api.POST("/api/v1/export-packages/estimate", { body })),
    onError: (error: Error) => toast.error(error.message),
  })
}

export function useCreatePackage() {
  const { url, api } = useCentral()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: PackageCreate) => unwrap<ExportPackageDetail>(api.POST("/api/v1/export-packages", { body })),
    onSuccess: () => { qc.invalidateQueries({ queryKey: [url, "export-packages"] }); toast.success("Evidence export queued") },
    onError: (error: Error) => toast.error(error.message),
  })
}

export function usePackageAction() {
  const { url, api } = useCentral()
  const qc = useQueryClient()
  const done = { cancel: "Package cancelled", retry: "Failed parts queued again", accept: "Building the ZIP from the parts that worked" }
  return useMutation({
    mutationFn: ({ id, action }: { id: string; action: "cancel" | "retry" | "accept" }) => {
      const params = { params: { path: { package_id: id } } }
      if (action === "cancel") return unwrap<ExportPackageDetail>(api.POST("/api/v1/export-packages/{package_id}/cancel", params))
      if (action === "retry") return unwrap<ExportPackageDetail>(api.POST("/api/v1/export-packages/{package_id}/retry", params))
      return unwrap<ExportPackageDetail>(api.POST("/api/v1/export-packages/{package_id}/accept", params))
    },
    onSuccess: (_d, v) => { qc.invalidateQueries({ queryKey: [url, "export-packages"] }); toast.success(done[v.action]) },
    onError: (error: Error) => toast.error(error.message),
  })
}

export interface BookmarkQuery {
  cameraId?: number | null
  /** also returns camera-wide bookmarks (no profile) */
  profile?: string
  q?: string
  start?: Date
  end?: Date
  /** by start time; "desc" = newest first (search lists) */
  order?: "asc" | "desc"
  limit?: number
  offset?: number
}

export function useBookmarks(params: BookmarkQuery, enabled = true) {
  const { url, api } = useCentral()
  const query = {
    camera_id: params.cameraId ?? undefined,
    profile: params.profile || undefined,
    q: params.q?.trim() || undefined,
    start: params.start?.toISOString(),
    end: params.end?.toISOString(),
    order: params.order,
    limit: params.limit,
    offset: params.offset,
  }
  return useQuery({
    queryKey: [url, "bookmarks", query],
    enabled,
    placeholderData: keepPreviousData,
    queryFn: () => unwrap<Paged<Bookmark>>(api.GET("/api/v1/bookmarks", { params: { query } })),
  })
}

export const useCreateBookmark = () =>
  useCentralMutation((api, body: BookmarkCreate) => unwrap<Bookmark>(api.POST("/api/v1/bookmarks", { body })), {
    success: "Bookmark added",
    invalidate: ["bookmarks"],
  })

export const useUpdateBookmark = () =>
  useCentralMutation(
    (api, { id, body }: { id: number; body: BookmarkUpdate }) =>
      unwrap<Bookmark>(api.PATCH("/api/v1/bookmarks/{bookmark_id}", { params: { path: { bookmark_id: id } }, body })),
    { success: "Bookmark updated", invalidate: ["bookmarks"] },
  )

export const useDeleteBookmark = () =>
  useCentralMutation(
    (api, id: number) => unwrap(api.DELETE("/api/v1/bookmarks/{bookmark_id}", { params: { path: { bookmark_id: id } } })),
    { success: "Bookmark deleted", invalidate: ["bookmarks"] },
  )

export interface EventQuery {
  cameraId?: number | null
  /** one type or several, comma separated */
  type?: string
  /** a type group: camera | analytics | operator (docs/ONVIF_ANALYTICS_EVENTS_PLAN.md A9) */
  group?: "camera" | "analytics" | "operator"
  /** label contains (rule name, object…) */
  q?: string
  start?: Date
  end?: Date
  order?: "asc" | "desc"
  limit?: number
  offset?: number
  /** refetch every N ms (today's timeline, the Events page) */
  refetch?: number
}

/** Events (docs/EVENT_RECORDING_PLAN.md): timeline marks and the Events page. */
export function useEvents(params: EventQuery, enabled = true) {
  const { url, api } = useCentral()
  const query = {
    camera_id: params.cameraId ?? undefined,
    type: params.type || undefined,
    group: params.group || undefined,
    q: params.q || undefined,
    start: params.start?.toISOString(),
    end: params.end?.toISOString(),
    order: params.order,
    limit: params.limit,
    offset: params.offset,
  }
  return useQuery({
    queryKey: [url, "events", query],
    enabled,
    placeholderData: keepPreviousData,
    refetchInterval: params.refetch || false,
    queryFn: () => unwrap<Paged<NvrEvent>>(api.GET("/api/v1/events", { params: { query } })),
  })
}

export const useCreateEvent = () =>
  useCentralMutation(
    (api, { cameraId, body }: { cameraId: number; body: NvrEventCreate }) =>
      unwrap<NvrEvent>(api.POST("/api/v1/cameras/{camera_id}/events", { params: { path: { camera_id: cameraId } }, body })),
    { success: "Event marked", invalidate: ["events"] },
  )

export const useEndEvent = () =>
  useCentralMutation(
    (api, id: number) => unwrap<NvrEvent>(api.POST("/api/v1/events/{event_id}/end", { params: { path: { event_id: id } } })),
    { success: "Event ended", invalidate: ["events"] },
  )

export const useDeleteEvent = () =>
  useCentralMutation(
    (api, id: number) => unwrap(api.DELETE("/api/v1/events/{event_id}", { params: { path: { event_id: id } } })),
    { success: "Event deleted", invalidate: ["events"] },
  )

export function useAssignments(params: { q?: string; nodeId?: number; limit: number; offset: number }) {
  const { url, api, poll } = useCentral()
  const query = { q: params.q || undefined, node_id: params.nodeId, limit: params.limit, offset: params.offset }
  return useQuery({
    queryKey: [url, "assignments", query],
    placeholderData: keepPreviousData,
    queryFn: () => unwrap<Paged<Assignment>>(api.GET("/api/v1/assignments", { params: { query } })),
    refetchInterval: poll,
  })
}

export function useAssignmentHistory(cameraId: number | null, page = { limit: 10, offset: 0 }) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "assignment-history", cameraId, page],
    enabled: cameraId != null,
    placeholderData: keepPreviousData,
    queryFn: () =>
      unwrap<Paged<AssignmentHistory>>(
        api.GET("/api/v1/assignments/{camera_id}/history", { params: { path: { camera_id: cameraId! }, query: page } }),
      ),
  })
}

// ================================================================ media node (direct, read-only)

export function useNodeStatus(apiUrl: string | undefined, refetchMs = 3000) {
  return useQuery({
    queryKey: ["node", apiUrl, "status"],
    enabled: !!apiUrl,
    queryFn: () => unwrap<NodeStatus>(nodeClient(apiUrl!).GET("/api/v1/status")),
    refetchInterval: refetchMs,
    retry: false,
  })
}

export function useNodeAssignments(apiUrl: string | undefined) {
  return useQuery({
    queryKey: ["node", apiUrl, "assignments"],
    enabled: !!apiUrl,
    queryFn: () => nodeGet<NodeAssignment[]>(apiUrl!, "/api/v1/assignments"),
    refetchInterval: 5000,
    retry: false,
  })
}

export function useNodePaths(apiUrl: string | undefined) {
  return useQuery({
    queryKey: ["node", apiUrl, "paths"],
    enabled: !!apiUrl,
    queryFn: () => nodeGet<MtxPath[]>(apiUrl!, "/api/v1/mediamtx/paths"),
    refetchInterval: 3000,
    retry: false,
  })
}

export function useNodeSegments(apiUrl: string | undefined, limit = 50, offset = 0) {
  return useQuery({
    queryKey: ["node", apiUrl, "segments", limit, offset],
    enabled: !!apiUrl,
    placeholderData: keepPreviousData,
    queryFn: () => nodeGet<Paged<LocalSegment>>(apiUrl!, "/api/v1/segments", { limit, offset }),
    refetchInterval: 10_000,
    retry: false,
  })
}

export function useNodeLogs(apiUrl: string | undefined, source: "agent" | "mediamtx", paused: boolean) {
  return useQuery({
    queryKey: ["node", apiUrl, "logs", source],
    enabled: !!apiUrl,
    queryFn: () => nodeGet<NodeLogs>(apiUrl!, "/api/v1/logs", { source, lines: 500 }),
    refetchInterval: paused ? false : 3000,
    retry: false,
  })
}

// ================================================================ central: mutations

function useCentralMutation<TVars, TResult>(
  fn: (api: ReturnType<typeof useCentral>["api"], vars: TVars) => Promise<TResult>,
  opts: { success?: string | ((r: TResult, v: TVars) => string); invalidate?: string[]; errorText?: (err: Error) => string } = {},
) {
  const { url, api } = useCentral()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (vars: TVars) => fn(api, vars),
    onSuccess: (result, vars) => {
      const keys = opts.invalidate ?? ["cameras", "nodes", "assignments", "cluster-health"]
      keys.forEach((k) => qc.invalidateQueries({ queryKey: [url, k] }))
      const text = typeof opts.success === "function" ? opts.success(result, vars) : opts.success
      if (text) toast.success(text)
    },
    onError: (err: Error) => {
      // the license changed under us (expired, removed): refresh it so pages hide / banners show
      const code = err instanceof ApiError ? err.code : undefined
      if (code === "feature_not_licensed" || code === "license_restricted" || code === "license_limit_reached") {
        void qc.invalidateQueries({ queryKey: [url, "license"] })
      }
      toast.error(opts.errorText ? opts.errorText(err) : err.message)
    },
  })
}

export const useCreateCamera = () =>
  useCentralMutation((api, body: CameraCreate) => unwrap<Camera>(api.POST("/api/v1/cameras", { body })), {
    success: (c) => `Camera "${c.name}" added`,
  })

export const useUpdateCamera = () =>
  useCentralMutation(
    (api, { id, body }: { id: number; body: CameraUpdate }) =>
      unwrap<Camera>(api.PATCH("/api/v1/cameras/{camera_id}", { params: { path: { camera_id: id } }, body })),
    { success: "Camera updated" },
  )

export const useDeleteCamera = () =>
  useCentralMutation(
    (api, id: number) => unwrap(api.DELETE("/api/v1/cameras/{camera_id}", { params: { path: { camera_id: id } } })),
    { success: "Camera deleted" },
  )

// ---------------------------------------------------------------- access grants + audit (auth)

export function useAccessSubjects() {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "access", "subjects"],
    queryFn: () => unwrap<AccessSubjects>(api.GET("/api/v1/access/subjects")),
  })
}

export function useAccessSummary() {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "access", "summary"],
    queryFn: () => unwrap<AccessSummary[]>(api.GET("/api/v1/access/grants") as never),
  })
}

export function useAccessGrants(subject: { type: "role" | "user"; name: string } | null) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "access", "grants", subject?.type, subject?.name],
    enabled: subject != null,
    queryFn: () => unwrap<AccessGrants>(api.GET("/api/v1/access/grants", {
      params: { query: { subject_type: subject!.type, subject: subject!.name } },
    }) as never),
  })
}

export const usePutGrants = () =>
  useCentralMutation((api, body: AccessGrantsIn) => unwrap<AccessGrants>(api.PUT("/api/v1/access/grants", { body })), {
    invalidate: ["access", "cameras", "groups"], success: (g) => `Access saved for ${g.subject_type} ${g.subject}`,
  })

export interface AuditQuery {
  username?: string
  action?: string
  status?: "ok" | "denied" | "failed"
  limit: number
  offset: number
}

export function useAudit(params: AuditQuery) {
  const { url, api, poll } = useCentral()
  const query = { ...params, username: params.username || undefined, action: params.action || undefined }
  return useQuery({
    queryKey: [url, "audit", query],
    placeholderData: keepPreviousData,
    queryFn: () => unwrap<Paged<AuditEvent>>(api.GET("/api/v1/audit", { params: { query } })),
    refetchInterval: poll * 2,
  })
}

const GROUP_KEYS = ["groups", "cameras"]

export const useCreateGroup = () =>
  useCentralMutation((api, body: GroupCreate) => unwrap<GroupDetail>(api.POST("/api/v1/groups", { body })), {
    invalidate: GROUP_KEYS, success: (g) => `Group "${g.name}" created`,
  })

export const useUpdateGroup = () =>
  useCentralMutation(
    (api, { id, body }: { id: number; body: GroupUpdate }) =>
      unwrap<GroupDetail>(api.PATCH("/api/v1/groups/{group_id}", { params: { path: { group_id: id } }, body })),
    { invalidate: GROUP_KEYS, success: "Group updated" },
  )

export const useDeleteGroup = () =>
  useCentralMutation(
    (api, { id, moveChildren }: { id: number; moveChildren: boolean }) =>
      unwrap(api.DELETE("/api/v1/groups/{group_id}", {
        params: { path: { group_id: id }, query: { move_children: moveChildren ? "parent" : undefined } },
      })),
    { invalidate: GROUP_KEYS, success: "Group deleted" },
  )

/** Move cameras into a group (`groupId: null` = out of every group). */
export const useAssignCameras = () =>
  useCentralMutation(
    (api, { cameraIds, groupId }: { cameraIds: number[]; groupId: number | null }) =>
      unwrap<{ updated: number }>(api.POST("/api/v1/groups/assign", { body: { camera_ids: cameraIds, group_id: groupId } })),
    {
      invalidate: GROUP_KEYS,
      success: (r, v) => `${r.updated} camera${r.updated === 1 ? "" : "s"} ${v.groupId == null ? "removed from group" : "moved"}`,
    },
  )

// ---------------------------------------------------------------- map view (MAP_PLAN.md)

/** Place search on the map (docs/MAP_M2D_PLAN.md §1): the offline list on central, or its online lookup. */
export function useMapPlaces(q: string, near: [number, number] | null, online: boolean, enabled = true) {
  const { url, api } = useCentral()
  const term = q.trim()
  return useQuery({
    queryKey: [url, "map", "places", term.toLowerCase(), online, near?.map((v) => v.toFixed(1)).join(",")],
    enabled: enabled && term.length >= 2,
    staleTime: 10 * 60_000,
    placeholderData: keepPreviousData,
    retry: false,
    queryFn: () => unwrap<{ items: MapGeoPlace[] }>(api.GET("/api/v1/map/places", { params: { query: {
      q: term, limit: 8, online, ...(near ? { near: `${near[0].toFixed(4)},${near[1].toFixed(4)}` } : {}) } } })),
  })
}

/** What the map's live status / event pulses need (docs/MAP_M2B_PLAN.md §3.1): kept across polls. */
export interface MapLive {
  offline: Set<number>
  disabled: Set<number>
  /** camera → when its state last changed (ISO) */
  since: Record<number, string | null>
  /** newest first, at most 50; `fresh` = arrived with the latest poll */
  events: MapEvent[]
  fresh: MapEvent[]
}

const ACTIVITY_MS = 5000
const ACTIVITY_RESTART_MS = 60_000 // back after a long pause (hidden tab): start over, no burst of old events

/** Polls `/map/activity` every 5 s while the page is visible (React Query pauses hidden tabs), with the cursor. */
export function useMapActivity(enabled = true) {
  const { url, api } = useCentral()
  const acc = useRef<{ url: string; cursor: string | null; at: number; live: MapLive } | null>(null)
  return useQuery({
    queryKey: [url, "map", "activity"],
    enabled,
    refetchInterval: ACTIVITY_MS,
    structuralSharing: false, // Sets inside: the merge below decides what really changed
    retry: false,
    queryFn: async (): Promise<MapLive> => {
      let a = acc.current
      if (!a || a.url !== url || Date.now() - a.at > ACTIVITY_RESTART_MS) {
        a = { url, cursor: null, at: 0, live: { offline: new Set(), disabled: new Set(), since: {}, events: [], fresh: [] } }
      }
      const r = await unwrap<MapActivity>(api.GET("/api/v1/map/activity", {
        params: { query: a.cursor ? { since: a.cursor } : {} } }))
      const since = a.cursor ? { ...a.live.since } : {}
      for (const ch of r.changed) since[ch.id] = ch.since ?? null
      const known = new Set(a.live.events.map((e) => e.id))
      const fresh = r.events.filter((e) => !known.has(e.id))
      const live: MapLive = { offline: new Set(r.states.offline), disabled: new Set(r.states.disabled), since,
        events: [...fresh, ...a.live.events].slice(0, 50), fresh }
      acc.current = { url, cursor: r.cursor, at: Date.now(), live }
      return live
    },
  })
}

/** India state outlines (docs/MAP_M2D_PLAN.md §2.3): fetched once per file version, then from the browser cache. */
export function useMapBoundaries(version: string | undefined, enabled: boolean) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "map", "boundaries", version],
    enabled: enabled && !!version,
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
    queryFn: () => unwrap<{ type: "FeatureCollection"; features: unknown[] }>(api.GET("/api/v1/map/boundaries") as never),
  })
}

export function useMapConfig() {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "map", "config"],
    staleTime: 5 * 60_000,
    queryFn: () => unwrap<MapConfig>(api.GET("/api/v1/map/config")),
  })
}

/** Geo locations + placed cameras. The server sends an ETag, so an unchanged poll is a cheap 304. */
export function useMapFeatures() {
  const { url, api, poll } = useCentral()
  return useQuery({
    queryKey: [url, "map", "features"],
    queryFn: () => unwrap<MapFeatures>(api.GET("/api/v1/map/features")),
    refetchInterval: Math.max(poll * 2, 10_000),
  })
}

// ---------------------------------------------------------------- location hierarchy (20_HIERARCHY_PLAN.md)

export const LOCATION_PAGE = 50
const HIER_KEYS = ["hierarchy", "cameras"]

export function useHierarchySchema() {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "hierarchy", "schema"],
    queryFn: () => unwrap<HierarchySchema>(api.GET("/api/v1/hierarchy/schema")),
  })
}

export function useHierarchyTemplates(active = true) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "hierarchy", "templates"],
    enabled: active,
    staleTime: Infinity,
    queryFn: () => unwrap<HierarchyTemplate[]>(api.GET("/api/v1/hierarchy/templates")),
  })
}

/** Children of one location (or the top level), 50 at a time. Only mounted (= expanded) tree nodes poll. */
export function useLocationChildren(parentId: number | null, active = true) {
  const { url, api, poll } = useCentral()
  return useInfiniteQuery({
    queryKey: [url, "hierarchy", "children", parentId],
    enabled: active,
    initialPageParam: 0,
    queryFn: ({ pageParam }) => unwrap<Paged<LocationNode>>(api.GET("/api/v1/hierarchy/nodes", {
      params: { query: { parent_id: parentId ?? undefined, limit: LOCATION_PAGE, offset: pageParam } },
    })),
    getNextPageParam: nextOffset,
    refetchInterval: poll * 2,
  })
}

export function useLocation(nodeId: number | null) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "hierarchy", "one", nodeId],
    enabled: nodeId != null,
    queryFn: () => unwrap<LocationNodeDetail>(api.GET("/api/v1/hierarchy/nodes/{node_id}", {
      params: { path: { node_id: nodeId! } },
    })),
  })
}

/** Locations whose name contains `q` (or whose code is `q`), optionally on one level. */
export function useLocationSearch(q: string, level?: string, limit = 20) {
  const { url, api } = useCentral()
  const term = q.trim()
  return useQuery({
    queryKey: [url, "hierarchy", "search", term, level ?? null, limit],
    enabled: term !== "" || !!level,
    placeholderData: keepPreviousData,
    queryFn: () => unwrap<Paged<LocationNode>>(api.GET("/api/v1/hierarchy/nodes/search", {
      params: { query: { q: term || undefined, level: level || undefined, limit } },
    })),
  })
}

export const usePutSchema = () =>
  useCentralMutation(
    (api, { text, dryRun }: { text: string; dryRun: boolean }) =>
      unwrap<SchemaPlan>(api.PUT("/api/v1/hierarchy/schema", { params: { query: { dry_run: dryRun } }, body: { text } })),
    { invalidate: HIER_KEYS, success: (p) => (p.applied ? "Location hierarchy saved" : "") },
  )

export const useCreateLocation = () =>
  useCentralMutation(
    (api, body: LocationNodeCreate) => unwrap<LocationNodeDetail>(api.POST("/api/v1/hierarchy/nodes", { body })),
    { invalidate: HIER_KEYS, success: (n) => `${n.level_name} "${n.name}" added` },
  )

export const useUpdateLocation = () =>
  useCentralMutation(
    (api, { id, body }: { id: number; body: LocationNodeUpdate }) =>
      unwrap<LocationNodeDetail>(api.PATCH("/api/v1/hierarchy/nodes/{node_id}", { params: { path: { node_id: id } }, body })),
    { invalidate: HIER_KEYS, success: "Location saved" },
  )

export const useDeleteLocation = () =>
  useCentralMutation(
    (api, { id, subtree }: { id: number; subtree: boolean }) =>
      unwrap<{ nodes: number; cameras_moved: number }>(api.DELETE("/api/v1/hierarchy/nodes/{node_id}", {
        params: { path: { node_id: id }, query: { subtree } },
      })),
    {
      invalidate: HIER_KEYS,
      success: (r) => `${r.nodes} location${r.nodes === 1 ? "" : "s"} deleted`
        + (r.cameras_moved ? `, ${r.cameras_moved} camera${r.cameras_moved === 1 ? "" : "s"} moved up` : ""),
    },
  )

/** Put cameras on a location (`nodeId: null` = take them off the tree). */
export const useAssignLocation = () =>
  useCentralMutation(
    (api, { cameraIds, nodeId }: { cameraIds: number[]; nodeId: number | null }) =>
      unwrap<{ updated: number }>(api.POST("/api/v1/hierarchy/placements/assign", {
        body: { camera_ids: cameraIds, node_id: nodeId },
      })),
    {
      invalidate: HIER_KEYS,
      success: (r, v) => `${r.updated} camera${r.updated === 1 ? "" : "s"} ${v.nodeId == null ? "taken off their location" : "placed"}`,
    },
  )

export const useSetPlacement = () =>
  useCentralMutation(
    (api, { cameraId, body }: { cameraId: number; body: PlacementIn }) =>
      unwrap<Placement | null>(api.PUT("/api/v1/cameras/{camera_id}/placement", {
        params: { path: { camera_id: cameraId } }, body,
      })),
    { invalidate: HIER_KEYS },
  )

export const useImportCsv = () =>
  useCentralMutation(
    (api, { kind, csv, dryRun }: { kind: "nodes" | "placements"; csv: string; dryRun: boolean }) =>
      unwrap<ImportResult>(kind === "nodes"
        ? api.POST("/api/v1/hierarchy/nodes/import", { body: { csv, dry_run: dryRun } })
        : api.POST("/api/v1/hierarchy/placements/import", { body: { csv, dry_run: dryRun } })),
    { invalidate: HIER_KEYS },
  )

/** Download a CSV export (sent with the access token, saved by the browser). */
export function useCsvDownload() {
  const { api } = useCentral()
  return async (kind: "nodes" | "placements") => {
    const path = kind === "nodes" ? "/api/v1/hierarchy/nodes/export" : "/api/v1/hierarchy/placements/export"
    try {
      const text = await unwrap<string>(api.GET(path, { parseAs: "text" }))
      const blob = new Blob([text], { type: "text/csv;charset=utf-8" })
      const a = document.createElement("a")
      a.href = URL.createObjectURL(blob)
      a.download = kind === "nodes" ? "locations.csv" : "camera_locations.csv"
      a.click()
      setTimeout(() => URL.revokeObjectURL(a.href), 5000)
    } catch (e) {
      toast.error((e as Error).message)
    }
  }
}

const BACKFILL_KEYS = ["backfill", "backfill-jobs", "timeline"]

export const useProbeBackfill = () =>
  useCentralMutation(
    (api, cameraId: number) => unwrap<BackfillProbe>(api.POST("/api/v1/cameras/{camera_id}/backfill/probe", {
      params: { path: { camera_id: cameraId } },
    })),
    { success: "Camera edge storage tested", invalidate: BACKFILL_KEYS, errorText: onvifErrorText },
  )

export const useUpdateBackfill = () =>
  useCentralMutation(
    (api, { cameraId, body }: { cameraId: number; body: BackfillConfigUpdate }) =>
      unwrap<BackfillConfig>(api.PATCH("/api/v1/cameras/{camera_id}/backfill", {
        params: { path: { camera_id: cameraId } }, body,
      })),
    { success: "Edge-storage settings saved", invalidate: BACKFILL_KEYS },
  )

export const useCreateBackfillJob = () =>
  useCentralMutation(
    (api, { cameraId, body }: { cameraId: number; body: BackfillJobCreate }) =>
      unwrap<BackfillJob>(api.POST("/api/v1/cameras/{camera_id}/backfill/jobs", {
        params: { path: { camera_id: cameraId } }, body,
      })),
    { success: "Backfill job queued", invalidate: BACKFILL_KEYS },
  )

/** Apply stream changes for an existing camera (add / update / remove profiles). */
export const useSyncStreams = () =>
  useCentralMutation(
    async (
      api,
      { id, add, update, remove }: { id: number; add: StreamAdd[]; update: { profile: string; body: StreamUpdate }[]; remove: string[] },
    ) => {
      for (const body of add)
        await unwrap(api.POST("/api/v1/cameras/{camera_id}/streams", { params: { path: { camera_id: id } }, body }))
      for (const u of update)
        await unwrap(
          api.PATCH("/api/v1/cameras/{camera_id}/streams/{profile}", {
            params: { path: { camera_id: id, profile: u.profile } },
            body: u.body,
          }),
        )
      for (const profile of remove)
        await unwrap(
          api.DELETE("/api/v1/cameras/{camera_id}/streams/{profile}", { params: { path: { camera_id: id, profile } } }),
        )
    },
  )

export const useUpdateNode = () =>
  useCentralMutation(
    (api, { id, body }: { id: number; body: NodeUpdate }) =>
      unwrap<MediaNode>(api.PATCH("/api/v1/nodes/{node_id}", { params: { path: { node_id: id } }, body })),
    { success: (n) => `Node settings saved for ${n.name}` },
  )

export const useUpdateOnvifServer = () =>
  useCentralMutation(
    (api, { id, body }: { id: number; body: OnvifServerUpdate }) =>
      unwrap<OnvifServer>(api.PATCH("/api/v1/nodes/{node_id}/onvif-server", { params: { path: { node_id: id } }, body })),
    { success: "ONVIF server configuration saved", invalidate: ["nodes", "onvif-server"] },
  )

export type NodeAction = "drain" | "cordon" | "activate" | "rotate-key" | "revoke-key"

export const useNodeAction = () =>
  useCentralMutation(
    (api, { id, action }: { id: number; action: NodeAction }) => {
      const params = { params: { path: { node_id: id } } }
      const call =
        action === "drain"
          ? api.POST("/api/v1/nodes/{node_id}/drain", params)
          : action === "cordon"
            ? api.POST("/api/v1/nodes/{node_id}/cordon", params)
            : action === "rotate-key"
              ? api.POST("/api/v1/nodes/{node_id}/rotate-key", params)
              : action === "revoke-key"
                ? api.POST("/api/v1/nodes/{node_id}/revoke-key", params)
                : api.POST("/api/v1/nodes/{node_id}/activate", params)
      return unwrap<MediaNode>(call).then((node) => ({ node, action }))
    },
    {
      success: ({ node, action }) =>
        action === "rotate-key"
          ? `${node.name}: new key (version ${node.auth?.key_version ?? "?"}); the node picks it up by itself`
          : action === "revoke-key"
            ? `${node.name}: key revoked, node shut out`
            : `${node.name} is now ${node.state}`,
    },
  )

export const useDeleteNode = () =>
  useCentralMutation(
    (api, { id, force }: { id: number; force: boolean }) =>
      unwrap(api.DELETE("/api/v1/nodes/{node_id}", { params: { path: { node_id: id }, query: { force } } })),
    { success: "Node removed" },
  )

// ---------------------------------------------------------------- storage volumes (where a node records)

const VOLUME_KEYS = ["nodes", "cluster-health"]

export const useAddVolume = () =>
  useCentralMutation(
    (api, { nodeId, body }: { nodeId: number; body: VolumeCreate }) =>
      unwrap<StorageVolume>(api.POST("/api/v1/nodes/{node_id}/volumes", { params: { path: { node_id: nodeId } }, body })),
    { success: (v) => `Storage added: ${v.path}`, invalidate: VOLUME_KEYS },
  )

export const useUpdateVolume = () =>
  useCentralMutation(
    (api, { nodeId, volumeId, body }: { nodeId: number; volumeId: number; body: VolumeUpdate }) =>
      unwrap<StorageVolume>(
        api.PATCH("/api/v1/nodes/{node_id}/volumes/{volume_id}", {
          params: { path: { node_id: nodeId, volume_id: volumeId } },
          body,
        }),
      ),
    { success: "Storage updated", invalidate: VOLUME_KEYS },
  )

export const useReorderVolumes = () =>
  useCentralMutation(
    (api, { nodeId, volumeIds }: { nodeId: number; volumeIds: number[] }) =>
      unwrap<StorageVolume[]>(
        api.POST("/api/v1/nodes/{node_id}/volumes/reorder", {
          params: { path: { node_id: nodeId } },
          body: { volume_ids: volumeIds },
        }),
      ),
    { success: "Fill order saved", invalidate: VOLUME_KEYS },
  )

export const useDeleteVolume = () =>
  useCentralMutation(
    (api, { nodeId, volumeId, force }: { nodeId: number; volumeId: number; force: boolean }) =>
      unwrap(
        api.DELETE("/api/v1/nodes/{node_id}/volumes/{volume_id}", {
          params: { path: { node_id: nodeId, volume_id: volumeId }, query: { force } },
        }),
      ),
    { success: "Storage removed", invalidate: VOLUME_KEYS },
  )

export const useMoveCamera = () =>
  useCentralMutation(
    (api, { cameraId, nodeId }: { cameraId: number; nodeId: number }) =>
      unwrap<Assignment>(
        api.PUT("/api/v1/assignments/{camera_id}", { params: { path: { camera_id: cameraId } }, body: { node_id: nodeId } }),
      ),
    { success: (a) => `${a.camera_name} moved to ${a.node_name}` },
  )

export const useRunScheduler = () =>
  useCentralMutation((api) => unwrap(api.POST("/api/v1/assignments/run-scheduler")), {
    success: "Scheduler cycle finished",
  })

// ================================================================ ONVIF (H1): discovery, add, device management

/** Scan the LAN of one node (or all online nodes). Errors are shown by the page, not as toasts. */
export function useOnvifDiscover() {
  const { api } = useCentral()
  return useMutation({
    mutationFn: (body: { node_id?: number | null; seconds?: number }) =>
      unwrap<OnvifDiscovered[]>(api.POST("/api/v1/onvif/discover", { body: { seconds: 3, ...body } })),
  })
}

/** Probe one device (identity, clock, profiles). One login attempt; the caller shows the error. */
export function useOnvifProbeCall() {
  const { api } = useCentral()
  return (body: OnvifDeviceIn) => unwrap<OnvifProbe>(api.POST("/api/v1/onvif/probe", { body }))
}

/** Add one camera from ONVIF; the caller shows per-camera results (no toast here). */
export function useOnvifAddCall() {
  const { url, api } = useCentral()
  const qc = useQueryClient()
  return async (body: OnvifCameraCreate) => {
    const cam = await unwrap<Camera>(api.POST("/api/v1/onvif/cameras", { body }))
    ;["cameras", "assignments", "cluster-health"].forEach((k) => qc.invalidateQueries({ queryKey: [url, k] }))
    return cam
  }
}

/** JPEG preview through central -> node -> camera, as an object URL (revoke it when done). */
export function useOnvifSnapshotCall() {
  const { url } = useCentral()
  return async (body: OnvifDeviceIn & { uri: string }): Promise<string> => {
    let res: Response
    const token = await accessToken(url)
    const cookie = centralInit(url)
    try {
      res = await fetch(`${url}/api/v1/onvif/snapshot`, {
        method: "POST",
        credentials: cookie.credentials,
        headers: { "Content-Type": "application/json", ...cookie.headers, ...(token ? { Authorization: `Bearer ${token}` } : {}) },
        body: JSON.stringify(body),
      })
    } catch {
      throw new ApiError(0, "Server unreachable")
    }
    if (!res.ok) throw new ApiError(res.status, `Snapshot failed (HTTP ${res.status})`)
    return URL.createObjectURL(await res.blob())
  }
}

/** Live device state of a camera (calls the camera, so no polling: refresh on demand). */
export function useCameraDevice(cameraId: number, enabled: boolean) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "onvif-device", cameraId],
    enabled,
    retry: false,
    staleTime: 30_000,
    queryFn: () =>
      unwrap<OnvifDeviceState>(api.GET("/api/v1/onvif/cameras/{camera_id}/device", { params: { path: { camera_id: cameraId } } })),
  })
}

const DEVICE_KEYS = ["cameras", "onvif-device"]

export const useCameraTimeSync = () =>
  useCentralMutation(
    (api, cameraId: number) =>
      unwrap<OnvifClock>(api.POST("/api/v1/onvif/cameras/{camera_id}/time-sync", { params: { path: { camera_id: cameraId } } })),
    { success: "Camera clock set to the node's time", invalidate: DEVICE_KEYS, errorText: onvifErrorText },
  )

export const useCameraNtp = () =>
  useCentralMutation(
    (api, { cameraId, body }: { cameraId: number; body: OnvifNtpIn }) =>
      unwrap(api.POST("/api/v1/onvif/cameras/{camera_id}/ntp", { params: { path: { camera_id: cameraId } }, body })),
    { success: "NTP settings saved on the camera", invalidate: DEVICE_KEYS, errorText: onvifErrorText },
  )

export const useCameraReboot = () =>
  useCentralMutation(
    (api, cameraId: number) =>
      unwrap<{ message: string }>(api.POST("/api/v1/onvif/cameras/{camera_id}/reboot", { params: { path: { camera_id: cameraId } } })),
    { success: (r) => `Camera: ${r.message}`, invalidate: DEVICE_KEYS, errorText: onvifErrorText },
  )

// ---------------------------------------------------------------- recording schedules

export function useSchedules(enabled = true) {
  const { url, api, poll } = useCentral()
  return useQuery({
    queryKey: [url, "schedules"],
    enabled,
    queryFn: () => unwrap<RecordingSchedule[]>(api.GET("/api/v1/schedules")),
    refetchInterval: poll * 3,
  })
}

/** The site clock (SITE_TIMEZONE) that schedules run on. */
export function useSiteTime() {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "schedules", "site-time"],
    queryFn: () => unwrap<SiteTime>(api.GET("/api/v1/schedules/site-time")),
    refetchInterval: 60_000,
  })
}

const SCHEDULE_KEYS = ["schedules", "cameras"]

export const useCreateSchedule = () =>
  useCentralMutation((api, body: ScheduleIn) => unwrap<RecordingSchedule>(api.POST("/api/v1/schedules", { body })), {
    invalidate: SCHEDULE_KEYS, success: (s) => `Schedule "${s.name}" created`,
  })

export const useUpdateSchedule = () =>
  useCentralMutation(
    (api, { id, body }: { id: number; body: ScheduleUpdate }) =>
      unwrap<RecordingSchedule>(api.PUT("/api/v1/schedules/{schedule_id}", { params: { path: { schedule_id: id } }, body })),
    { invalidate: SCHEDULE_KEYS, success: (s) => `Schedule "${s.name}" saved` },
  )

export const useDeleteSchedule = () =>
  useCentralMutation(
    (api, id: number) => unwrap(api.DELETE("/api/v1/schedules/{schedule_id}", { params: { path: { schedule_id: id } } })),
    { invalidate: SCHEDULE_KEYS, success: "Schedule deleted" },
  )

/** Set the recording mode of listed cameras and/or a whole group. */
export const useApplySchedule = () =>
  useCentralMutation(
    (api, body: ScheduleApply) => unwrap<{ updated: number }>(api.POST("/api/v1/schedules/apply", { body })),
    { invalidate: SCHEDULE_KEYS, success: (r) => `Recording updated for ${r.updated} camera${r.updated === 1 ? "" : "s"}` },
  )

// ---------------------------------------------------------------- camera events from ONVIF (docs/ONVIF_EVENTS_PLAN.md)

export const useProbeCameraEvents = () =>
  useCentralMutation(
    (api, cameraId: number) => unwrap<CameraEventsProbe>(api.POST("/api/v1/onvif/cameras/{camera_id}/events/probe", {
      params: { path: { camera_id: cameraId } },
    })),
    { success: "Camera events detected", invalidate: ["cameras"], errorText: onvifErrorText },
  )

export const useApplyCameraEvents = () =>
  useCentralMutation(
    (api, body: CameraEventsApply) => unwrap<{ updated: number }>(api.POST("/api/v1/onvif/events/apply", { body })),
    { invalidate: ["cameras"], success: (r, v) => `Camera events ${v.enabled ? "on" : "off"} for ${r.updated} camera${r.updated === 1 ? "" : "s"}` },
  )

// ---------------------------------------------------------------- external API clients (40_EXTERNAL_STREAM_API_PLAN.md)

export function useApiClients() {
  const { url, api } = useCentral()
  return useQuery({ queryKey: [url, "api-clients"], queryFn: () => unwrap<ApiClient[]>(api.GET("/api/v1/api-clients")) })
}

export function useApiClientUsage(clientId: number | null) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "api-clients", clientId, "usage"],
    enabled: clientId != null,
    queryFn: () => unwrap<ApiClientUsageRow[]>(api.GET("/api/v1/api-clients/{client_id}/usage", {
      params: { path: { client_id: clientId! }, query: { limit: 200 } },
    })),
    refetchInterval: 15_000,
  })
}

export const useCreateApiClient = () =>
  useCentralMutation((api, body: ApiClientIn) => unwrap<ApiClientKey>(api.POST("/api/v1/api-clients", { body })), {
    invalidate: ["api-clients"], success: (r) => `API client "${r.client.name}" created`,
  })

export const useUpdateApiClient = () =>
  useCentralMutation((api, { id, body }: { id: number; body: ApiClientUpdate }) =>
    unwrap<ApiClient>(api.PATCH("/api/v1/api-clients/{client_id}", { params: { path: { client_id: id } }, body })), {
    invalidate: ["api-clients"], success: (c) => `Saved "${c.name}"`,
  })

export const useRotateApiKey = () =>
  useCentralMutation((api, id: number) =>
    unwrap<ApiClientKey>(api.POST("/api/v1/api-clients/{client_id}/rotate", { params: { path: { client_id: id } } })), {
    invalidate: ["api-clients"], success: "New key made: the old key no longer works",
  })

export const useRevokeApiLinks = () =>
  useCentralMutation((api, id: number) =>
    unwrap<ApiClient>(api.POST("/api/v1/api-clients/{client_id}/revoke-links", { params: { path: { client_id: id } } })), {
    invalidate: ["api-clients"], success: "Issued links revoked: new viewers are refused within seconds",
  })

export const useDeleteApiClient = () =>
  useCentralMutation((api, id: number) =>
    unwrap<null>(api.DELETE("/api/v1/api-clients/{client_id}", { params: { path: { client_id: id } } }) as never), {
    invalidate: ["api-clients"], success: "API client deleted",
  })

export function useDuplicateCameraNames(enabled = true) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "cameras", "duplicate-names"],
    enabled,
    queryFn: () => unwrap<DuplicateName[]>(api.GET("/api/v1/camera-names/duplicates")),
    staleTime: 30_000,
  })
}

export function useCameraNameCheck(name: string, excludeId?: number) {
  const { url, api } = useCentral()
  const trimmed = name.trim()
  return useQuery({
    queryKey: [url, "cameras", "name-check", trimmed.toLowerCase(), excludeId ?? null],
    enabled: trimmed.length > 0,
    queryFn: () => unwrap<number[]>(api.GET("/api/v1/camera-names/check", {
      params: { query: { name: trimmed, ...(excludeId != null ? { exclude_id: excludeId } : {}) } },
    })),
    staleTime: 10_000,
  })
}

// ---------------------------------------------------------------- External Video Store (30_EXTERNAL_VIDEO_STORE_PLAN.md)

export interface ExtVideoFilters {
  q?: string
  source_system?: string
  state?: "ready" | "failed" | "active"
  start?: string
  end?: string
  limit: number
  offset: number
}

export function useExtVideoStatus(enabled = true) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "extvideo", "status"],
    enabled,
    queryFn: () => unwrap<ExtVideoStatus>(api.GET("/api/v1/extvideo/status")),
    refetchInterval: 15_000,
  })
}

export function useExtVideoCollections(filters: ExtVideoFilters) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "extvideo", "collections", filters],
    queryFn: () => unwrap<ExtVideoCollectionPage>(api.GET("/api/v1/extvideo/collections", { params: { query: filters } })),
    placeholderData: keepPreviousData,
    refetchInterval: 10_000,
  })
}

export function useExtVideoCollection(id: number | null) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "extvideo", "collection", id],
    enabled: id != null,
    queryFn: () => unwrap<ExtVideoCollectionDetail>(api.GET("/api/v1/extvideo/collections/{collection_id}", {
      params: { path: { collection_id: id! } },
    })),
    refetchInterval: (q) => (q.state.data?.items_active ? 3_000 : 15_000),
  })
}

/** A signed play / download address on the storing node (fetched when the user opens a file). */
export async function fetchExtVideoLink(api: ReturnType<typeof useCentral>["api"], itemId: string, download = false) {
  return unwrap<ExtVideoLink>(api.GET("/api/v1/extvideo/items/{item_id}/link", {
    params: { path: { item_id: itemId }, query: { download } },
  }))
}

export const useRetryExtVideo = () =>
  useCentralMutation((api, id: string) =>
    unwrap<ExtVideoItem>(api.POST("/api/v1/extvideo/items/{item_id}/retry", { params: { path: { item_id: id } } })), {
    invalidate: ["extvideo"], success: "Download queued again",
  })

export const useDeleteExtVideo = () =>
  useCentralMutation((api, id: string) =>
    unwrap<null>(api.DELETE("/api/v1/extvideo/items/{item_id}", { params: { path: { item_id: id } } }) as never), {
    invalidate: ["extvideo"], success: "File deleted",
  })

export const useDeleteExtVideoCollection = () =>
  useCentralMutation((api, id: number) =>
    unwrap<null>(api.DELETE("/api/v1/extvideo/collections/{collection_id}", {
      params: { path: { collection_id: id } },
    }) as never), {
    invalidate: ["extvideo"], success: "Meeting deleted",
  })

// ---------------------------------------------------------------- ENS recordings -> Video Analytics (plan 57)

export function useExtVideoVa(collectionId: number | null) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "extvideo", "va", collectionId],
    enabled: collectionId != null,
    queryFn: () => unwrap<ExtVideoVaStatus>(api.GET("/api/v1/extvideo/collections/{collection_id}/analytics", {
      params: { path: { collection_id: collectionId! } },
    })),
    // follow running jobs; VA is polled by central every VA_POLL_SECONDS
    refetchInterval: (q) => (q.state.data?.jobs.some((j) => ["pending", "sending", "running"].includes(j.status)) ? 5_000 : 30_000),
  })
}

export const useSendExtVideoVa = () =>
  useCentralMutation((api, { id, body }: { id: number; body: ExtVideoVaMeetingIn }) =>
    unwrap<ExtVideoVaJob[]>(api.POST("/api/v1/extvideo/collections/{collection_id}/analytics", {
      params: { path: { collection_id: id } }, body,
    })), {
    invalidate: ["extvideo"],
    success: (jobs) => `${jobs.length} file${jobs.length === 1 ? "" : "s"} sent to Video Analytics`,
  })

export const useRetryExtVideoVa = () =>
  useCentralMutation((api, id: number) =>
    unwrap<ExtVideoVaJob>(api.POST("/api/v1/extvideo/analytics/{job_id}/retry", { params: { path: { job_id: id } } })), {
    invalidate: ["extvideo"], success: "Sent to Video Analytics again",
  })

export const useStopExtVideoVa = () =>
  useCentralMutation((api, id: number) =>
    unwrap<ExtVideoVaJob>(api.POST("/api/v1/extvideo/analytics/{job_id}/stop", { params: { path: { job_id: id } } })), {
    invalidate: ["extvideo"], success: "Stopped following the job",
  })

// ---------------------------------------------------------------- Field Streams (plan 51)

export interface FieldFilters {
  state?: string
  q?: string
  limit?: number
  offset?: number
}

export function useFieldStatus(enabled = true) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "field", "status"],
    enabled,
    queryFn: () => unwrap<FieldStatus>(api.GET("/api/v1/field/status")),
    refetchInterval: 5_000,
  })
}

export function useFieldBroadcasts(filters: FieldFilters) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "field", "broadcasts", filters],
    queryFn: () => unwrap<FieldBroadcastPage>(api.GET("/api/v1/field/broadcasts", { params: { query: filters } })),
    placeholderData: keepPreviousData,
    refetchInterval: 5_000,
  })
}

export function useFieldBroadcast(id: string | null) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "field", "broadcast", id],
    enabled: id != null,
    queryFn: () => unwrap<FieldBroadcastDetail>(api.GET("/api/v1/field/broadcasts/{broadcast_id}", {
      params: { path: { broadcast_id: id! } },
    })),
    refetchInterval: 4_000,
  })
}

export const useEndFieldBroadcast = () =>
  useCentralMutation((api, id: string) =>
    unwrap<FieldBroadcastDetail>(api.POST("/api/v1/field/broadcasts/{broadcast_id}/end", {
      params: { path: { broadcast_id: id } },
    })), { invalidate: ["field", "cameras"], success: "Broadcast ended" })

export const useDeleteFieldBroadcast = () =>
  useCentralMutation((api, id: string) =>
    unwrap<null>(api.DELETE("/api/v1/field/broadcasts/{broadcast_id}", {
      params: { path: { broadcast_id: id } },
    }) as never), { invalidate: ["field", "cameras", "extvideo"], success: "Broadcast deleted" })

export const useRunFieldAnalytics = () =>
  useCentralMutation((api, v: { itemId: string; rerun?: boolean }) =>
    unwrap<FieldJob>(api.POST("/api/v1/field/clips/{item_id}/analytics", {
      params: { path: { item_id: v.itemId } }, body: { rerun: !!v.rerun },
    })), { invalidate: ["field"], success: "Sent to Video Analytics" })

export const useRetryFieldJob = () =>
  useCentralMutation((api, id: number) =>
    unwrap<FieldJob>(api.POST("/api/v1/field/jobs/{job_id}/retry", { params: { path: { job_id: id } } })),
  { invalidate: ["field"], success: "Queued again" })

export const useStopFieldJob = () =>
  useCentralMutation((api, id: number) =>
    unwrap<FieldJob>(api.POST("/api/v1/field/jobs/{job_id}/stop", { params: { path: { job_id: id } } })),
  { invalidate: ["field"], success: "Stopped" })

// ---------------------------------------------------------------- Settings → Integrations (60_RUNTIME_SETTINGS_PLAN.md)

export function useRuntimeSettings(enabled = true) {
  const { url, api } = useCentral()
  return useQuery({
    queryKey: [url, "runtime-settings"],
    enabled,
    queryFn: () => unwrap<RuntimeSettings>(api.GET("/api/v1/settings/runtime")),
    refetchInterval: 15_000,
  })
}

export const useSaveRuntime = () =>
  useCentralMutation((api, { key, value }: { key: string; value: unknown }) =>
    unwrap<RuntimeEntry>(api.PUT("/api/v1/settings/runtime/{key}", { params: { path: { key } }, body: { value } })),
  { invalidate: ["runtime-settings", "extvideo", "field"], success: (e) => `${e.label} saved: in use now` })

export const useClearRuntime = () =>
  useCentralMutation((api, key: string) =>
    unwrap<RuntimeEntry>(api.DELETE("/api/v1/settings/runtime/{key}", { params: { path: { key } } })),
  { invalidate: ["runtime-settings", "extvideo", "field"], success: (e) => `${e.label}: page entries removed (.env kept)` })

export const useParseCertificate = () =>
  useCentralMutation((api, pem: string) =>
    unwrap<{ certs: CertDetails[] }>(api.POST("/api/v1/settings/runtime/certificates/parse", { body: { pem } })),
  { invalidate: [] })

export const useTestIntegration = () =>
  useCentralMutation((api, service: "gis" | "va") =>
    unwrap<IntegrationTest>(api.POST("/api/v1/settings/runtime/test/{service}", { params: { path: { service } } })),
  { invalidate: [] })
