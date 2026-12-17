from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from app.recordings.models import ExportMode, PackageState


class PackageCreate(BaseModel):
    """An evidence export package (docs/EVIDENCE_EXPORT_PLAN.md E1): several cameras x a long range."""
    camera_ids: list[int] = Field(min_length=1, max_length=64)
    profile: str = Field(default="main", pattern=r"^[a-z0-9_-]{1,32}$")
    start_time: datetime
    end_time: datetime
    mode: ExportMode = ExportMode.ORIGINAL
    reference: str | None = Field(default=None, max_length=200,
                                  description='Free text, e.g. "SIA-K FIR 02/2026, letter 7240-43"')
    video_codec: Literal["h264", "h265"] = "h264"
    quality: Literal["high", "balanced", "small"] = "balanced"
    processor: Literal["auto", "cpu", "gpu"] = "auto"
    max_height: Literal[0, 360, 480, 720, 1080, 1440, 2160] = 0
    max_fps: int = Field(default=0, ge=0, le=120)
    include_audio: bool = True
    audio_bitrate_kbps: Literal[64, 96, 128, 160, 192, 256] = 128

    @field_validator("start_time", "end_time")
    @classmethod
    def utc_dates(cls, value: datetime) -> datetime:
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def normalize_original(self):
        if self.mode == ExportMode.ORIGINAL:
            self.max_height = self.max_fps = 0
        return self

    def options(self) -> dict:
        return self.model_dump(exclude={"camera_ids", "profile", "start_time", "end_time", "mode", "reference"})


class PackageGapOut(BaseModel):
    start: datetime
    end: datetime
    seconds: float


class EstimateCameraOut(BaseModel):
    camera_id: int
    name: str
    recorded: bool  # the chosen profile is recorded for this camera
    parts: int
    bytes: int
    recorded_seconds: float
    gaps: list[PackageGapOut]


class EstimateOut(BaseModel):
    cameras: list[EstimateCameraOut]
    parts: int
    bytes: int
    recorded_seconds: float


class PackageCameraOut(BaseModel):
    camera_id: int
    name: str
    folder: str
    parts_total: int
    parts_done: int
    parts_failed: int
    recorded_seconds: float
    bytes: int
    gap_seconds: float


class PackageOut(BaseModel):
    id: UUID
    reference: str | None
    created_by: str
    camera_ids: list[int]
    profile: str
    start_time: datetime
    end_time: datetime
    mode: ExportMode
    state: PackageState
    percent: float
    parts_total: int
    parts_done: int
    parts_failed: int
    estimated_bytes: int
    zip_name: str
    zip_size_bytes: int
    zip_sha256: str | None
    assembler_node_id: int | None
    error_message: str | None
    created_at: datetime
    finished_at: datetime | None
    expires_at: datetime | None


class PackagePartOut(BaseModel):
    id: UUID
    camera_id: int
    path: str
    start_time: datetime
    end_time: datetime
    node_id: int | None
    state: str
    progress_percent: float
    size_bytes: int
    sha256: str | None
    error_message: str | None


class PackageDetailOut(PackageOut):
    cameras: list[PackageCameraOut]
    failed_parts: list[PackagePartOut]


# ---------------------------------------------------------------- node <-> central (internal)

class PackageClaimIn(BaseModel):
    node_id: int


class PackageFileOut(BaseModel):
    job_id: UUID
    path: str  # inside the ZIP
    local: bool  # the part is on the assembling node (EXPORTS_DIR/<job_id>/output.mp4)
    url: str | None  # otherwise: the other node's file URL with a media token
    size_bytes: int
    sha256: str | None


class PackageClaimOut(BaseModel):
    id: UUID
    zip_name: str
    files: list[PackageFileOut]
    manifest: dict  # written as manifest.json
    signature: str | None = None  # E2: base64 Ed25519 of the canonical manifest -> manifest.sig
    public_key_pem: str | None = None  # -> public_key.pem


class EvidenceKeyOut(BaseModel):
    algorithm: str
    public_key_pem: str
    fingerprint: str


class PackageProgressIn(BaseModel):
    node_id: int
    progress_percent: float = Field(ge=0, le=100)


class PackageCompleteIn(BaseModel):
    node_id: int
    size_bytes: int = Field(ge=1)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class PackageFailIn(BaseModel):
    node_id: int
    message: str = Field(max_length=512)
