from tortoise import fields
from tortoise.models import Model


class EventLog(Model):
    """One published real-time event (docs/ESSI-Service-doc/42_EXTERNAL_EVENTS_SSE_PLAN.md §4).

    The row id is the SSE event id: one increasing number for every group, so `Last-Event-ID` works on every link and
    survives restarts. Kept SSE_HISTORY_HOURS for replay and the history endpoint. Never holds links or secrets.
    """

    id = fields.BigIntField(primary_key=True)
    group = fields.CharField(max_length=16)  # events | status | system | integrations
    type = fields.CharField(max_length=48)
    camera_id = fields.IntField(null=True)  # no foreign key: a removed camera's events stay readable
    time = fields.DatetimeField()
    payload = fields.JSONField()

    class Meta:
        table = "eventstream_log"
        indexes = (("group", "id"), ("camera_id", "time"), ("time",))
