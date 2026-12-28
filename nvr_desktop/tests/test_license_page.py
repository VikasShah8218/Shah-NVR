"""Settings -> License (docs/LICENSING_PLAN.md L5): store, licensed pages, API calls."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
import respx
from PySide6.QtCore import QCoreApplication, QObject, Signal

from app.core.api.central import CentralApi
from app.core.api.errors import ApiError
from app.core.auth.permissions import NAV_ORDER, PAGE_FEATURES, PAGE_PERMS, licensed, start_page
from app.features.license import store as ls
from app.features.license.store import LicenseStore
from tests.test_exports_page import sync  # noqa: F401  (fixture)

BASE = "http://central:8000"
qapp = QCoreApplication.instance() or QCoreApplication([])

FEATURES = ["EVENTS", "PTZ", "ENCODER", "EVIDENCE", "FAILOVER", "BACKFILL", "ONVIF_SERVER", "HIERARCHY",
            "EXTERNAL_API", "ESSI", "MAP"]


def lic(state="active", tier="Small", enabled=("EVENTS", "PTZ", "ENCODER"), **extra) -> dict:
    d = {"state": state, "source": "key", "tier": tier, "days_left": 300, "expires_at": "2027-10-15T00:00:00Z",
         "serial": 4242, "machine_bound": True, "machine_code": "AB12-CD34", "cameras_max": 32, "cameras_used": 23,
         "nodes_max": 1, "nodes_used": 1, "message": "", "installed_at": None, "installed_by": "admin",
         "key_hint": "ABCDE…VWXYZ",
         "features": [{"key": k, "label": k.title(), "enabled": k in enabled} for k in FEATURES]}
    d.update(extra)
    return d


class FakeAuth(QObject):
    sessionStarted = Signal()

    def __init__(self):
        super().__init__()
        self.features = "unset"

    def set_features(self, features):
        self.features = features


class FakeApi:
    def __init__(self):
        self.calls: list[tuple] = []
        self.data = lic()
        self.fail: Exception | None = None

    def license(self):
        self.calls.append(("get",))
        if self.fail:
            raise self.fail
        return dict(self.data)

    def license_activate(self, key):
        self.calls.append(("activate", key))
        if key == "bad":
            raise ApiError(400, "Typing mistake in the key: check it and try again", code="typo")
        self.data = lic(tier="Medium", enabled=FEATURES[:8])
        return dict(self.data)

    def license_remove(self):
        self.calls.append(("remove",))
        self.data = lic(state="trial", tier="Trial", enabled=FEATURES, serial=None)
        return dict(self.data)


class Ctx(QObject):
    centralChanged = Signal()

    def __init__(self, api):
        super().__init__()
        self.central = api
        self.auth = FakeAuth()
        self.errors: list[str] = []
        self.successes: list[str] = []
        self.toasts = SimpleNamespace(error=self.errors.append, success=self.successes.append, info=lambda _t: None)

    def can(self, *perms):
        return True


@pytest.fixture
def now_runs(monkeypatch):
    monkeypatch.setattr(ls, "run_task", lambda fn, ok, err: _run(fn, ok, err))


def _run(fn, ok, err):
    try:
        result = fn()
    except Exception as exc:  # noqa: BLE001
        err(exc)
        return
    ok(result)


# ------------------------------------------------------------------ helpers
def test_text_helpers():
    assert ls.tone("active") == "ok" and ls.tone("grace") == "warn" and ls.tone("tampered") == "bad"
    assert ls.usage_text(23, 32) == "23 / 32" and ls.usage_text(3, None) == "3 / unlimited"
    assert ls.usage_percent(32, 32) == 100 and ls.usage_percent(5, None) == 0
    assert ls.expires_text({"expires_at": None}) == "Never expires"
    assert "300 days left" in ls.expires_text({"expires_at": "2027-10-15T00:00:00Z", "days_left": 300})


def test_licensed_pages_and_start_page():
    assert PAGE_FEATURES["exports"] == "EVIDENCE" and set(PAGE_FEATURES) <= set(PAGE_PERMS)
    assert licensed("exports", None)  # unknown yet: shown, the server still refuses
    assert not licensed("exports", {"EVENTS"}) and licensed("cameras", set())
    assert start_page(True, [], set()) == NAV_ORDER[0]


# ------------------------------------------------------------------ store
def test_store_loads_and_tells_auth_the_features(sync):  # noqa: F811
    ctx = Ctx(FakeApi())
    s = LicenseStore(ctx)
    s.refresh()
    assert s.loaded and s.tier == "Small" and s.stateText == "Active" and s.tone == "ok" and not s.banner
    assert s.camerasText == "23 / 32" and s.camerasPercent == 72 and s.nodesText == "1 / 1"
    assert s.keyText == "#4242 · ABCDE…VWXYZ · for this machine only" and s.machineCode == "AB12-CD34"
    assert ctx.auth.features == ["EVENTS", "PTZ", "ENCODER"]
    assert [f["enabled"] for f in s.features][:4] == [True, True, True, False]


def test_banner_states(sync):  # noqa: F811
    api = FakeApi()
    s = LicenseStore(Ctx(api))
    for state, banner in (("trial", False), ("expiring", True), ("grace", True), ("restricted", True),
                          ("tampered", True)):
        api.data = lic(state=state, message=f"{state} text")
        s.refresh()
        assert s.banner is banner and s.message == f"{state} text"


def test_activate_applies_at_once_and_bad_key_shows_inline(sync, now_runs):  # noqa: F811
    ctx = Ctx(FakeApi())
    s = LicenseStore(ctx)
    s.refresh()
    cleared = []
    s.activated.connect(lambda: cleared.append(True))
    s.activate("bad")
    assert "Typing mistake" in s.keyError and not s.busy and not cleared and ctx.errors == []
    s.activate("  abcde-fghij  ")
    assert s.tier == "Medium" and s.keyError == "" and cleared == [True]
    assert "EVIDENCE" in ctx.auth.features and ctx.successes == ["License installed: Medium"]
    s.remove()
    assert s.stateText == "Trial" and not s.hasKey


def test_older_central_without_licensing_shows_every_page(sync):  # noqa: F811
    api = FakeApi()
    api.fail = ApiError(404, "Not Found")
    ctx = Ctx(api)
    s = LicenseStore(ctx)
    s.refresh()
    assert not s.loaded and ctx.auth.features is None


# ------------------------------------------------------------------ API
@respx.mock
def test_api_calls():
    api = CentralApi(BASE)
    respx.get(f"{BASE}/api/v1/license").mock(return_value=httpx.Response(200, json=lic()))
    post = respx.post(f"{BASE}/api/v1/license").mock(return_value=httpx.Response(200, json=lic(tier="Large")))
    respx.delete(f"{BASE}/api/v1/license").mock(return_value=httpx.Response(200, json=lic(state="trial")))
    assert api.license()["tier"] == "Small"
    assert api.license_activate("k")["tier"] == "Large"
    assert post.calls.last.request.content == b'{"key":"k"}'
    assert api.license_remove()["state"] == "trial"
    respx.post(f"{BASE}/api/v1/license").mock(return_value=httpx.Response(
        400, json={"detail": {"code": "typo", "message": "Typing mistake in the key"}}))
    with pytest.raises(ApiError) as e:
        api.license_activate("x")
    assert e.value.code == "typo" and "Typing mistake" in e.value.message


def test_session_pages_hide_unlicensed():
    from app.core.auth.session import AuthSession

    auth = AuthSession.__new__(AuthSession)
    QObject.__init__(auth)
    auth._user = {"is_admin": True, "permissions": []}
    auth._state = "disabled"
    auth._enabled = False
    assert auth._pages()["exports"] is True
    auth.set_features(["EVENTS"])
    pages = auth._pages()
    assert pages["exports"] is False and pages["events"] is True and pages["cameras"] is True
    assert auth.start_page() == NAV_ORDER[0]
