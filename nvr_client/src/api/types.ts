import type { components as C } from "./central"
import type { components as N } from "./node"

// ---------------------------------------------------------------- central manager
export type Camera = C["schemas"]["CameraOut"]
export type CameraCreate = C["schemas"]["CameraCreate"]
export type CameraUpdate = C["schemas"]["CameraUpdate"]
export type CameraOption = C["schemas"]["CameraOption"]
export type CameraAlert = C["schemas"]["AlertOut"]
export type AlertPage = C["schemas"]["AlertPage"]
// camera groups (docs/GROUPING_PLAN.md)
export type CameraGroup = C["schemas"]["GroupOut"]
export type GroupDetail = C["schemas"]["GroupDetail"]
export type GroupCreate = C["schemas"]["GroupCreate"]
export type GroupUpdate = C["schemas"]["GroupUpdate"]
// location hierarchy (docs/ESSI-Service-doc/20_HIERARCHY_PLAN.md)
export type HierarchySchema = C["schemas"]["SchemaOut"]
export type HierarchyLevel = C["schemas"]["LevelOut"]
export type HierarchyLevelField = C["schemas"]["LevelField"]
export type SchemaPlan = C["schemas"]["SchemaPlan"]
export type HierarchyTemplate = C["schemas"]["TemplateOut"]
export type LocationNode = C["schemas"]["LocationOut"]
export type LocationNodeDetail = C["schemas"]["LocationDetail"]
export type LocationNodeCreate = C["schemas"]["LocationCreate"]
export type LocationNodeUpdate = C["schemas"]["LocationUpdate"]
export type Placement = C["schemas"]["PlacementOut"]
export type PlacementIn = C["schemas"]["PlacementIn"]
export type ImportResult = C["schemas"]["CsvImportOut"]
// map view (docs/MAP_PLAN.md)
export type MapConfig = C["schemas"]["MapConfig"]
export type MapGeoPlace = C["schemas"]["MapGeoPlace"]
export type MapActivity = C["schemas"]["MapActivity"]
export type MapEvent = C["schemas"]["MapEvent"]
export type MapStyleDef = C["schemas"]["MapStyle"]
export type MapFeatures = C["schemas"]["MapFeatures"]
export type MapCamera = C["schemas"]["MapCamera"]
export type MapNode = C["schemas"]["MapNode"]
// external stream API clients (docs/ESSI-Service-doc/40_EXTERNAL_STREAM_API_PLAN.md)
export type ApiClient = C["schemas"]["ApiClientOut"]
export type ApiClientIn = C["schemas"]["ApiClientIn"]
export type ApiClientUpdate = C["schemas"]["ApiClientUpdate"]
export type ApiClientKey = C["schemas"]["ApiClientKeyOut"]
export type ApiClientScopeItem = C["schemas"]["ApiClientScopeItem"]
export type ApiClientUsageRow = C["schemas"]["ApiClientUsageRow"]
export type DuplicateName = C["schemas"]["DuplicateNameOut"]
// recording schedules (docs/RECORDING_SCHEDULES_PLAN.md)
export type RecordingSchedule = C["schemas"]["ScheduleOut"]
export type ScheduleBlock = C["schemas"]["ScheduleBlock"]
export type ScheduleIn = C["schemas"]["ScheduleIn"]
export type ScheduleUpdate = C["schemas"]["ScheduleUpdate"]
export type ScheduleApply = C["schemas"]["ApplyIn"]
export type RecordingMode = ScheduleApply["mode"]
export type SiteTime = C["schemas"]["SiteTimeOut"]
// events (docs/EVENT_RECORDING_PLAN.md)
export type NvrEvent = C["schemas"]["EventOut"]
export type NvrEventCreate = C["schemas"]["EventCreate"]
// sign-in, access grants, audit (docs/AUTH_INTEGRATION_PLAN.md)
export type AccessSubjects = C["schemas"]["SubjectsOut"]
export type AccessGrants = C["schemas"]["GrantsOut"]
export type AccessGrantsIn = C["schemas"]["GrantsIn"]
export type AccessSummary = C["schemas"]["GrantSummary"]
export type AuditEvent = C["schemas"]["AuditOut"]
export type Stream = C["schemas"]["StreamOut"]
export type StreamIn = C["schemas"]["StreamIn"]
export type StreamAdd = C["schemas"]["StreamAdd"]
export type StreamUpdate = C["schemas"]["StreamUpdate"]
export type StreamStatus = Stream["status"]
export type LiveInfo = C["schemas"]["LiveOut"]
export type LiveUrls = C["schemas"]["LiveStreamUrls"]
export type MediaNode = C["schemas"]["NodeOut"]
/** NodeOut.auth (docs/NODE_AUTH_PLAN.md): node authentication state as central sees it. */
export type NodeAuth = {
  mode: "off" | "log" | "enforce"
  key_version: number
  key_revoked: boolean
  approved: boolean
  signed_calls: number
  last_signed_at: number | null
  refused_calls: number
  last_refused_at: number | null
  last_error: string | null
}
export type NodeState = MediaNode["state"]
export type NodeUpdate = C["schemas"]["NodeUpdate"]
export type OnvifServer = C["schemas"]["OnvifServerOut"]
export type OnvifServerUpdate = C["schemas"]["OnvifServerUpdate"]
export type Assignment = C["schemas"]["AssignmentOut"]
export type AssignmentHistory = C["schemas"]["AssignmentHistoryOut"]
export type Timeline = C["schemas"]["TimelineOut"]
export type Segment = C["schemas"]["SegmentOut"]
export type Gap = C["schemas"]["GapOut"]
export type BackfillConfig = C["schemas"]["BackfillConfigOut"]
export type BackfillProbe = C["schemas"]["BackfillProbeOut"]
export type CameraEventsProbe = C["schemas"]["EventProbeOut"]
export type CameraEventsApply = C["schemas"]["EventsApplyIn"]
export type BackfillConfigUpdate = C["schemas"]["BackfillConfigUpdate"]
export type BackfillJob = C["schemas"]["BackfillJobOut"]
export type BackfillJobCreate = C["schemas"]["BackfillJobCreate"]
export type Bookmark = C["schemas"]["BookmarkOut"]
export type BookmarkCreate = C["schemas"]["BookmarkCreate"]
export type BookmarkUpdate = C["schemas"]["BookmarkUpdate"]

