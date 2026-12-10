"""External Video Store tables (docs/ESSI-Service-doc/30_EXTERNAL_VIDEO_STORE_PLAN.md §4).

Separate from cameras and the recording catalog: a collection is one source event (an ENS meeting), an item is one
file of it. Central keeps only the catalog; the file itself lives on the media node in `node_id`.
"""

from enum import StrEnum

from tortoise import fields
from tortoise.models import Model


class ItemStatus(StrEnum):
    PENDING = "pending"  # waiting for a node to download it (next_try_at)
    DOWNLOADING = "downloading"  # a node holds the claim (lease_expires_at)
    RECEIVING = "receiving"  # being uploaded to node_id (Field Streams clip, docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md §6)
    COMPLETED = "completed"  # stored on node_id
    ERROR = "error"  # gave up; only a new handoff (fresh link) or Retry tries again
    DELETING = "deleting"  # waiting for its node to remove the file
    DELETED = "deleted"  # tombstone (row kept for audit)


class ExtVideoCollection(Model):
    id = fields.BigIntField(primary_key=True)
    source = fields.CharField(max_length=16)  # "ens" | "field" (51_FIELD_STREAMS_PLAN.md)
    external_ref = fields.CharField(max_length=128)  # ENS room_name, e.g. bridge-5830f3a4
    source_system = fields.CharField(max_length=32, null=True)  # ENS: satark | trinetra | ens
    title = fields.CharField(max_length=255, null=True)
    description = fields.TextField(null=True)
    status = fields.CharField(max_length=32, null=True)
    reason = fields.CharField(max_length=64, null=True)
    handoff_type = fields.CharField(max_length=64, null=True)
    started_at = fields.DatetimeField(null=True)
    ended_at = fields.DatetimeField(null=True)
    source_created_at = fields.DatetimeField(null=True)
    participants = fields.JSONField(default=list)
    alert = fields.JSONField(default=dict)
    created_by = fields.JSONField(default=dict)
    target_user_ids = fields.JSONField(default=list)
    metadata = fields.JSONField(default=dict)
    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)

    items: fields.ReverseRelation["ExtVideoItem"]

    class Meta:
        table = "extvideo_collections"
        unique_together = (("source", "external_ref"),)


class ExtVideoItem(Model):
    id = fields.CharField(max_length=30, primary_key=True)  # ev_<24 hex>, the video_id ENS stores
    collection = fields.ForeignKeyField("models.ExtVideoCollection", related_name="items", on_delete=fields.CASCADE)
    original_filename = fields.CharField(max_length=255)
    scope = fields.CharField(max_length=32, null=True)  # room_composite | participant | screen_share
    participant = fields.JSONField(null=True)
    content_type = fields.CharField(max_length=64, default="video/mp4")
    size_expected = fields.BigIntField(default=0)
    size_bytes = fields.BigIntField(default=0)
    sha256 = fields.CharField(max_length=64, null=True)
    duration_seconds = fields.FloatField(null=True)
    source_url = fields.CharField(max_length=4096, null=True)  # signed ENS link: never shown or logged
    link_expires_at = fields.DatetimeField(null=True)
    status = fields.CharEnumField(ItemStatus, max_length=16, default=ItemStatus.PENDING)
    attempts = fields.IntField(default=0)
    next_try_at = fields.DatetimeField(null=True)
    lease_expires_at = fields.DatetimeField(null=True)
    last_error = fields.CharField(max_length=255, null=True)  # public text
    node = fields.ForeignKeyField("models.MediaNode", related_name="ext_videos", null=True, on_delete=fields.SET_NULL)
    relpath = fields.CharField(max_length=512, null=True)
    received_bytes = fields.BigIntField(default=0)
    metadata = fields.JSONField(default=dict)
    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)
    completed_at = fields.DatetimeField(null=True)
    expires_at = fields.DatetimeField(null=True)
    deleted_at = fields.DatetimeField(null=True)

    class Meta:
        table = "extvideo_items"
        unique_together = (("collection", "original_filename"),)


class ExtVideoReceipt(Model):
    """A verified ENS delivery, kept until it is too old to be accepted again (replay guard)."""

    request_id = fields.CharField(max_length=64, primary_key=True)
    expires_at = fields.BigIntField(db_index=True)

    class Meta:
        table = "extvideo_handoff_receipts"
