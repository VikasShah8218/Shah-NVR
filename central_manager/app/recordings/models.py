from enum import Enum

from tortoise import fields
from tortoise.models import Model


class SegmentStatus(str, Enum):
    AVAILABLE = "AVAILABLE"
    DELETING = "DELETING"  # retention selected it; waiting for the node to delete the file


class SegmentOrigin(str, Enum):
    NVR = "NVR"
    CAMERA_SD = "CAMERA_SD"


class BackfillState(str, Enum):
    QUEUED = "QUEUED"
    CLAIMED = "CLAIMED"
    DOWNLOADING = "DOWNLOADING"
    INDEXING = "INDEXING"
    COMPLETED = "COMPLETED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class ExportState(str, Enum):
    QUEUED = "QUEUED"
    CLAIMED = "CLAIMED"
    PROCESSING = "PROCESSING"
    FINALIZING = "FINALIZING"
    READY = "READY"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


class ExportMode(str, Enum):
    ORIGINAL = "original"
    COMPRESSED = "compressed"


class PackageState(str, Enum):
    """Evidence export package (docs/EVIDENCE_EXPORT_PLAN.md E1): QUEUED -> RUNNING (parts) -> ASSEMBLING (one node
    zips them) -> READY. PARTIAL = some parts failed (retry them, or accept and assemble the rest)."""
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    PARTIAL = "PARTIAL"
    ASSEMBLING = "ASSEMBLING"
    READY = "READY"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


