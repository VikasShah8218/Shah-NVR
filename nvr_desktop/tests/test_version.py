"""Settings -> About (docs/VERSIONING_PLAN.md V1). The reader itself is tested in central_manager/tests."""

import httpx
import pytest
import respx

from app.core.api.central import CentralApi
from app.core.api.errors import ApiError
from app.core.format import Formatter
from app.core.version import BUILD
from app.core.version_compat import desktop_status
from app.features.dashboard.alerts import build_node_alerts
from app.features.settings.about_store import AboutStore
from tests.test_exports_page import sync  # noqa: F401  (fixture)
from tests.test_license_page import Ctx


class FakeApi:
    reply = {"version": "1.0.0", "commit": "61c3017", "built_at": None, "started_at": "2026-12-19T10:00:00Z"}

    def version(self):
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def test_shows_both_versions(sync):  # noqa: F811
    s = AboutStore(Ctx(FakeApi()))
    s.refresh()
    assert s.appVersion == BUILD.label and BUILD.version != "0.0.0"
    assert s.serverVersion == "1.0.0 (61c3017)" and s.serverStarted == "2026-12-19T10:00:00Z"
    assert BUILD.label in s.summary and "server 1.0.0 (61c3017)" in s.summary


def test_old_or_unreachable_server(sync):  # noqa: F811
    api = FakeApi()
    s = AboutStore(Ctx(api))
    s.refresh()
    api.reply = ApiError(404, "Not Found")
    s.ctx.centralChanged.emit()  # another server: nothing of the old one stays
    assert s.serverVersion == "Older than 1.0.0" and s.serverStarted == ""
    api.reply = ApiError(0, "unreachable")
    s.refresh()
    assert s.serverVersion == "Not available"


def test_node_version_text():
    f = Formatter()
    assert f.version("1.0.0+61c3017") == "1.0.0 (61c3017)"
    assert f.version("0.1.0") == "0.1.0" and f.version(None) == ""


@respx.mock
def test_api_call():
    route = respx.get("http://central:8000/api/v1/version").mock(return_value=httpx.Response(200, json=FakeApi.reply))
    assert CentralApi("http://central:8000").version()["version"] == "1.0.0" and route.called

# ---------------------------------------------------------------- V2: does this app fit the server? (V2_COMPAT_PLAN)


@pytest.mark.parametrize("mine, server, minimum, status", [
    ("1.2.0", "1.2.5", "1.0.0", "ok"),            # PATCH differs: fine
    ("1.1.0", "1.2.0", "1.0.0", "recommended"),
    ("1.3.0", "1.2.0", "1.0.0", "recommended"),   # app newer than the server
    ("1.9.0", "1.10.0", "1.0.0", "recommended"),  # numbers, not text
    ("1.2.0", "2.0.0", "1.0.0", "needed"),        # other MAJOR
    ("1.2.0", "1.4.0", "1.3.0", "needed"),        # below the server's minimum
    ("0.0.0", "1.2.0", "1.0.0", "ok"),            # app without a version: nothing to say
    ("1.2.0", None, None, "ok"),                  # server older than V2 / unknown
])
def test_desktop_rules(mine, server, minimum, status):
    got, note = desktop_status(mine, server, minimum)
    assert got == status and (note == "") == (status == "ok")


def test_banner_when_the_app_is_too_old(sync, monkeypatch):  # noqa: F811
    from app.features.settings import about_store

    monkeypatch.setattr(about_store, "BUILD", about_store.Build("1.0.0", "abc1234"))
    api = FakeApi()
    api.reply = {**FakeApi.reply, "version": "1.4.0", "min_desktop": "1.3.0"}
    s = AboutStore(Ctx(api))
    s.refresh()
    assert s.banner and s.compatStatus == "needed" and "Install version 1.3.0" in s.compatNote
    api.reply = {**FakeApi.reply, "version": "1.1.0", "min_desktop": "1.0.0"}
    s.refresh()
    assert not s.banner and s.compatStatus == "recommended" and "older than the server" in s.compatNote
    api.reply = {**FakeApi.reply, "version": "1.0.3", "min_desktop": "1.0.0"}
    s.refresh()
    assert not s.banner and (s.compatStatus, s.compatNote) == ("ok", "")


def test_red_node_version_is_a_dashboard_alert_yellow_is_not():
    base = {"state": "READY", "metrics": {}, "volumes": [], "offline_recordings_bytes": 0}
    nodes = [{**base, "id": 1, "name": "old", "version_status": "needed", "version_note": "version 0.9.0 is too old"},
             {**base, "id": 2, "name": "minor", "version_status": "recommended", "version_note": "older"},
             {**base, "id": 3, "name": "fine", "version_status": "ok", "version_note": ""}]
    alerts = [a for a in build_node_alerts(nodes) if "update" in a["title"]]
    assert [(a["title"], a["level"], a["detail"]) for a in alerts] == [
        ("old: update needed", "danger", "version 0.9.0 is too old")]


@respx.mock
def test_every_call_says_which_app_version_it_is():
    route = respx.get("http://central:8000/api/v1/version").mock(return_value=httpx.Response(200, json=FakeApi.reply))
    CentralApi("http://central:8000").version()
    assert route.calls.last.request.headers["X-Client-Version"] == BUILD.full
