from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.cameras.models import StreamStatus
from app.nodes.models import NodeState, VolumeState
from app.nodes.utils import normalize_volume_path

# ---------------------------------------------------------------- node -> central (internal)


class NodeRegisterIn(BaseModel):
    name: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    api_url: str
    media_host: str
    rtsp_port: int = 8554
    hls_port: int = 8888
    webrtc_port: int = 8889
    capacity_cameras: int = Field(default=100, ge=1)
    version: str | None = None
    mediamtx_version: str | None = None


class NodeRegisterOut(BaseModel):
    node_id: int
    state: NodeState
    heartbeat_interval_seconds: int
    # docs/NODE_AUTH_PLAN.md: only after a good enroll signature (NODE_AUTH log / enforce)
    node_key: str | None = None
    key_version: int | None = None


class DiskInfo(BaseModel):
    path: str
    total_bytes: int
    free_bytes: int
    used_percent: float


class GpuInfo(BaseModel):
    name: str
    utilization_percent: float | None = None
    memory_used_bytes: int | None = None
    memory_total_bytes: int | None = None


class DriveInfo(BaseModel):
    """A local fixed drive of the node (offered in "Add storage")."""

    root: str  # e.g. "D:\\"
    label: str | None = None
    fstype: str | None = None
    total_bytes: int
    free_bytes: int


class VolumeReport(BaseModel):
    """The node's view of one storage volume."""

    id: int
    state: VolumeState
    state_detail: str | None = None
    total_bytes: int | None = None
    free_bytes: int | None = None
    recordings_bytes: int | None = None
    writing: bool = False


class OnvifHealthIn(BaseModel):
    camera_id: int
    reachable: bool
    clock_offset_seconds: float | None = None
    checked_at: datetime


class OnvifEventsStatusIn(BaseModel):
    camera_id: int
    state: str = Field(max_length=32)  # ok | auth_failed | no_topics | unsupported | unreachable | error
    topics: dict[str, str] | None = None
    offered: list[str] | None = None
    detail: str | None = Field(default=None, max_length=300)
    last_event_at: datetime | None = None
    since: datetime | None = None


class HeartbeatIn(BaseModel):
    cpu_percent: float | None = None
    cpu_count: int | None = None
    memory_percent: float | None = None
    memory_total_bytes: int | None = None
    memory_used_bytes: int | None = None
    gpus: list[GpuInfo] = []
    disk: DiskInfo | None = None
    recordings_bytes: int | None = None
    net_rx_mbps: float | None = None
    net_tx_mbps: float | None = None
    mediamtx_running: bool = True
    paths_configured: int = 0
    paths_ready: int = 0
    pending_uploads: int = 0
    # the node's IPv4 addresses [{interface, ip, usable}] (it advertises one of them as media_host)
    addresses: list[dict[str, Any]] = []
    # storage volumes (nodes older than 2026-10-15 send none of these)
    default_recordings_dir: str | None = None
    drives: list[DriveInfo] = []
    volumes: list[VolumeReport] = []
    onvif: list[OnvifHealthIn] = []  # fresh ONVIF checks of this node's cameras
    onvif_events: list[OnvifEventsStatusIn] = []  # camera event subscriptions that changed state
    onvif_server: dict[str, Any] | None = None
    # signed media links (40_EXTERNAL_STREAM_API_PLAN.md §6.3): {"enabled": bool, "secret_fp": "ab12cd34"}
    media_auth: dict[str, Any] | None = None
    # External Video Store (30_EXTERNAL_VIDEO_STORE_PLAN.md §6): {"enabled", "free_bytes", "used_bytes", "busy"}
    extvideo: dict[str, Any] | None = None
    field: dict[str, Any] | None = None  # Field Streams: publish ports (rtmp_port / srt_port / webrtc_tcp_port)
    extra: dict[str, Any] | None = None


class VolumeConfig(BaseModel):
    """What a node needs to know about one of its volumes (sent in every heartbeat response)."""

    id: int
    path: str
    position: int
    quota_bytes: int | None
    accepting: bool
    is_default: bool


class HeartbeatOut(BaseModel):
    node_id: int
    state: NodeState
    lease_expires_at: datetime
    assignments: int
    storage_quota_bytes: int | None = None  # deprecated: for nodes older than storage volumes
    volumes: list[VolumeConfig] = []
    onvif_server: dict[str, Any] = {}
    webrtc_additional_hosts: list[str] = []
    # {"secret_fp": central's fingerprint, "revoked": {"a:<client id>": not-before epoch}}: links of those clients
    # issued before that moment are refused (disabled / deleted clients: every link)
    media_auth: dict[str, Any] = {}
    # runtime settings from Settings → Integrations (60_RUNTIME_SETTINGS_PLAN.md §4): {version, extvideo_ca_pems}
    runtime: dict[str, Any] = {}


class StreamAssignment(BaseModel):
    profile: str
    path_name: str
    source_url: str
    record: bool
    rtsp_transport: str


class CameraAssignmentOut(BaseModel):
    camera_id: int
    camera_name: str
    generation: int
    streams: list[StreamAssignment]
    onvif_host: str | None = None  # the node checks reachability + clock (no login) when set
    onvif_port: int | None = None
    expose_via_onvif: bool = True
    # Camera events from ONVIF (docs/ONVIF_EVENTS_PLAN.md D3): only for cameras with camera events on and an ONVIF
    # address. {"kinds", "store_other", "username", "password"}; the node holds the PullPoint subscription.
    onvif_events: dict | None = None
    # When recorded streams record (docs/RECORDING_SCHEDULES_PLAN.md §4.4): {"mode": "always" | "never"} or
    # {"mode": "schedule", "schedule_id", "blocks", "version"}. The node evaluates it every reconcile tick.
    recording: dict = Field(default_factory=lambda: {"mode": "always"})


