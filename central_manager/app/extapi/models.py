"""Outside applications that may use the external stream API (docs/ESSI-Service-doc/40_EXTERNAL_STREAM_API_PLAN.md §3)."""

from tortoise import fields
from tortoise.models import Model

PROTOCOLS = ("rtsp", "hls", "webrtc", "vod", "clip")
SCOPE_KINDS = ("group", "location", "camera")


class ApiClient(Model):
    id = fields.IntField(primary_key=True)
    name = fields.CharField(max_length=64, unique=True)
    description = fields.TextField(null=True)
    # The key is "snx_<key_prefix>_<secret>"; only its SHA-256 is stored, the full key is shown once.
    key_prefix = fields.CharField(max_length=16, unique=True)
    key_hash = fields.CharField(max_length=64)
    enabled = fields.BooleanField(default=True)
    expires_at = fields.DatetimeField(null=True)
    all_cameras = fields.BooleanField(default=False)  # else only the ApiClientScope rows
    protocols = fields.JSONField(default=list)
    allowed_ips = fields.JSONField(default=list)  # IPs / CIDRs; empty = any
    link_ttl_seconds = fields.IntField(default=7200)
    access = fields.CharField(max_length=8, default="lan")  # node addresses in links: lan | public
    max_streams = fields.IntField(null=True)  # Field Streams: live broadcasts at once (null = no limit)
    # "view" = the external stream API (cameras, links); "publish" = Field Streams (push video, upload clips)
    capabilities = fields.JSONField(default=lambda: ["view"])
    # Field Streams options: gis, va, va_modes, generated_by, source_label, group_id, retention_days
    field_options = fields.JSONField(default=dict)
    # Real-time events (42_EXTERNAL_EVENTS_SSE_PLAN.md §6): links, motion_clips, max_connections, types
    event_options = fields.JSONField(default=dict)
    # "Revoke issued links": the nodes refuse this client's tokens issued before this moment.
    links_not_before = fields.DatetimeField(null=True)
    last_used_at = fields.DatetimeField(null=True)
    last_ip = fields.CharField(max_length=64, null=True)
    request_count = fields.BigIntField(default=0)
    # Deleted clients stay as a row for a while, so the nodes keep refusing their unexpired links.
    deleted_at = fields.DatetimeField(null=True)
    created_by = fields.CharField(max_length=128, null=True)
    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)

    scopes: fields.ReverseRelation["ApiClientScope"]

    class Meta:
        table = "api_clients"
        ordering = ["name"]

    @property
    def subject(self) -> str:
        return f"a:{self.id}"


class ApiClientScope(Model):
    """One allowed group (with its sub-groups), location (with everything below it) or camera."""

    id = fields.IntField(primary_key=True)
    client = fields.ForeignKeyField("models.ApiClient", related_name="scopes", on_delete=fields.CASCADE)
    kind = fields.CharField(max_length=8)  # group | location | camera
    ref_id = fields.IntField()

    class Meta:
        table = "api_client_scopes"
        unique_together = (("client_id", "kind", "ref_id"),)