export type ExportMode = C["schemas"]["ExportMode"]
export type ExportState = C["schemas"]["ExportState"]
export type ExportJob = C["schemas"]["ExportOut"]
export type ExportCreate = C["schemas"]["ExportCreate"]
// Evidence export packages (docs/EVIDENCE_EXPORT_PLAN.md E1)
export type PackageCreate = C["schemas"]["PackageCreate"]
export type PackageEstimate = C["schemas"]["EstimateOut"]
export type ExportPackage = C["schemas"]["PackageOut"]
export type ExportPackageDetail = C["schemas"]["PackageDetailOut"]
export type PackageState = C["schemas"]["PackageState"]
export type EvidenceKey = C["schemas"]["EvidenceKeyOut"]
export type LicenseInfo = C["schemas"]["LicenseOut"]
export type VersionInfo = C["schemas"]["VersionOut"]
export type ClusterHealth = C["schemas"]["ClusterHealthOut"]
export type GpuInfo = C["schemas"]["GpuInfo"]
export type StorageVolume = C["schemas"]["VolumeOut"]
export type VolumeState = StorageVolume["state"]
export type VolumeCreate = C["schemas"]["VolumeCreate"]
export type VolumeUpdate = C["schemas"]["VolumeUpdate"]
export type DriveInfo = C["schemas"]["DriveInfo"]
// ONVIF (H1)
export type OnvifDiscovered = C["schemas"]["DiscoveredOut"]
export type OnvifDeviceIn = C["schemas"]["DeviceIn"]
export type OnvifProbe = C["schemas"]["ProbeOut"]
export type OnvifProfile = C["schemas"]["ProfileOut"]
export type OnvifCameraCreate = C["schemas"]["OnvifCameraCreate"]
export type OnvifDeviceState = C["schemas"]["DeviceStateOut"]
export type OnvifClock = C["schemas"]["ClockOut"]
export type OnvifNtpIn = C["schemas"]["NtpIn"]