class AssignmentsOut(BaseModel):
    node_id: int
    state: NodeState
    cameras: list[CameraAssignmentOut]
    site_timezone: str = "UTC"  # wall clock the schedules use: IANA name or "+05:30"


class AudioTrackIn(BaseModel):
    observed: bool
    codec: str | None = Field(default=None, max_length=32)
    codec_raw: str | None = Field(default=None, max_length=64)
    sample_rate: int | None = Field(default=None, gt=0, le=384000)
    channels: int | None = Field(default=None, gt=0, le=32)


class StreamStatusIn(BaseModel):
    camera_id: int
    profile: str
    status: StreamStatus
    detail: str | None = None
    bytes_received: int = 0
    audio: AudioTrackIn | None = None


class StreamStatusBatchIn(BaseModel):
    items: list[StreamStatusIn]


# ---------------------------------------------------------------- public


class VolumeOut(BaseModel):
    id: int
    path: str
    kind: str  # local | network
    position: int
    quota_bytes: int | None
    accepting: bool
    is_default: bool
    state: VolumeState
    state_detail: str | None
    total_bytes: int | None
    free_bytes: int | None
    recordings_bytes: int | None
    writing: bool
    last_report_at: datetime | None


class VolumeCreate(BaseModel):
    path: str = Field(
        min_length=3,
        max_length=400,
        description=r"A folder on the node: D:\ShahNVR\recordings, \\192.168.1.9\nvr (network share) or /data/nvr",
    )
    quota_gb: float | None = Field(default=None, gt=0, description="Max GB of recordings here; null = whole disk")
    accepting: bool = True

    @field_validator("path")
    @classmethod
    def _path(cls, value: str) -> str:
        return normalize_volume_path(value)


class VolumeUpdate(BaseModel):
    quota_gb: float | None = Field(default=None, gt=0, description="null = whole disk")
    accepting: bool | None = None


class VolumeOrder(BaseModel):
    volume_ids: list[int] = Field(min_length=1, description="All of the node's volume ids, in fill order")


class NodeOut(BaseModel):
    id: int
    name: str
    api_url: str
    media_host: str
    rtsp_port: int
    hls_port: int
    webrtc_port: int
    public_enabled: bool
    public_api_url: str | None
    public_media_host: str | None
    public_rtsp_port: int | None
    public_hls_port: int | None
    public_webrtc_port: int | None
    public_media_tls: bool
    capacity_cameras: int
    storage_quota_bytes: int | None  # total cap of all volumes (None if any volume is uncapped)
    volumes: list[VolumeOut] = []
    version: str | None
    # does this node's version fit central's (docs/V2_COMPAT_PLAN.md): ok | recommended | needed | unknown, and why
    version_status: str = "ok"
    version_note: str = ""
    mediamtx_version: str | None
    state: NodeState
    last_heartbeat_at: datetime | None
    metrics: dict[str, Any] | None
    assigned_cameras: int = 0
    # signed media links as the node reports them: {"enabled", "secret_ok"}; None = node too old to say
    media_auth: dict[str, Any] | None = None
    # node authentication (docs/NODE_AUTH_PLAN.md): mode, key version, revoked / approved, signed / refused call counts
    auth: dict[str, Any] | None = None
    # short-lived token for this node's own pages (status, logs, segments); None while NODE_AUTH is off
    node_token: str | None = None
    # Storage outlook (docs/TEST_REPORT_FIX_PLAN.md D, F-032), recomputed every 10 min: bytes recorded in the last 24 h,
    # days the usable volumes hold at that rate (None = unknown), the longest retention of its recording cameras, and
    # indexed footage on volumes that are unavailable now. Clients warn when days_estimate < retention_days.
    storage_write_bytes_per_day: int = 0
    storage_days_estimate: float | None = None
    storage_retention_days: int | None = None
    offline_recordings_bytes: int = 0


class NodeUpdate(BaseModel):
    capacity_cameras: int | None = Field(default=None, ge=1)
    # Deprecated (use the volumes API): sets the cap of the node's default volume. null = whole disk.
    storage_quota_gb: float | None = Field(default=None, gt=0)
    public_enabled: bool | None = None
    public_api_url: str | None = Field(default=None, max_length=256)
    public_media_host: str | None = Field(default=None, max_length=256)
    public_rtsp_port: int | None = Field(default=None, ge=1, le=65535)
    public_hls_port: int | None = Field(default=None, ge=1, le=65535)
    public_webrtc_port: int | None = Field(default=None, ge=1, le=65535)
    public_media_tls: bool | None = None

    @field_validator("public_api_url")
    @classmethod
    def _public_api_url(cls, value: str | None) -> str | None:
        value = value.strip().rstrip("/") if value else None
        if value and not (value.startswith("http://") or value.startswith("https://")):
            raise ValueError("Public Node API URL must start with http:// or https://")
        return value

    @field_validator("public_media_host")
    @classmethod
    def _public_media_host(cls, value: str | None) -> str | None:
        value = value.strip() if value else None
        if value and ("://" in value or "/" in value):
            raise ValueError("Public media host must be a hostname or IP address without a scheme or path")
        return value


class OnvifServerUpdate(BaseModel):
    enabled: bool | None = None
    discovery_name: str | None = Field(default=None, min_length=1, max_length=128)
    location: str | None = Field(default=None, max_length=256)


class OnvifServerOut(BaseModel):
    node_id: int
    enabled: bool
    discovery_name: str
    location: str | None
    status: str
    credentials_configured: bool
    xaddr: str | None = None
    rtsp_address: str | None = None
    exposed_cameras: int = 0
    exposed_profiles: int = 0
    last_error: str | None = None
