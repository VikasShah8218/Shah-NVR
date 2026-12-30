"""Desktop Map page (docs/DESKTOP_MAP_PLAN.md): map links → desktop pages, the page's file server, the central
passthrough, MapHost, the Live grid for a list of cameras."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import respx

from app.core.api.central import CentralApi
from app.core.auth.permissions import NAV_ORDER, PAGE_FEATURES, PAGE_PERMS, CAMERA_READ, licensed
from app.core.router import PAGES
from app.features.live.layouts import layout_for_count
from app.features.map import embed
from app.features.map.host import MapHost
from app.features.map.links import desktop_target, map_path

BASE = "http://central.test"


def test_map_page_is_registered_like_the_web_route():
    assert "map" in PAGES and PAGE_PERMS["map"] == CAMERA_READ and PAGE_FEATURES["map"] == "MAP"
    assert NAV_ORDER.index("map") == NAV_ORDER.index("groups") + 1  # between Groups and Locations
    assert not licensed("map", {"EVENTS"}) and licensed("map", {"MAP"}) and licensed("map", None)


def test_map_links_become_desktop_pages():
    assert desktop_target("/cameras/12") == {"page": "camera", "id": 12, "params": {}}
    t = desktop_target("/playback?camera=7&t=2026-12-29T10:00:00.000Z")
    assert t["page"] == "playback" and t["params"]["camera"] == 7
    assert t["params"]["t"] == int(datetime(2026, 12, 29, 10, tzinfo=timezone.utc).timestamp() * 1000)
    assert desktop_target("/playback?camera=7&t=garbage")["params"] == {"camera": 7}
    assert desktop_target("/live?cameras=3,x,4,0,5")["live"] == {"cameras": [3, 4, 5]}
    assert desktop_target("/live?cameras=" + ",".join(str(i) for i in range(1, 30)))["live"]["cameras"] == list(range(1, 17))
    assert desktop_target("/live?location=9&name=Pole%20P1")["live"] == {"location": 9, "name": "Pole P1"}
    assert "live" not in desktop_target("/live")
    assert desktop_target("/locations")["page"] == "locations"
    assert desktop_target("/settings?tab=license")["params"] == {"tab": "license"}
    assert desktop_target("/cameras/abc") is None and desktop_target("/nowhere") is None
    assert map_path(5) == "/map?camera=5" and map_path(0) == "/map"


def test_page_files_stay_inside_the_page_folder(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / embed.ENTRY).write_text("<html>")
    (tmp_path / "assets" / "a.js").write_text("x")
    (tmp_path.parent / "secret.txt").write_text("no")
    assert embed.resolve("/", tmp_path) == tmp_path / embed.ENTRY
    assert embed.resolve("/assets/a.js", tmp_path) == (tmp_path / "assets" / "a.js").resolve()
    assert embed.resolve("/../secret.txt", tmp_path) is None
    assert embed.resolve("/assets/../../secret.txt", tmp_path) is None
    assert embed.resolve("/assets", tmp_path) is None and embed.resolve("/missing.js", tmp_path) is None
    assert embed.content_type(tmp_path / "x.mjs") == "text/javascript"
    assert embed.content_type(tmp_path / "x.woff2") == "font/woff2"
    assert embed.embed_built(tmp_path) and not embed.embed_built(tmp_path / "assets")


class Auth:
    def __init__(self):
        self.reports, self.refreshed = [], 0

    def token(self):
        return "old"

    def valid_token(self):
        return "old"

    def refresh_after_expired(self, stale):
        self.refreshed += 1
        return "new"

    def report(self, code):
        self.reports.append(code)


@respx.mock
def test_passthrough_sends_the_session_and_returns_errors_as_they_are():
    auth = Auth()
    seen = []

    def answer(request):
        seen.append(request.headers.get("Authorization"))
        if request.headers["Authorization"] == "Bearer old":
            return httpx.Response(401, headers={"X-Auth-Error": "token_expired"})
        return httpx.Response(404, json={"detail": "No boundaries"})

    respx.get(f"{BASE}/api/v1/map/boundaries").mock(side_effect=answer)
    status, kind, body = CentralApi(BASE, auth).passthrough("GET", "/api/v1/map/boundaries")
    assert (status, kind) == (404, "application/json") and "No boundaries" in body
    assert seen == ["Bearer old", "Bearer new"] and auth.refreshed == 1

    route = respx.post(f"{BASE}/api/v1/map/thumbnails").mock(return_value=httpx.Response(200, json={"items": {}}))
    assert CentralApi(BASE).passthrough("POST", "/api/v1/map/thumbnails", "application/json", '{"camera_ids":[1]}')[0] == 200
    assert route.calls[0].request.content == b'{"camera_ids":[1]}'
    assert route.calls[0].request.headers["Content-Type"] == "application/json"


def test_passthrough_only_reaches_the_central_api():
    api = CentralApi(BASE)
    assert api.passthrough("GET", "/docs")[0] == 400
    assert api.passthrough("GET", "/api/v1/../admin")[0] == 400
    assert api.passthrough("TRACE", "/api/v1/cameras")[0] == 400


@respx.mock
def test_passthrough_unreachable_is_status_zero():
    respx.get(f"{BASE}/api/v1/map/config").mock(side_effect=httpx.ConnectError("down"))
    assert CentralApi(BASE).passthrough("GET", "/api/v1/map/config") == (0, "", "")


class FakeRouter:
    def __init__(self):
        self.calls = []

    def go(self, page, item_id=0, params=None):
        self.calls.append((page, item_id, params))


class FakeLive:
    def __init__(self):
        self.calls = []

    def playCameras(self, ids):
        self.calls.append(("cameras", ids))

    def playLocation(self, node_id, name):
        self.calls.append(("location", node_id, name))

    def ensureUrls(self, camera_id):
        self.calls.append(("urls", camera_id))


def host(auth=None):
    ctx = SimpleNamespace(auth=auth, prefs=SimpleNamespace(nodeAccess="lan"), central=None)
    return MapHost(ctx, FakeRouter(), FakeLive())


def test_host_links_play_on_live_then_open_the_page():
    h = host()
    h.navigate("/live?cameras=1,2,3")
    h.navigate("/live?location=4&name=P4")
    h.navigate("/cameras/9")
    h.navigate("/somewhere")
    assert h.live.calls == [("cameras", [1, 2, 3]), ("location", 4, "P4")]
    assert h.router.calls == [("live", 0, {}), ("live", 0, {}), ("camera", 9, {})]


def test_host_init_user_session_and_start_path():
    h = host()
    h.prepare(12)
    h.saveSession("nvr-map-view", '{"zoom": 9}')
    init = h.init
    assert init["path"] == "/map?camera=12" and init["session"] == {"nvr-map-view": '{"zoom": 9}'}
    assert init["user"]["is_admin"] and not init["authEnabled"] and init["nodeAccess"] == "lan" and init["webUrl"] == ""
    h.prepare(0)
    assert h.init["path"] == "/map"
    signed = SimpleNamespace(state="signed_in", enabled=True, user={
        "id": "5", "username": "op", "display_name": "Op", "is_admin": False, "permissions": [1, 2], "roles": ["Viewer"],
        "scope": {"all_cameras": False}})
    init = host(signed).init
    assert init["authEnabled"] and init["user"]["permissions"] == [1, 2] and "scope" not in init["user"]


def test_host_video_box_and_big_view():
    h = host()
    changes, expands = [], []
    h.videoChanged.connect(lambda: changes.append(h.videoCamera))
    h.expandRequested.connect(lambda c, p: expands.append((c, p)))
    h.video(3, "sub", 10, 20, 300, 170)
    h.video(3, "sub", 10, 20, 300, 170)  # same box: nothing new
    h.video(3, "sub", 10, 25, 300, 170)
    assert changes == [3, 3] and h.videoProfile == "sub" and h.videoRect.y() == 25
    assert h.live.calls == [("urls", 3)]  # stream addresses fetched once per camera
    h.videoHide()
    h.videoHide()
    assert changes == [3, 3, 0] and h.videoCamera == 0
    h.expand(3, "main")
    assert expands == [(3, "main")]


def test_layout_for_a_list_of_cameras():
    assert layout_for_count(3, 9, "3x3") == "3x3"   # it fits: keep the user's layout
    assert layout_for_count(3, 1, "1") == "2x2"
    assert layout_for_count(7, 4, "2x2") == "3x3"
    assert layout_for_count(12, 9, "1+5") == "4x4"
    assert layout_for_count(40, 9, "3x3") == "4x4"


def test_chromium_flags_are_added_to_what_is_set():
    assert embed.chromium_flags("") == embed.CHROMIUM_FLAGS
    assert embed.chromium_flags(" --foo ") == "--foo " + embed.CHROMIUM_FLAGS
    assert "CalculateNativeWinOcclusion" in embed.CHROMIUM_FLAGS


def test_node_probe_only_pings_and_answers_back():
    from app.features.map import host as host_mod
    assert host_mod.is_ping_url("http://192.168.1.3:7100/api/v1/ping")
    assert host_mod.is_ping_url("https://node.example/x/api/v1/ping")
    for bad in ("http://192.168.1.3:7100/api/v1/status", "file:///c:/api/v1/ping", "http://h/api/v1/ping?x=1",
                "http:///api/v1/ping", "nvrmap://app/api/v1/ping"):
        assert not host_mod.is_ping_url(bad), bad
    h = host()
    got = []
    h.probed.connect(lambda i, ok: got.append((i, ok)))
    h.probe(4, "http://192.168.1.3:7100/api/v1/status")
    assert got == [(4, False)]


@respx.mock
def test_node_probe_rule():
    from app.features.map.host import reachable
    respx.get("http://n1/api/v1/ping").mock(return_value=httpx.Response(401))
    respx.get("http://n2/api/v1/ping").mock(return_value=httpx.Response(502))
    respx.get("http://n3/api/v1/ping").mock(side_effect=httpx.ConnectError("no"))
    assert reachable("http://n1/api/v1/ping") and not reachable("http://n2/api/v1/ping") and not reachable("http://n3/api/v1/ping")


def test_cpu_mode_forces_webgl_for_the_map_only_then():
    assert "--use-gl=angle" not in embed.chromium_flags("", "gpu")
    cpu = embed.chromium_flags("", "cpu")
    assert "--use-angle=d3d11" in cpu and "--disable-gpu-compositing" in cpu and embed.CHROMIUM_FLAGS in cpu
