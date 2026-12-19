"""API contract: pydantic models for every response the desktop app reads.

Mirrors the central manager / media node schemas (see nvr_client/openapi/*.json and
docs/memory/06_api_reference.md). When a backend API changes, update this one file.
Stores convert these to plain dicts (`to_qml`) before handing them to QML.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    def to_qml(self) -> dict:
        return self.model_dump(mode="json")


# ---------------------------------------------------------------- cameras
class Stream(ApiModel):
    id: int
    profile: str
    source_url: str
    record: bool
    rtsp_transport: str
    status: str
    status_detail: str | None = None
    bytes_received: int = 0
    last_status_at: datetime | None = None
    last_segment_at: datetime | None = None
    onvif_profile_token: str | None = None
    audio_state: str = "unknown"
    audio_advertised: bool | None = None
    audio_observed: bool | None = None
    audio_codec: str | None = None
    audio_codec_raw: str | None = None
    audio_sample_rate: int | None = None
    audio_channels: int | None = None
    audio_bitrate_kbps: int | None = None
    audio_last_observed_at: datetime | None = None


class Placement(ApiModel):
    """Where a camera is on the location hierarchy (docs/ESSI-Service-doc/20_HIERARCHY_PLAN.md)."""
    camera_id: int
    node_id: int | None = None
    path_label: str | None = None  # "Kashmir › Anantnag › PP Sangam › P0130"
    lat: float | None = None
    lon: float | None = None
    heading: float | None = None
    effective_lat: float | None = None  # own point, else the nearest location above with one
    effective_lon: float | None = None


class CameraOption(ApiModel):
    """Small picker / live-sidebar row (GET /api/v1/cameras/options)."""
    id: int
    name: str
    enabled: bool = True
    has_ptz: bool = False
    profiles: list[str] = []
    status: str = "UNKNOWN"  # the recording stream's state; DISABLED when the camera is disabled
    node_id: int | None = None
    group_id: int | None = None
    group_path: str | None = None  # "Anantnag › Bijbehara"
    location_node_id: int | None = None
    location_path: str | None = None


class CameraGroup(ApiModel):
    """One group of the camera tree (GET /api/v1/groups, docs/GROUPING_PLAN.md)."""
    id: int
    name: str
    description: str | None = None
    parent_id: int | None = None
    depth: int = 0
    path: str = ""  # "/3/17/" ids from the top, ending with this group
    path_label: str = ""  # "Anantnag › Bijbehara"
    sort_order: int = 0
    child_groups: int = 0  # direct sub-groups
    cameras_direct: int = 0  # cameras directly in this group
    cameras_total: int = 0  # cameras in the whole subtree
    online_total: int = 0  # of those: enabled and streaming / recording
    created_at: datetime | None = None
    updated_at: datetime | None = None


class GroupDetail(CameraGroup):
    breadcrumb: list[dict] = []  # [{id, name}] ancestors from the top (not the group itself)


# ---------------------------------------------------------------- location hierarchy (20_HIERARCHY_PLAN.md)
class LevelField(ApiModel):
    key: str
    label: str
    type: str = "text"  # text | number | select
    options: list[str] | None = None
    required: bool = False


class HierarchyLevel(ApiModel):
    id: int
    key: str
    name: str
    depth: int
    has_geo: bool = False
    fields: list[LevelField] = []
    nodes: int = 0


class HierarchySchema(ApiModel):
    levels: list[HierarchyLevel] = []
    nodes: int = 0
    placed_cameras: int = 0


class SchemaPlan(ApiModel):
    applied: bool
    changes: list[str] = []
    errors: list[str] = []
    levels: list[dict] = []


class HierarchyTemplate(ApiModel):
    key: str
    name: str
    description: str | None = None
    levels: list[dict] = []
    text: str = ""


class LocationNode(ApiModel):
    id: int
    level_id: int
    level_key: str
    level_name: str
    parent_id: int | None = None
    depth: int = 0
    code: str | None = None
    name: str
    path: str = ""
    path_label: str = ""
    lat: float | None = None
    lon: float | None = None
    attrs: dict[str, Any] | None = None
    child_nodes: int = 0
    cameras_direct: int = 0
    cameras_total: int = 0
    is_leaf_level: bool = False


class LocationDetail(LocationNode):
    breadcrumb: list[dict] = []  # [{id, name, level_key}] from the top (not the node itself)


class CsvImportResult(ApiModel):
    dry_run: bool
    rows: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    errors: list[dict] = []  # [{row, message}]


class CameraAlert(ApiModel):
    """One camera alert built by central (GET /api/v1/cluster/alerts)."""
    level: str
    kind: str
    title: str
    detail: str
    since: datetime | None = None
    camera_id: int
    camera_name: str
    profile: str | None = None


class AssignmentInfo(ApiModel):
    node_id: int | None = None
    node_name: str | None = None
    generation: int = 0
    lease_expires_at: datetime | None = None


class Camera(ApiModel):
    id: int
    name: str
    description: str | None = None
    username: str | None = None
    has_password: bool = False
    enabled: bool = True
    expose_via_onvif: bool = True
    has_ptz: bool = False  # PTZ-capable; auto-detected over ONVIF, editable in the camera form
    retention_days: int | None = 7  # None = keep until storage is full
    created_at: datetime
    updated_at: datetime
    streams: list[Stream] = []
    assignment: AssignmentInfo | None = None
    onvif_host: str | None = None
    onvif_port: int | None = None
    manufacturer: str | None = None
    model: str | None = None
    firmware: str | None = None
    serial: str | None = None
    mac: str | None = None
    onvif_services: list[str] | None = None
    onvif_reachable: bool | None = None
    clock_offset_seconds: float | None = None
    onvif_checked_at: datetime | None = None
    group_id: int | None = None
    group_path: str | None = None
    location: Placement | None = None  # location hierarchy; None = not placed (or an older central)
    # recording schedules (docs/RECORDING_SCHEDULES_PLAN.md); defaults = an older central without schedules
    recording_mode: str = "always"  # always | schedule | event | never
    recording_schedule_id: int | None = None
    recording_schedule_name: str | None = None
    recording_now: bool = True
    recording_next_change: str | None = None  # ISO with the site offset, kept as text (site wall clock)
    # event recording (docs/EVENT_RECORDING_PLAN.md); defaults = an older central without events
    recording_state: str | None = None  # continuous | event | off right now (None: older central, use recording_now)
    event_pre_seconds: int = 10
    event_post_seconds: int = 30
    event_marking: bool = True
    # camera events from ONVIF (docs/ONVIF_EVENTS_PLAN.md); defaults = an older central without them
    onvif_events_enabled: bool = False
    onvif_event_kinds: list[str] | None = None  # None = all kinds
    onvif_events_store_other: bool = False
    onvif_events_status: dict | None = None  # state, offered, topics, last_event_at, since, detail (from the node)


class ScheduleBlock(ApiModel):
    days: list[int]  # 0 = Monday ... 6 = Sunday
    start: str  # "HH:MM"
    end: str  # "HH:MM" or "24:00"; end <= start runs past midnight
    mode: str = "continuous"


class RecordingSchedule(ApiModel):
    """GET /api/v1/schedules: a weekly recording plan."""
    id: int
    name: str
    description: str | None = None
    blocks: list[ScheduleBlock] = []
    camera_count: int = 0
    recording_now: bool = False
    state_now: str | None = None  # continuous | event | off (None: older central, use recording_now)
    next_change: str | None = None  # ISO with the site offset
    created_at: datetime | None = None
    updated_at: datetime | None = None


class SiteTime(ApiModel):
    timezone: str
    now: str  # ISO with the site offset


class LiveUrls(ApiModel):
    profile: str
    codec_note: str = ""
    rtsp: str
    hls: str
    webrtc: str
    whep: str = ""  # WHEP endpoint, keeps the media token (server MEDIA_AUTH on)
    audio_state: str = "unknown"
    audio_codec: str | None = None
    audio_sample_rate: int | None = None
    audio_channels: int | None = None


class LiveInfo(ApiModel):
    camera_id: int
    node_id: int
    node_name: str
    generation: int
    expires_at: datetime | None = None  # MEDIA_AUTH on: last moment the links can start playing
    streams: list[LiveUrls]


# ---------------------------------------------------------------- ONVIF H1
class OnvifDiscovered(ApiModel):
    endpoint: str
    host: str
    port: int
    xaddr: str
    name: str | None = None
    hardware: str | None = None
    location: str | None = None
    mac: str | None = None
    profiles: list[str] = []
    node_id: int
    node_name: str
    camera_id: int | None = None
    camera_name: str | None = None


class CameraEventsProbe(ApiModel):
    """POST /api/v1/onvif/cameras/{id}/events/probe: what the camera offers (central also saves it in the status)."""

    camera_id: int | None = None
    offered: list[str] = []
    topics: dict[str, str] = {}
    all_topics: list[str] = []
    analytics: list[dict] = []  # [{kind, topics, rules: [{name, type}]}] (docs/ONVIF_ANALYTICS_EVENTS_PLAN.md A7)


class OnvifClock(ApiModel):
    offset_seconds: float | None = None
    source: str | None = None
    timezone: str | None = None
    camera_utc: str | None = None


class OnvifProfile(ApiModel):
    token: str
    name: str | None = None
    api: str
    encoding: str | None = None
    width: int | None = None
    height: int | None = None
    fps: int | None = None
    bitrate_kbps: int | None = None
    has_audio: bool = False
    has_ptz: bool = False
    rtsp: str | None = None
    snapshot: str | None = None


class OnvifSuggestion(ApiModel):
    main: str | None = None
    sub: str | None = None


class OnvifDeviceInfo(ApiModel):
    manufacturer: str | None = None
    model: str | None = None
    firmwareversion: str | None = None
    serialnumber: str | None = None
    hardwareid: str | None = None


class OnvifProbe(ApiModel):
    node_id: int
    host: str
    port: int
    device_url: str
    clock: OnvifClock
    info: OnvifDeviceInfo
    services: list[str] = []
    profiles: list[OnvifProfile] = []
    suggested: OnvifSuggestion
    camera_id: int | None = None


class OnvifNtp(ApiModel):
    from_dhcp: bool = False
    servers: list[str] = []


class OnvifNetwork(ApiModel):
    mac: str | None = None
    dhcp: bool = False
    ip: str | None = None
    prefix_length: int | None = None


class OnvifDeviceState(ApiModel):
    camera_id: int
    node_id: int
    host: str
    port: int
    clock: OnvifClock
    info: OnvifDeviceInfo
    services: list[str] = []
    ntp: OnvifNtp | None = None
    hostname: str | None = None
    network: OnvifNetwork | None = None
    checked_at: datetime


# ---------------------------------------------------------------- recordings
class Segment(ApiModel):
    id: UUID
    profile: str
    node_id: int
    generation: int
    start_time: datetime
    end_time: datetime
    duration_ms: int
    size_bytes: int
    codec: str | None = None
    audio_codec: str | None = None
    audio_sample_rate: int | None = None
    audio_channels: int | None = None
    origin: str = "NVR"
    backfill_job_id: UUID | None = None
    status: str


class Gap(ApiModel):
    start_time: datetime
    end_time: datetime
    seconds: float


class Timeline(ApiModel):
    camera_id: int
    profile: str
    start: datetime
    end: datetime
    recorded_seconds: float
    coverage_percent: float
    total_size_bytes: int
    segments: list[Segment]
    gaps: list[Gap]
    offline_seconds: float = 0  # recorded on storage that is offline now (TEST_REPORT_FIX_PLAN D, F-032)
    offline: list[Gap] = []


# ---------------------------------------------------------------- nodes
class StorageVolume(ApiModel):
    """A place where a node records: its own folder, another drive or a network share (fill in order)."""

    id: int
    path: str
    kind: str  # local | network
    position: int
    quota_bytes: int | None = None  # None = whole disk
    accepting: bool = True
    is_default: bool = False
    state: str  # PENDING | OK | FULL | UNAVAILABLE | ERROR
    state_detail: str | None = None
    total_bytes: int | None = None
    free_bytes: int | None = None
    recordings_bytes: int | None = None
    writing: bool = False
    last_report_at: datetime | None = None


class MediaNode(ApiModel):
    id: int
    name: str
    api_url: str
    media_host: str
    rtsp_port: int
    hls_port: int
    webrtc_port: int
    public_enabled: bool = False
    public_api_url: str | None = None
    public_media_host: str | None = None
    public_rtsp_port: int | None = None
    public_hls_port: int | None = None
    public_webrtc_port: int | None = None
    public_media_tls: bool = False
    capacity_cameras: int
    storage_quota_bytes: int | None = None  # total of the volume caps (None if any volume is uncapped)
    volumes: list[StorageVolume] = []
    version: str | None = None
    mediamtx_version: str | None = None
    state: str
    last_heartbeat_at: datetime | None = None
    metrics: dict[str, Any] | None = None
    assigned_cameras: int = 0
    auth: dict[str, Any] | None = None  # node authentication state (docs/NODE_AUTH_PLAN.md)
    node_token: str | None = None  # for this node's own pages (status, logs, chunks); None while NODE_AUTH is off
    # storage outlook (TEST_REPORT_FIX_PLAN D, F-032): what the storage really keeps at today's write rate
    storage_write_bytes_per_day: int = 0
    storage_days_estimate: float | None = None
    storage_retention_days: int | None = None
    offline_recordings_bytes: int = 0


class ClusterHealth(ApiModel):
    cameras_total: int
    cameras_enabled: int
    record_streams: int = 0  # streams set to record on enabled cameras
    streams_by_status: dict[str, int]
    nodes_by_state: dict[str, int]
    segments_last_hour: int
    segments_total: int


# ---------------------------------------------------------------- assignments
class Assignment(ApiModel):
    camera_id: int
    camera_name: str
    node_id: int | None = None
    node_name: str | None = None
    generation: int
    lease_expires_at: datetime | None = None
    reason: str | None = None
    updated_at: datetime


class AssignmentHistory(ApiModel):
    camera_id: int
    node_id: int | None = None
    generation: int
    reason: str
    started_at: datetime
    ended_at: datetime | None = None


# ---------------------------------------------------------------- media node (direct API)
class NodeStatus(ApiModel):
    node_name: str
    node_id: int | None = None
    api_url: str
    central_url: str
    central_online: bool
    last_central_contact: datetime | None = None
    mediamtx_running: bool
    mediamtx_version: str | None = None
    recordings_dir: str
    disk: dict[str, Any]
    assigned_cameras: int
    ready_paths: list[str]
    pending_uploads: int
    local_segments: int


class LocalSegment(ApiModel):
    id: UUID
    camera_id: int
    profile: str
    generation: int
    rel_path: str
    start_time: datetime
    end_time: datetime
    duration_ms: int
    size_bytes: int
    codec: str | None = None
    audio_codec: str | None = None
    audio_sample_rate: int | None = None
    audio_channels: int | None = None
    origin: str = "NVR"
    backfill_job_id: UUID | None = None
    part_count: int
    uploaded: bool


# ---------------------------------------------------------------- H3 PTZ
class PtzCapabilities(ApiModel):
    pan_tilt: bool = False
    zoom: bool = False
    presets: bool = False
    home: bool = False
    home_set: bool = False
    camera_timeout_seconds: float | None = None


class PtzStatus(ApiModel):
    pan: float | None = None
    tilt: float | None = None
    zoom: float | None = None
    pan_tilt_state: str | None = None
    zoom_state: str | None = None
    position_valid: bool = False


class PtzPreset(ApiModel):
    token: str
    name: str


class PtzState(ApiModel):
    session_id: str
    expires_in_seconds: int
    capabilities: PtzCapabilities
    status: PtzStatus
    presets: list[PtzPreset] = []
    warnings: list[str] = []


class PtzResult(ApiModel):
    message: str
    status: PtzStatus | None = None
    presets: list[PtzPreset] | None = None


# ---------------------------------------------------------------- H5 virtual ONVIF server
class OnvifServer(ApiModel):
    node_id: int
    enabled: bool
    discovery_name: str
    location: str | None = None
    status: str
    credentials_configured: bool
    xaddr: str | None = None
    rtsp_address: str | None = None
    exposed_cameras: int = 0
    exposed_profiles: int = 0
    last_error: str | None = None


# ---------------------------------------------------------------- L3 edge storage backfill
class EdgeRecording(ApiModel):
    token: str
    source_id: str | None = None
    earliest: datetime | None = None
    latest: datetime | None = None
    replay_available: bool = False


class BackfillConfig(ApiModel):
    camera_id: int
    mode: str
    profile: str
    capability: str
    recording_token: str | None = None
    earliest: datetime | None = None
    latest: datetime | None = None
    checked_at: datetime | None = None
    error: str | None = None


class BackfillProbe(BackfillConfig):
    recordings: list[EdgeRecording] = []


class BackfillJob(ApiModel):
    id: UUID
    camera_id: int
    node_id: int | None = None
    profile: str
    recording_token: str
    start_time: datetime
    end_time: datetime
    state: str
    requested_by: str
    attempt_count: int
    progress_percent: float
    imported_seconds: float
    imported_bytes: int
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    updated_at: datetime


class ExportJob(ApiModel):
    id: UUID
    camera_id: int
    node_id: int | None = None
    profile: str
    start_time: datetime
    end_time: datetime
    mode: str
    state: str
    options: dict[str, Any] = {}
    progress_percent: float = 0
    attempt_count: int = 0
    output_name: str | None = None
    output_size_bytes: int = 0
    output_sha256: str | None = None
    encoder: str | None = None
    recorded_seconds: float = 0
    gap_seconds: float = 0
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    expires_at: datetime | None = None
    updated_at: datetime


# ---------------------------------------------------------------- events (central /api/v1/events)
class NvrEvent(ApiModel):
    """An event: a moment (end == start), a range, or still going on (end None)."""
    id: int
    camera_id: int
    camera_name: str = ""
    type: str  # manual | api | video_loss (ONVIF types later)
    source: str = ""
    start_time: datetime
    end_time: datetime | None = None
    label: str | None = None
    data: dict | None = None
    pre_seconds: int = 10
    post_seconds: int = 30
    merged: bool = False
    created_at: datetime | None = None
    updated_at: datetime | None = None


# ---------------------------------------------------------------- bookmarks (central /api/v1/bookmarks)
class Bookmark(ApiModel):
    id: int
    camera_id: int
    camera_name: str = ""
    profile: str | None = None
    start_time: datetime
    end_time: datetime | None = None
    note: str
    label: str | None = None
    color: str | None = None
    author: str | None = None
    created_at: datetime
    updated_at: datetime