class ExportPackage(Model):
    """Many cameras x a long range, exported as 1 h parts (normal ExportJobs) and zipped on one node.
    docs/EVIDENCE_EXPORT_PLAN.md E1. No case management: one free-text `reference` (e.g. "SIA-K FIR 02/2026")."""
    id = fields.UUIDField(primary_key=True)
    reference = fields.CharField(max_length=200, null=True)
    created_by = fields.CharField(max_length=128, default="")  # display name / username
    created_by_id = fields.CharField(max_length=128, default="")  # user id (audit subject)
    camera_ids = fields.JSONField(default=list)
    profile = fields.CharField(max_length=32, default="main")
    start_time = fields.DatetimeField()
    end_time = fields.DatetimeField()
    mode = fields.CharEnumField(ExportMode, max_length=16)
    options = fields.JSONField(default=dict)
    state = fields.CharEnumField(PackageState, max_length=16, default=PackageState.QUEUED)
    accept_partial = fields.BooleanField(default=False)
    # per camera: name, recorded seconds, gaps, estimated bytes (filled when queued; the manifest's camera list)
    summary = fields.JSONField(default=dict)
    assembler_node = fields.ForeignKeyField("models.MediaNode", related_name="export_packages", null=True,
                                            on_delete=fields.SET_NULL)
    lease_expires_at = fields.DatetimeField(null=True)
    attempt_count = fields.IntField(default=0)
    progress_percent = fields.FloatField(default=0)  # assembly
    zip_name = fields.CharField(max_length=200, default="")
    zip_size_bytes = fields.BigIntField(default=0)
    zip_sha256 = fields.CharField(max_length=64, null=True)
    error_message = fields.CharField(max_length=512, null=True)
    created_at = fields.DatetimeField(auto_now_add=True)
    finished_at = fields.DatetimeField(null=True)
    expires_at = fields.DatetimeField(null=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "export_packages"
        indexes = (("state", "created_at"),)
        ordering = ["-created_at"]


class ExportJob(Model):
    id = fields.UUIDField(primary_key=True)
    camera = fields.ForeignKeyField("models.Camera", related_name="export_jobs", on_delete=fields.CASCADE)
    node = fields.ForeignKeyField("models.MediaNode", related_name="export_jobs", null=True, on_delete=fields.SET_NULL)
    profile = fields.CharField(max_length=32, default="main")
    start_time = fields.DatetimeField()
    end_time = fields.DatetimeField()
    mode = fields.CharEnumField(ExportMode, max_length=16)
    state = fields.CharEnumField(ExportState, max_length=16, default=ExportState.QUEUED)
    options = fields.JSONField(default=dict)
    progress_percent = fields.FloatField(default=0)
    attempt_count = fields.IntField(default=0)
    lease_expires_at = fields.DatetimeField(null=True)
    output_name = fields.CharField(max_length=256, null=True)
    output_size_bytes = fields.BigIntField(default=0)
    output_sha256 = fields.CharField(max_length=64, null=True)
    encoder = fields.CharField(max_length=64, null=True)
    recorded_seconds = fields.FloatField(default=0)
    gap_seconds = fields.FloatField(default=0)
    error_code = fields.CharField(max_length=64, null=True)
    error_message = fields.CharField(max_length=512, null=True)
    created_at = fields.DatetimeField(auto_now_add=True)
    started_at = fields.DatetimeField(null=True)
    finished_at = fields.DatetimeField(null=True)
    expires_at = fields.DatetimeField(null=True)
    updated_at = fields.DatetimeField(auto_now=True)
    # Clips asked for through the external API (40_EXTERNAL_STREAM_API_PLAN.md §4.7): the client, and its own
    # reference (e.g. Preksha's alert id) that makes the request idempotent.
    api_client = fields.ForeignKeyField("models.ApiClient", related_name="clips", null=True, on_delete=fields.SET_NULL)
    external_ref = fields.CharField(max_length=128, null=True)
    # A part of an evidence export package (E1): its place in the ZIP ("Front_Door/2026-07-17_1400-1500.mp4").
    package = fields.ForeignKeyField("models.ExportPackage", related_name="parts", null=True, on_delete=fields.CASCADE)
    part_path = fields.CharField(max_length=256, null=True)

    class Meta:
        table = "export_jobs"
        unique_together = (("api_client_id", "external_ref"),)
        indexes = (("camera_id", "created_at"), ("node_id", "state", "created_at"))
        ordering = ["-created_at"]


class BackfillJob(Model):
    id = fields.UUIDField(primary_key=True)
    camera = fields.ForeignKeyField("models.Camera", related_name="backfill_jobs", on_delete=fields.CASCADE)
    node = fields.ForeignKeyField("models.MediaNode", related_name="backfill_jobs", null=True, on_delete=fields.SET_NULL)
    profile = fields.CharField(max_length=32, default="main")
    recording_token = fields.CharField(max_length=256)
    start_time = fields.DatetimeField()
    end_time = fields.DatetimeField()
    state = fields.CharEnumField(BackfillState, max_length=16, default=BackfillState.QUEUED)
    requested_by = fields.CharField(max_length=16, default="manual")
    assignment_generation = fields.BigIntField(default=0)
    lease_expires_at = fields.DatetimeField(null=True)
    attempt_count = fields.IntField(default=0)
    progress_percent = fields.FloatField(default=0)
    imported_seconds = fields.FloatField(default=0)
    imported_bytes = fields.BigIntField(default=0)
    error_code = fields.CharField(max_length=64, null=True)
    error_message = fields.CharField(max_length=512, null=True)
    created_at = fields.DatetimeField(auto_now_add=True)
    started_at = fields.DatetimeField(null=True)
    finished_at = fields.DatetimeField(null=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "backfill_jobs"
        indexes = (("camera_id", "profile", "start_time"), ("state", "created_at"))
        ordering = ["-created_at"]


class RecordingSegment(Model):
    """Index of one recorded chunk (fMP4 file) stored on a media node. Video bytes are never stored here."""

    id = fields.UUIDField(primary_key=True)  # deterministic id generated by the node
    camera = fields.ForeignKeyField("models.Camera", related_name="segments", on_delete=fields.CASCADE)
    profile = fields.CharField(max_length=32)
    node = fields.ForeignKeyField("models.MediaNode", related_name="segments", on_delete=fields.CASCADE)
    # Which of the node's storage volumes holds the file (None = the node's default folder, older rows).
    volume = fields.ForeignKeyField(
        "models.StorageVolume", related_name="segments", null=True, on_delete=fields.SET_NULL
    )
    generation = fields.BigIntField(default=0)
    start_time = fields.DatetimeField()
    end_time = fields.DatetimeField()
    duration_ms = fields.IntField()
    size_bytes = fields.BigIntField()
    codec = fields.CharField(max_length=32, null=True)
    audio_codec = fields.CharField(max_length=32, null=True)
    audio_sample_rate = fields.IntField(null=True)
    audio_channels = fields.IntField(null=True)
    config_signature = fields.CharField(max_length=64, null=True)
    origin = fields.CharEnumField(SegmentOrigin, max_length=16, default=SegmentOrigin.NVR)
    backfill_job_id = fields.UUIDField(null=True)
    file_path = fields.CharField(max_length=512)  # relative to the volume's folder
    parts = fields.JSONField()  # HLS part durations in ms; part N is served at .../part/N.m4s
    status = fields.CharEnumField(SegmentStatus, max_length=16, default=SegmentStatus.AVAILABLE)
    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "recording_segments"
        indexes = (("camera_id", "profile", "start_time"), ("status", "end_time"))
        ordering = ["start_time"]
