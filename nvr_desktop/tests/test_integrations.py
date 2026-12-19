"""Settings -> Integrations (docs/DESKTOP_PARITY_PLAN.md D2): helpers + store, port of IntegrationsTab.tsx."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal

from app.features.settings import integrations as fmt
from app.features.settings.integrations_store import IntegrationsStore

ENTRIES = [
    {"key": "SW", "group": "ens", "kind": "switch", "label": "Accept", "env": True, "effective": False, "editable": True},
    {"key": "ORIGINS", "group": "ens", "kind": "list", "item": "origin", "label": "Origins", "env": ["http://a"],
     "ui": ["https://b"], "editable": True},
    {"key": "CERTS", "group": "ens", "kind": "certs", "label": "Certs", "ui_pems": ["P1", "P2"], "editable": True,
     "certs": [{"fingerprint": "f1", "days_left": 400, "names": [], "not_after": "2028-01-01T00:00:00Z"},
               {"fingerprint": "f2", "days_left": 10, "names": ["x"], "not_after": "2027-01-01T00:00:00Z"}]},
    {"key": "VA_POLL", "group": "va", "kind": "value", "item": "int", "label": "Poll", "lo": 5, "hi": 600, "ui": 30,
     "effective": 30, "source": "ui", "editable": True},
    {"key": "LOCKED", "group": "va", "kind": "value", "item": "str", "label": "Locked", "effective": "x",
     "source": "env", "editable": False},
]


def test_groups_rows_and_flags():
    gs = fmt.groups({"entries": ENTRIES}, manage=True)
    assert [g["id"] for g in gs] == ["ens", "va"] and gs[1]["test"] == "va"
    sw, lst, certs = gs[0]["entries"]
    assert sw["state"] == "Paused" and sw["tone"] == "warning" and sw["canEdit"]
    assert lst["envItems"] == ["http://a"] and lst["uiItems"] == ["https://b"]
    assert [c["warn"] for c in certs["certRows"]] == [False, True] and certs["certRows"][0]["namesText"].endswith("listed")
    poll, locked = gs[1]["entries"]
    assert poll["uiText"] == "30" and poll["sourceText"] == "this page" and poll["placeholder"] == "allowed 5 – 600"
    assert not locked["canEdit"] and locked["sourceText"] == ".env"
    assert not any(e["canEdit"] for g in fmt.groups({"entries": ENTRIES}, manage=False) for e in g["entries"])
    flags = fmt.status_flags({"ens_key_set": True, "ens_key_fingerprint": "ab12", "satark_auth_mode": "lan"})
    assert [f["ok"] for f in flags] == [True, True, False, False] and flags[1]["text"] == "Satark LAN mode"
    assert fmt.value_to_send({"item": "int"}, "45") == 45 and fmt.value_to_send({"item": "url"}, "http://x") == "http://x"
    assert fmt.remove_cert(ENTRIES[2], "f2") == ["P1"]


class FakeApi:
    def __init__(self):
        self.calls = []
        self.data = {"edit_enabled": True, "status": {}, "entries": ENTRIES}

    def runtime_settings(self):
        self.calls.append(("get",))
        return self.data

    def runtime_save(self, key, value):
        self.calls.append(("save", key, value))
        return {"label": key}

    def runtime_clear(self, key):
        self.calls.append(("clear", key))
        return {"label": key}

    def runtime_parse_certificate(self, pem):
        self.calls.append(("parse",))
        return {"certs": [{"fingerprint": "f1", "days_left": 400, "names": []},
                          {"fingerprint": "f9", "days_left": 400, "names": []}]}

    def runtime_test(self, service):
        self.calls.append(("test", service))
        return {"ok": service == "gis", "message": "fine" if service == "gis" else "bad login"}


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
        try:
            r = fn()
        except Exception as exc:  # noqa: BLE001
            if on_err:
                on_err(exc)
            return
        on_ok(r)

    def act(self, fn, success=None, after=None, on_error=None):
        r = fn()
        if success:
            self.ctx.toasts.success(success(r) if callable(success) else success)
        if after:
            after(r)

    monkeypatch.setattr(IntegrationsStore, "fetch", fetch)
    monkeypatch.setattr(IntegrationsStore, "act", act)
    api = FakeApi()
    return IntegrationsStore(Ctx(api)), api


def test_changes_send_the_page_list(store):
    s, api = store
    s.refresh()
    assert s.known and s.canManage and len(s.groups) == 2
    s.addItem("ORIGINS", " https://c ")
    assert ("save", "ORIGINS", ["https://b", "https://c"]) in api.calls
    s.addItem("ORIGINS", "https://b")  # already there: nothing sent
    assert sum(1 for c in api.calls if c[:2] == ("save", "ORIGINS")) == 1
    s.removeItem("ORIGINS", "https://b")
    assert ("save", "ORIGINS", []) in api.calls
    s.setSwitch("SW", False)
    assert ("save", "SW", "paused") in api.calls
    s.saveValue("VA_POLL", "45")
    assert ("save", "VA_POLL", 45) in api.calls
    s.saveValue("VA_POLL", "abc")
    assert s.ctx.errors[-1] == "Enter a number"
    s.clear("VA_POLL")
    assert ("clear", "VA_POLL") in api.calls
    s.removeCertificate("CERTS", "f1")
    assert ("save", "CERTS", ["P2"]) in api.calls


def test_certificate_check_and_trust(store):
    s, api = store
    s.refresh()
    s.checkCertificate("NEW PEM")
    assert [c["known"] for c in s.preview] == [True, False]
    s.trustCertificate("CERTS")
    assert ("save", "CERTS", ["P1", "P2", "NEW PEM"]) in api.calls and s.preview == []


def test_test_buttons_and_permissions(store):
    s, api = store
    s.refresh()
    s.test("gis")
    s.test("va")
    assert s.tests["gis"] == {"state": "ok", "text": "fine"} and s.tests["va"]["state"] == "fail"
    viewer = IntegrationsStore(Ctx(api, perms=[23]))  # NODES_MANAGE: may read, not change
    viewer.refresh()
    assert viewer.known and not viewer.canManage and viewer.viewOnly
    viewer.addItem("ORIGINS", "https://z")
    assert not any(c[:2] == ("save", "ORIGINS") and "https://z" in c[2] for c in api.calls)
    nobody = IntegrationsStore(Ctx(api, perms=[1]))
    api.calls.clear()
    nobody.refresh()
    assert api.calls == []


def test_unchanged_poll_keeps_the_rows(store):
    s, _api = store
    seen = []
    s.changed.connect(lambda: seen.append(1))
    s.refresh()
    s.refresh()
    assert len(seen) == 1
