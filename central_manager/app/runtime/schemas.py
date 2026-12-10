from datetime import datetime
from typing import Any

from pydantic import BaseModel


class CertView(BaseModel):
    subject: str
    issuer: str
    names: list[str]
    not_after: datetime
    days_left: int
    fingerprint: str
    self_signed: bool


class RuntimeEntry(BaseModel):
    key: str
    kind: str  # list | value | switch | certs
    group: str  # ens | satark | web | gis | va | field
    label: str
    help: str = ""
    item: str = ""
    lo: float | None = None
    hi: float | None = None
    choices: list[str] = []
    env: Any = None  # the .env part (locked in the UI)
    ui: Any = None  # the part added on this page
    effective: Any = None  # what the server uses now
    source: str = "default"  # env | ui | default | merged
    editable: bool = False
    reason: str | None = None
    certs: list[CertView] = []  # certs: details of the UI certificates
    ui_pems: list[str] = []  # certs: the stored public certificates (same order as certs)
    updated_by: str | None = None
    updated_at: datetime | None = None


class RuntimeStatus(BaseModel):
    ens_key_set: bool
    ens_key_fingerprint: str
    satark_auth_mode: str
    satark_login_set: bool
    gis_key_set: bool
    va_account_set: bool
    last_change_key: str | None = None
    last_change_by: str | None = None
    last_change_at: datetime | None = None


class RuntimeOut(BaseModel):
    edit_enabled: bool
    lock_reason: str | None = None
    version: int
    status: RuntimeStatus
    entries: list[RuntimeEntry]


class RuntimeUpdate(BaseModel):
    value: Any


class CertParseIn(BaseModel):
    pem: str


class CertParseOut(BaseModel):
    certs: list[CertView]


class TestOut(BaseModel):
    ok: bool
    message: str