/** Shape of MediaNode.metrics (the node's last heartbeat; stored as free JSON by central). */
export interface NodeMetrics {
  cpu_percent?: number | null
  cpu_count?: number | null
  memory_percent?: number | null
  memory_total_bytes?: number | null
  memory_used_bytes?: number | null
  gpus?: GpuInfo[]
  disk?: { path: string; total_bytes: number; free_bytes: number; used_percent: number } | null
  recordings_bytes?: number | null
  net_rx_mbps?: number | null
  net_tx_mbps?: number | null
  mediamtx_running?: boolean
  paths_configured?: number
  paths_ready?: number
  pending_uploads?: number
  /** Local fixed drives of the node (offered in "Add storage"). */
  drives?: DriveInfo[]
  /** The node's IPv4 addresses; `usable` = a LAN address (not VPN/virtual). */
  addresses?: { interface: string; ip: string; usable: boolean }[]
  /** The node's own recordings folder (its default storage volume). */
  default_recordings_dir?: string | null
}

export const nodeMetrics = (node: MediaNode): NodeMetrics => (node.metrics ?? {}) as NodeMetrics

// ---------------------------------------------------------------- media node (direct)
export type NodeStatus = N["schemas"]["NodeStatusOut"]
export type LocalSegment = N["schemas"]["LocalSegmentOut"]

export interface NodeAssignment {
  camera_id: number
  camera_name: string
  generation: number
  streams: { profile: string; path_name: string; record: boolean; rtsp_transport: string }[]
}

/** MediaMTX /v3/paths/list item (fields we use). */
export interface MtxPath {
  name: string
  ready: boolean
  readyTime?: string | null
  tracks?: (string | { codec?: string })[]
  bytesReceived?: number
  bytesSent?: number
  readers?: { type: string; id: string }[]
  source?: { type: string; id: string } | null
}

export interface NodeLogs {
  source: "agent" | "mediamtx"
  lines: string[]
}

// External Video Store (docs/ESSI-Service-doc/30_EXTERNAL_VIDEO_STORE_PLAN.md)
export type ExtVideoStatus = C["schemas"]["StatusOut"]
export type ExtVideoCollection = C["schemas"]["CollectionSummary"]
export type ExtVideoCollectionPage = C["schemas"]["CollectionPage"]
export type ExtVideoCollectionDetail = C["schemas"]["CollectionDetail"]
export type ExtVideoItem = C["schemas"]["ItemOut"]
export type ExtVideoLink = C["schemas"]["LinkOut"]
export type ExtVideoVaJob = C["schemas"]["VaJobOut"]
export type ExtVideoVaStatus = C["schemas"]["VaStatusOut"]
export type ExtVideoVaMeetingIn = C["schemas"]["VaMeetingIn"]

// Field Streams (docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md): phones / drones / body cams that push video
export type FieldStatus = C["schemas"]["FieldStatusOut"]
export type FieldBroadcast = C["schemas"]["FieldBroadcastRow"]
export type FieldBroadcastPage = C["schemas"]["FieldBroadcastPage"]
export type FieldBroadcastDetail = C["schemas"]["FieldBroadcastDetail"]
export type FieldJob = C["schemas"]["FieldJobOut"]
export type FieldClip = C["schemas"]["FieldClipOut"]
// Settings → Integrations (docs/ESSI-Service-doc/60_RUNTIME_SETTINGS_PLAN.md)
export type RuntimeSettings = C["schemas"]["RuntimeOut"]
export type RuntimeEntry = C["schemas"]["RuntimeEntry"]
export type CertDetails = C["schemas"]["CertView"]
export type IntegrationTest = C["schemas"]["TestOut"]
