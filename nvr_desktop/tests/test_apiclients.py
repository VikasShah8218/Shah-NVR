"""API clients page (docs/DESKTOP_PARITY_PLAN.md D3): helpers + store, port of ApiClientsPage.tsx."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal

from app.core.auth.permissions import NAV_ORDER, PAGE_PERMS, Perm
from app.core.router import PAGES
from app.features.apiclients import format as fmt
from app.features.apiclients.store import ApiClientsStore

CLIENT = {"id": 3, "name": "Preksha", "description": None, "enabled": True, "expires_at": None, "all_cameras": False,
          "scopes": [{"kind": "group", "ref_id": 7, "label": "Anantnag"}], "protocols": ["rtsp", "hls"],
          "allowed_ips": ["192.168.5.180"], "link_ttl_seconds": 5400, "access": "lan",
          "capabilities": ["view", "events"], "field_options": {}, "event_options": {"types": ["tamper"]},
          "key_prefix": "ab12", "request_count": 1234, "created_at": "2026-12-01T10:00:00Z", "created_by": "admin",
          "last_used_at": None, "updated_at": "2026-12-01T10:00:00Z"}


def test_draft_and_body_match_the_web():
    d = fmt.to_draft(CLIENT)
    assert d["link_ttl_hours"] == "1.5" and d["allowed_ips"] == "192.168.5.180" and d["events"]["types"] == "tamper"
    body = fmt.to_body(d)
    assert body["link_ttl_seconds"] == 5400 and body["scopes"] == [{"kind": "group", "ref_id": 7}]
    assert body["event_options"] == {"max_connections": None, "types": ["tamper"], "links": False, "motion_clips": False}
    assert body["field_options"]["generated_by"] == "SATARK" and body["field_options"]["retention_days"] == 30
    d.update(all_cameras=True, expires="2027-01-31", link_ttl_hours="x")
    d["events"]["max_connections"] = "500"
    body = fmt.to_body(d)
    assert body["scopes"] == [] and body["link_ttl_seconds"] == 7200 and body["event_options"]["max_connections"] == 100
    # the end of that day on this computer, sent with its offset (the web sends the same instant as UTC)
    assert datetime.fromisoformat(body["expires_at"]) == datetime(2027, 1, 31, 23, 59, 59).astimezone()
    assert fmt.client_row(CLIENT) == {"id": 3, "name": "Preksha", "enabled": True,
                                      "what": "1 scope item · 2 protocols", "used": "Never used"}
    assert fmt.usage_row({"at": None, "action": "ext.live", "status": "denied", "camera_id": 4,
                          "detail": {"code": "camera_not_allowed"}})["error"] == "camera_not_allowed"
    assert not fmt.valid({**fmt.empty_draft(), "name": " "})


def test_page_is_registered_like_the_web():
    assert "apiclients" in PAGES and PAGE_PERMS["apiclients"] == (Perm.ACCESS_MANAGE,)
    assert NAV_ORDER.index("apiclients") == NAV_ORDER.index("access") + 1


class FakeApi:
    def __init__(self):
        self.calls, self.clients = [], [dict(CLIENT)]

    def api_clients(self):
        self.calls.append(("list",))
        return [dict(c) for c in self.clients]

    def camera_name_duplicates(self):
        return [{"name": "Gate", "camera_ids": [1, 9]}]

    def api_client_usage(self, cid):
        self.calls.append(("usage", cid))
        return [{"at": "2026-12-01T10:00:00Z", "action": "ext.live", "status": "ok", "camera_id": 1}]

    def api_client_create(self, body):
        self.calls.append(("create", body))
        return {"client": {**CLIENT, "id": 9, "name": body["name"]}, "api_key": "snx_new_SECRET"}

    def api_client_update(self, cid, body):
        self.calls.append(("update", cid, body))
        return {**CLIENT, "name": body["name"]}

    def api_client_rotate(self, cid):
        self.calls.append(("rotate", cid))
        return {"client": CLIENT, "api_key": "snx_rot_SECRET"}

    def api_client_revoke_links(self, cid):
        self.calls.append(("revoke", cid))
        return CLIENT

    def api_client_delete(self, cid):
        self.calls.append(("delete", cid))
        self.clients = []


class Ctx(QObject):
    centralChanged = Signal()

    def __init__(self, api, perms=None):
        super().__init__()
        self.central, self.perms = api, perms
        self.errors, self.successes = [], []
        self.toasts = SimpleNamespace(error=self.errors.append, success=self.successes.append, info=lambda m: None)

    def can(self, *perms):
        return self.perms is None or any(int(p) in self.perms for p in perms)


@pytest.fixture
def store(monkeypatch):
    def fetch(self, name, fn, on_ok, track_error=True, on_err=None):
        on_ok(fn())

    def act(self, fn, success=None, after=None, on_error=None):
        r = fn()
        if success:
            self.ctx.toasts.success(success(r) if callable(success) else success)
        if after:
            after(r)

    monkeypatch.setattr(ApiClientsStore, "fetch", fetch)
    monkeypatch.setattr(ApiClientsStore, "act", act)
    api = FakeApi()
    return ApiClientsStore(Ctx(api)), api


def test_edit_and_save(store):
    s, api = store
    s.refresh()
    assert s.known and s.clients[0]["name"] == "Preksha" and s.duplicates[0]["ids"] == "#1, #9"
    s.select(3)
    assert s.draft["name"] == "Preksha" and not s.isDirty and not s.canSave and s.usage[0]["action"] == "live"
    s.setValue("name", "Preksha 2")
    s.setValue("field.gis", True)
    s.setProtocol("webrtc", True)
    s.setProtocol("rtsp", False)
    s.setCapability("publish", True)
    s.addScope("camera", 5, "Gate")
    s.addScope("camera", 5, "Gate")  # once
    assert s.isDirty and s.canSave and len(s.scopeRows) == 2
    s.save()
    body = api.calls[-1][2]
    assert api.calls[-1][:2] == ("update", 3) and body["name"] == "Preksha 2" and body["protocols"] == ["hls", "webrtc"]
    assert "publish" in body["capabilities"] and body["field_options"]["gis"] is True
    assert {"kind": "camera", "ref_id": 5} in body["scopes"] and not s.isDirty  # the saved client is the new start
    s.setValue("expires", "2027-13-01")
    s.save()
    assert s.ctx.errors[-1].startswith("Key expires")
    s.setValue("name", "x")
    s.reset()
    assert s.draft["name"] == "Preksha 2"


def test_create_shows_the_key_once_rotate_revoke_delete(store):
    s, api = store
    s.refresh()
    s.select(-1)
    assert s.isNew and not s.canSave
    s.setValue("name", "VA")
    s.save()
    assert s.newKey == "snx_new_SECRET" and s.newKeyName == "VA" and s.selectedId == 9
    s.clearKey()
    assert s.newKey == ""
    s.select(3)
    s.rotateKey()
    assert s.newKey == "snx_rot_SECRET"
    s.clearKey()
    s.revokeLinks()
    s.remove()
    assert ("revoke", 3) in api.calls and ("delete", 3) in api.calls and s.selectedId == 0 and s.clients == []


def test_needs_access_manage(store):
    _s, api = store
    other = ApiClientsStore(Ctx(api, perms=[1, 2]))
    api.calls.clear()
    other.refresh()
    assert api.calls == []
