from tortoise import fields
from tortoise.models import Model


class RuntimeSetting(Model):
    """A setting added on Settings → Integrations (docs/ESSI-Service-doc/60_RUNTIME_SETTINGS_PLAN.md §5).
    Only the UI part is stored; the .env part always stays in .env. Never holds a secret."""

    key = fields.CharField(max_length=64, primary_key=True)
    value = fields.JSONField()  # {"v": list | string | number}
    version = fields.IntField(default=1)
    updated_by = fields.CharField(max_length=128, null=True)
    updated_ip = fields.CharField(max_length=64, null=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "runtime_settings"
