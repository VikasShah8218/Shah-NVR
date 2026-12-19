from tortoise import fields
from tortoise.models import Model


class License(Model):
    """The one license row of this install (docs/LICENSING_PLAN.md L1). The key is decoded and its signature checked
    again on every start, so editing this table can't grant anything."""

    id = fields.IntField(primary_key=True)
    key = fields.TextField(null=True)
    installed_at = fields.DatetimeField(null=True)
    installed_by = fields.CharField(max_length=128, null=True)
    trial_started = fields.DatetimeField()
    last_seen = fields.DatetimeField()  # newest server time seen; a clock far behind it = tampered
    legacy_until = fields.DatetimeField(null=True)  # D8: bigger than the trial when licensing arrived
    legacy_cameras = fields.IntField(null=True)
    legacy_nodes = fields.IntField(null=True)

    class Meta:
        table = "license"
