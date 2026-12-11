from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class ItemOut(BaseModel):
    id: str
    original_filename: str
    scope: str | None = None
    participant_name: str | None = None
    participant_identity: str | None = None
    status: str
    content_type: str
    size_bytes: int
    size_expected: int
    received_bytes: int
    duration_seconds: float | None = None
    attempts: int
    last_error: str | None = None
    node_id: int | None = None
    node_name: str | None = None
    created_at: datetime
    completed_at: datetime | None = None
    expires_at: datetime | None = None


class CollectionSummary(BaseModel):
    id: int
    source: str
    source_system: str | None = None
    external_ref: str
    title: str | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    created_at: datetime
    participant_count: int
    items_total: int
    items_ready: int
    items_failed: int
    items_active: int
    total_bytes: int


class CollectionPage(BaseModel):
    total: int
    items: list[CollectionSummary]


class CollectionDetail(CollectionSummary):
    description: str | None = None
    status: str | None = None
    reason: str | None = None
    handoff_type: str | None = None
    alert: dict[str, Any] = {}
    created_by: dict[str, Any] = {}
    participants: list[dict[str, Any]] = []
    files: list[ItemOut] = []


class LinkOut(BaseModel):
    url: str
    expires_at: datetime | None = None  # None = MEDIA_AUTH off (the link does not expire)


class StorageNode(BaseModel):
    node_id: int
    name: str
    online: bool
    enabled: bool
    free_bytes: int | None = None
    used_bytes: int | None = None
    busy: bool = False
    chosen: bool = True


class StatusOut(BaseModel):
    enabled: bool
    ens_key_set: bool
    ens_key_fingerprint: str
    ens_origins: list[str]
    ttl_days: int
    fixed_node_id: int | None = None
    nodes: list[StorageNode]
    counts: dict[str, int]
    stored_bytes: int


# ---------------------------------------------------------------- node -> central

class ClaimIn(BaseModel):
    node_id: int
    free_bytes: int | None = None


class ClaimOut(BaseModel):
    id: str
    url: str
    filename: str
    size_expected: int
    content_type: str
    link_expires_at: int | None = None
    attempt: int
    max_attempts: int
    collection_ref: str
    created_date: str


class ProgressIn(BaseModel):
    node_id: int
    received_bytes: int = 0


class CompleteIn(BaseModel):
    node_id: int
    relpath: str = Field(max_length=512)
    size_bytes: int
    sha256: str | None = None
    duration_seconds: float | None = None
    content_type: str | None = None


class FailIn(BaseModel):
    node_id: int
    message: str = ""
    retryable: bool = True


class FailOut(BaseModel):
    status: str


class DeletionOut(BaseModel):
    id: str
    relpath: str | None = None


class DeletedIn(BaseModel):
    node_id: int


# ---------------------------------------------------------------- Video Analytics (57_ENS_VA_ANALYTICS_PLAN.md)


class VaRequestIn(BaseModel):
    """Send stored recordings to Video Analytics. Location fields default to what ENS sent with the meeting."""

    modes: list[str] = Field(default_factory=lambda: ["anpr"], min_length=1, max_length=4)
    backfill_type: Literal["match", "blacklist"] = "match"
    generated_by: Literal["SATARK", "ERSS", "EXTERNAL"] = "SATARK"
    district: str | None = Field(None, max_length=128)
    district_name: str | None = Field(None, max_length=128)
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    landmark: str | None = Field(None, max_length=255)
    details: str | None = Field(None, max_length=2000)
    rerun: bool = False

    @field_validator("modes")
    @classmethod
    def _modes(cls, v: list[str]) -> list[str]:
        bad = [m for m in v if m not in ("anpr", "frs", "face", "crowd", "abandoned")]
        if bad:
            raise ValueError(f"unknown modes: {', '.join(bad)} (anpr, frs, crowd, abandoned)")
        return v


class VaMeetingIn(VaRequestIn):
    item_ids: list[str] | None = Field(None, max_length=50, description="Files to send; empty = the main recording only")


class VaJobOut(BaseModel):
    id: int
    item_id: str | None
    filename: str | None = None
    process_id: str | None
    modes: list[str]
    status: str  # pending | sending | running | done | failed | cancelled
    remote_status: str | None
    detections: int | None
    last_error: str | None
    created_at: datetime
    finished_at: datetime | None
    created_by: str | None


class VaStatusOut(BaseModel):
    enabled: bool  # VA switched on with an address (Settings -> Integrations)
    jobs: list[VaJobOut]

