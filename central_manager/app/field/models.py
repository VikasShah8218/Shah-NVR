"""Field Streams tables (docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md §3).

A broadcast is one "Go Live" as the officer sees it. Phones reconnect with a NEW session each time (Satark does),
so many sessions join one broadcast, one temporary mobile camera and one recording. The report, the uploaded clip
(an External Video Store item, source "field") and the GIS / VA jobs hang off the broadcast.
"""

from enum import StrEnum

from tortoise import fields
from tortoise.models import Model


class BroadcastState(StrEnum):
    WAITING = "waiting"  # created, no video yet
    LIVE = "live"  # the node has the publisher
    RECONNECTING = "reconnecting"  # video gone, within FIELD_RECONNECT_GRACE_SECONDS
    ENDED = "ended"  # no more live video; report / clip may still come
    CLOSED = "closed"  # done (released after report + clip, or timed out)


OPEN_STATES = (BroadcastState.WAITING, BroadcastState.LIVE, BroadcastState.RECONNECTING)


class FieldBroadcast(Model):
    id = fields.BigIntField(primary_key=True)
    public_id = fields.CharField(max_length=32, unique=True)  # fb_<24 hex>
    client = fields.ForeignKeyField("models.ApiClient", related_name="field_broadcasts", null=True,
                                    on_delete=fields.SET_NULL)
    label = fields.CharField(max_length=128, null=True)
    device_id = fields.CharField(max_length=128, null=True)
    device_name = fields.CharField(max_length=128, null=True)
    state = fields.CharEnumField(BroadcastState, max_length=16, default=BroadcastState.WAITING)
    camera = fields.ForeignKeyField("models.Camera", related_name="field_broadcasts", null=True,
                                    on_delete=fields.SET_NULL)
    node = fields.ForeignKeyField("models.MediaNode", related_name="field_broadcasts", null=True,
                                  on_delete=fields.SET_NULL)
    camera_name = fields.CharField(max_length=128, null=True)  # analytics / GIS identity, from the report
    user_ref = fields.CharField(max_length=64, null=True)
    username = fields.CharField(max_length=128, null=True)
    was_online = fields.BooleanField(default=True)  # False: offline-only upload (no live part)
    drops = fields.IntField(default=0)
    live_seconds = fields.FloatField(default=0)
    started_at = fields.DatetimeField(auto_now_add=True)
    first_live_at = fields.DatetimeField(null=True)
    last_live_at = fields.DatetimeField(null=True)  # last time the video was seen up
    state_changed_at = fields.DatetimeField(null=True)
    ended_at = fields.DatetimeField(null=True)
    closed_at = fields.DatetimeField(null=True)
    released = fields.BooleanField(default=False)  # the client said it is done (DELETE after a report)
    collection = fields.ForeignKeyField("models.ExtVideoCollection", related_name="field_broadcasts", null=True,
                                        on_delete=fields.SET_NULL)
    metadata = fields.JSONField(default=dict)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "field_broadcasts"
        table_description = "Field Streams: one live broadcast from a phone / outside app (many sessions)."
        indexes = (("state", "client_id"), ("started_at",), ("camera_name",))
        ordering = ["-started_at"]


class FieldSession(Model):
    id = fields.CharField(max_length=32, primary_key=True)  # ms_<24 hex>: the session_id the app gets
    broadcast = fields.ForeignKeyField("models.FieldBroadcast", related_name="sessions", on_delete=fields.CASCADE)
    created_at = fields.DatetimeField(auto_now_add=True)
    last_heartbeat_at = fields.DatetimeField(null=True)
    released_at = fields.DatetimeField(null=True)
    release_reason = fields.CharField(max_length=16, null=True)  # client | replaced | expired

    class Meta:
        table = "field_sessions"
        table_description = "Field Streams: one create-session call (the app makes a new one per reconnect)."
        indexes = (("broadcast_id", "created_at"),)


