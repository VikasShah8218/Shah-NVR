"""Field Streams API shapes (docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md §9-§10). Prefixed Field* for OpenAPI."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


# ---------------------------------------------------------------- native client API (/api/field/v1)

class FieldSessionIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")
    label: str | None = Field(default=None, max_length=128)
    device_id: str | None = Field(default=None, max_length=128, alias="deviceId")
    device_name: str | None = Field(default=None, max_length=128, alias="deviceName")
    access: str = Field(default="public", pattern="^(lan|public)$")  # node addresses in publish_urls


class FieldSessionOut(BaseModel):
    session_id: str
    broadcast_id: str
    stream_name: str
    state: str
    camera_id: int | None
    joined: bool  # this session continues an open broadcast (a reconnect)
    publish_urls: dict[str, str]  # whip / rtsp (/ rtmp / srt when the node has them); each carries its token
    publish_token: str  # also accepted as "Authorization: Bearer" by WHIP
    publish_token_expires_in: int  # only for STARTING to publish; a running stream is never cut


class FieldReportIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    purpose: str | None = None
    require_analytics: bool = False
    location_lat: float | None = None
    location_lon: float | None = None
    location_text: str | None = None
    district: str | int | None = None
    district_name: str | None = None
    landmark: str | None = None
    analytics_types: list[str] = Field(default_factory=list)
    notes: str | None = None
    camera_name: str | None = None
    user_id: str | int | None = None
    username: str | None = None
    start_time: float | None = None
    blacklisted_vehicle: bool | None = None
    blacklisted_vehicle_number: str | None = None


class FieldUploadIn(BaseModel):
    filename: str = Field(default="clip.mp4", max_length=255)
    total_bytes: int = Field(ge=1)
    access: str = Field(default="public", pattern="^(lan|public)$")


class FieldUploadOut(BaseModel):
    upload_id: str
    video_id: str
    status: str
    upload_url: str | None = None  # PUT chunks here (Content-Range or ?offset=), then POST <upload_url>/complete
    received_bytes: int = 0
    total_bytes: int = 0


class FieldAnalyticsIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    modes: list[str] | None = None
    process_id: str | None = Field(default=None, max_length=128)
    start_time: float | None = None
    district: str | int | None = None
    district_name: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    landmark: str | None = None
    details: str | None = None
    generated_by: str | None = None
    backfill_type: str | None = None
    rerun: bool = False


# ---------------------------------------------------------------- admin / web (/api/v1/field)

class FieldJobOut(BaseModel):
    id: int
    kind: str
    process_id: str | None
    trigger: str | None
    modes: list[str]
    status: str
    attempts: int
    last_error: str | None
    remote_id: str | None
    remote_status: str | None
    detections: int | None
    next_try_at: datetime | None
    created_at: datetime
    finished_at: datetime | None
    created_by: str | None


class FieldClipOut(BaseModel):
    id: str
    filename: str
    status: str
    size_bytes: int
    size_expected: int
    received_bytes: int
    duration_seconds: float | None
    last_error: str | None
    created_at: datetime
    completed_at: datetime | None
    expires_at: datetime | None


class FieldSessionRow(BaseModel):
    id: str
    created_at: datetime
    last_heartbeat_at: datetime | None
    released_at: datetime | None
    release_reason: str | None


class FieldBroadcastRow(BaseModel):
    id: str
    client_id: int | None
    source: str
    label: str | None
    device_id: str | None
    device_name: str | None
    state: str
    camera_id: int | None
    node_id: int | None
    node_name: str | None
    camera_name: str | None
    username: str | None
    user_ref: str | None
    was_online: bool
    drops: int
    live_seconds: float
    started_at: datetime
    first_live_at: datetime | None
    ended_at: datetime | None
    closed_at: datetime | None
    # why the live ended (plan 55): report | released | heartbeat_lost | operator | no_video | reconnect_timeout
    end_reason: str | None = None
    has_report: bool
    clip_status: str | None  # none | receiving | completed | error
    gis_status: str | None
    va_status: str | None
    collection_id: int | None


class FieldBroadcastPage(BaseModel):
    items: list[FieldBroadcastRow]
    total: int
    limit: int
    offset: int


class FieldBroadcastDetail(FieldBroadcastRow):
    report: dict[str, Any] | None
    sessions: list[FieldSessionRow]
    clips: list[FieldClipOut]
    jobs: list[FieldJobOut]


class FieldStatusOut(BaseModel):
    enabled: bool
    live: int
    reconnecting: int
    today: int
    uploads_active: int
    analytics_running: int
    hook_failures: int
    gis_enabled: bool
    va_enabled: bool
    va_login: bool  # VA_AUTH_URL + user set
    satark_enabled: bool
    satark_auth_mode: str
    satark_client: str | None  # the API client Satark runs as (None = not created yet)
    publish_clients: int


class FieldOperatorAnalyticsIn(BaseModel):
    modes: list[str] | None = None
    rerun: bool = False
