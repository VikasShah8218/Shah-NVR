"""Settings -> About (docs/VERSIONING_PLAN.md V1). The reader itself is tested in central_manager/tests."""

import httpx
import respx

from app.core.api.central import CentralApi
from app.core.api.errors import ApiError
from app.core.format import Formatter
from app.core.version import BUILD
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
