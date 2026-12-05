"""External API + API client admin shapes. Prefixed Ext* / ApiClient* so OpenAPI names never clash."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.extapi.models import PROTOCOLS, SCOPE_KINDS


# ---------------------------------------------------------------- external API (/api/ext/v1)

class ExtCameraLocation(BaseModel):
    node_id: int | None
    path: str | None  # "Kashmir / Anantnag / PP Sangam / P0130"
    lat: float | None  # the camera's own point, else the nearest location above with one
    lon: float | None
    heading: float | None


class ExtCameraProfile(BaseModel):
    profile: str
    recorded: bool
    audio: bool


class ExtCamera(BaseModel):
    id: int
    name: str
    enabled: bool
    status: Literal["active", "down"]
    reason: str
    since: datetime | None
    recording: bool
    has_ptz: bool
    profiles: list[ExtCameraProfile]
    location: ExtCameraLocation | None


class ExtCameraPage(BaseModel):
    items: list[ExtCamera]
    total: int
    limit: int
    offset: int
    server_time: datetime


class ExtStatusRow(BaseModel):
    camera: str
    id: int
    status: Literal["active", "down"]
    reason: str
    since: float | None  # epoch seconds
    recording: bool


class ExtStatus(BaseModel):
    checked_at: float  # epoch seconds
    count: int
    active_count: int
    cameras: list[ExtStatusRow]
    unknown_cameras: list[str]


class ExtStatusIn(BaseModel):
    names: list[str] = Field(default_factory=list, max_length=10000)


class ExtCameraRef(BaseModel):
    id: int
    name: str


class ExtWebrtc(BaseModel):
    whep: str
    page: str


class ExtAudio(BaseModel):
    codec: str | None
    sample_rate: int | None
    channels: int | None


class ExtLive(BaseModel):
    camera: ExtCameraRef
    profile: str
    expires_at: datetime  # last moment the links can START playing; a playing stream keeps going (D-E9)
    rtsp: str | None = None
    hls: str | None = None
    webrtc: ExtWebrtc | None = None
    audio: ExtAudio | None = None
    server_time: datetime


class ExtSpan(BaseModel):
    start: datetime
    end: datetime


class ExtRecordings(BaseModel):
    camera: ExtCameraRef
    profile: str
    start: datetime
    end: datetime
    first: datetime | None
    last: datetime | None
    recorded_seconds: float
    spans: list[ExtSpan]
    gaps: list[ExtSpan]


class ExtPlayback(BaseModel):
    camera: ExtCameraRef
    profile: str
    url: str  # HLS VOD playlist
    audio_url: str | None  # with video_only=true: the browser-playable audio playlist, when there is audio
    start: datetime
    end: datetime
    expires_at: datetime
    has_gaps: bool
    server_time: datetime


class ExtClipIn(BaseModel):
    camera: str  # id or name
    profile: str = Field(default="main", pattern=r"^[a-z0-9_-]{1,32}$")
    start: str | None = None  # ISO 8601 or epoch seconds
    end: str | None = None
    timestamp: str | None = None
    pre_seconds: int | None = Field(default=None, ge=0, le=1800)
    post_seconds: int | None = Field(default=None, ge=0, le=1800)
    external_ref: str | None = Field(default=None, max_length=128)
    metadata: dict[str, Any] | None = None

    @field_validator("start", "end", "timestamp", mode="before")
    @classmethod
    def as_text(cls, v):
        return None if v is None else str(v)


class ExtClip(BaseModel):
    id: str
    external_ref: str | None
    status: Literal["queued", "running", "completed", "failed", "expired"]
    camera: ExtCameraRef
    start: datetime
    end: datetime
    progress: float
    download_url: str | None
    expires_at: datetime | None
    error: str | None
    metadata: dict[str, Any] | None
    created_at: datetime


class ExtMe(BaseModel):
    id: int
    name: str
    all_cameras: bool
    scope: dict[str, int]
    protocols: list[str]
    link_ttl_seconds: int
    access: str
    media_auth: bool  # false: the media nodes do not check links yet (they still work)
    server_time: datetime


# ---------------------------------------------------------------- admin (/api/v1/api-clients)

class ApiClientScopeItem(BaseModel):
    kind: Literal["group", "location", "camera"]
    ref_id: int
    label: str | None = None


class ApiClientIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    description: str | None = None
    enabled: bool = True
    expires_at: datetime | None = None
    all_cameras: bool = False
    scopes: list[ApiClientScopeItem] = Field(default_factory=list, max_length=5000)
    protocols: list[str] = Field(default_factory=lambda: list(PROTOCOLS))
    allowed_ips: list[str] = Field(default_factory=list, max_length=200)
    link_ttl_seconds: int = Field(default=7200, ge=60, le=86400)
    access: Literal["lan", "public"] = "lan"
    max_streams: int | None = Field(default=None, ge=1)

    @field_validator("protocols")
    @classmethod
    def known_protocols(cls, v: list[str]) -> list[str]:
        bad = [p for p in v if p not in PROTOCOLS]
        if bad:
            raise ValueError(f"Unknown protocol(s) {bad}; allowed: {list(PROTOCOLS)}")
        return list(dict.fromkeys(v))

    @field_validator("name")
    @classmethod
    def trimmed(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Name is required")
        return v


class ApiClientUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = None
    enabled: bool | None = None
    expires_at: datetime | None = None
    all_cameras: bool | None = None
    scopes: list[ApiClientScopeItem] | None = Field(default=None, max_length=5000)
    protocols: list[str] | None = None
    allowed_ips: list[str] | None = Field(default=None, max_length=200)
    link_ttl_seconds: int | None = Field(default=None, ge=60, le=86400)
    access: Literal["lan", "public"] | None = None
    max_streams: int | None = Field(default=None, ge=1)

    @field_validator("protocols")
    @classmethod
    def known_protocols(cls, v: list[str] | None) -> list[str] | None:
        return v if v is None else ApiClientIn.known_protocols(v)


class ApiClientOut(BaseModel):
    id: int
    name: str
    description: str | None
    key_prefix: str
    enabled: bool
    expires_at: datetime | None
    all_cameras: bool
    scopes: list[ApiClientScopeItem]
    protocols: list[str]
    allowed_ips: list[str]
    link_ttl_seconds: int
    access: str
    max_streams: int | None
    links_not_before: datetime | None
    last_used_at: datetime | None
    last_ip: str | None
    request_count: int
    created_by: str | None
    created_at: datetime
    updated_at: datetime


class ApiClientKeyOut(BaseModel):
    """Create / rotate: the only time the full key is shown."""

    client: ApiClientOut
    api_key: str


class ApiClientUsageRow(BaseModel):
    at: datetime
    action: str
    camera_id: int | None
    status: str
    ip: str | None
    detail: dict | None


class DuplicateNameOut(BaseModel):
    name: str
    camera_ids: list[int]


class MediaTokenOut(BaseModel):
    token: str | None  # None while MEDIA_AUTH is off: no token needed
    expires_at: datetime | None


SCOPE_KIND_VALUES = SCOPE_KINDS