class FieldReport(Model):
    id = fields.BigIntField(primary_key=True)
    broadcast = fields.OneToOneField("models.FieldBroadcast", related_name="report", on_delete=fields.CASCADE)
    purpose = fields.CharField(max_length=255, null=True)
    require_analytics = fields.BooleanField(default=False)
    latitude = fields.FloatField(null=True)
    longitude = fields.FloatField(null=True)
    location_text = fields.CharField(max_length=512, null=True)
    district = fields.CharField(max_length=64, null=True)
    district_name = fields.CharField(max_length=128, null=True)
    landmark = fields.CharField(max_length=255, null=True)
    analytics_types = fields.JSONField(default=list)
    notes = fields.TextField(null=True)
    start_time = fields.FloatField(null=True)  # epoch seconds, as sent
    body = fields.JSONField(default=dict)  # the body as received (the Satark-shaped GET returns it)
    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "field_reports"
        table_description = "Field Streams: the report filed after a broadcast (GPS, purpose, analytics wish)."


class UploadState(StrEnum):
    OPEN = "open"
    PROCESSING = "processing"  # all bytes on the node, it is finishing the file
    COMPLETE = "complete"
    FAILED = "failed"
    EXPIRED = "expired"


class FieldUpload(Model):
    id = fields.CharField(max_length=32, primary_key=True)  # fu_<24 hex>
    broadcast = fields.ForeignKeyField("models.FieldBroadcast", related_name="uploads", null=True,
                                       on_delete=fields.CASCADE)
    item = fields.ForeignKeyField("models.ExtVideoItem", related_name="field_uploads", null=True,
                                  on_delete=fields.SET_NULL)
    node = fields.ForeignKeyField("models.MediaNode", related_name="field_uploads", null=True,
                                  on_delete=fields.SET_NULL)
    filename = fields.CharField(max_length=255)
    total_bytes = fields.BigIntField(default=0)
    received_bytes = fields.BigIntField(default=0)
    mode = fields.CharField(max_length=8, default="node")  # node: client -> node | relay: through central
    state = fields.CharEnumField(UploadState, max_length=16, default=UploadState.OPEN)
    last_chunk_key = fields.CharField(max_length=128, null=True)  # Idempotency-Key of the last relayed chunk
    error = fields.CharField(max_length=255, null=True)
    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)
    expires_at = fields.DatetimeField(null=True)

    class Meta:
        table = "field_uploads"
        table_description = "Field Streams: one clip upload (bytes go to the node, never stored on central)."
        indexes = (("state", "expires_at"),)


class HookStatus(StrEnum):
    PENDING = "pending"  # waiting to be sent (next_try_at)
    SENDING = "sending"  # a worker holds it (lease_until)
    RUNNING = "running"  # VA accepted, polling its status
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


class FieldHookJob(Model):
    id = fields.BigIntField(primary_key=True)
    kind = fields.CharField(max_length=8)  # gis | va
    broadcast = fields.ForeignKeyField("models.FieldBroadcast", related_name="hook_jobs", null=True,
                                       on_delete=fields.CASCADE)
    item = fields.ForeignKeyField("models.ExtVideoItem", related_name="hook_jobs", null=True,
                                  on_delete=fields.CASCADE)
    process_id = fields.CharField(max_length=140, null=True)
    trigger = fields.CharField(max_length=16, null=True)  # report | report_flag | finalize | operator | api | upload
    modes = fields.JSONField(default=list)
    payload = fields.JSONField(default=dict)  # what is sent, never the signed link
    status = fields.CharEnumField(HookStatus, max_length=16, default=HookStatus.PENDING)
    attempts = fields.IntField(default=0)
    next_try_at = fields.DatetimeField(null=True)
    lease_until = fields.DatetimeField(null=True)
    last_error = fields.CharField(max_length=255, null=True)  # public text
    remote_id = fields.CharField(max_length=128, null=True)  # VA job id
    remote_status = fields.JSONField(null=True)
    detections = fields.IntField(null=True)
    created_by = fields.CharField(max_length=128, null=True)
    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)
    finished_at = fields.DatetimeField(null=True)

    class Meta:
        table = "field_hook_jobs"
        table_description = "Field Streams: outbound GIS / Video Analytics work with retry."
        indexes = (("status", "next_try_at"), ("kind", "process_id"))
        ordering = ["-created_at"]
