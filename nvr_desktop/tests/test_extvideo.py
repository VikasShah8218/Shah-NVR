"""External videos on the desktop (docs/ESSI-Service-doc/32_EXTERNAL_VIDEO_DESKTOP_PLAN.md §6): pure helpers, the
API calls, the two stores (filters, polling only while open and allowed, actions, link route lan / public / auto,
fresh link per play + one refresh after a player error), downloads (name, .part file, progress) and token masking.
No server: respx for the API, a fake API for the stores, BaseStore.fetch / act run synchronously."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import pytest
import respx
from PySide6.QtCore import QCoreApplication, QObject, Signal

from app.core.api.central import CentralApi
from app.core.api.errors import ApiError
from app.core.auth.permissions import NAV_ORDER, PAGE_PERMS, PERM_LABELS, Perm, allows
from app.core.downloads import disposition_name, download_to, safe_name
from app.core.redact import redact
from app.core.router import PAGES
from app.features.extvideo import format as fmt
from app.features.extvideo import store as ev
from app.features.extvideo.store import ExtVideoDetailStore, ExtVideoStore
from app.core.store import BaseStore



@pytest.fixture
def sync(monkeypatch):
    """BaseStore.fetch / act run at once (no worker thread); act reports like the real one."""
    def fetch(self, name, fn, on_ok, track_error=True, on_err=None):
        try:
            result = fn()
        except Exception as exc:
            if on_err:
                on_err(exc)
            return
        on_ok(result)

    def act(self, fn, success=None, after=None, on_error=None):
        try:
            result = fn()
        except Exception as exc:
            self.ctx.toasts.error(str(exc))
            if on_error:
                on_error(exc)
            return
        if success:
            self.ctx.toasts.success(success(result) if callable(success) else success)
        if after:
            after(result)

    monkeypatch.setattr(BaseStore, "fetch", fetch)
    monkeypatch.setattr(BaseStore, "act", act)


BASE = "http://central:8000"
qapp = QCoreApplication.instance() or QCoreApplication([])
STATUS = {"enabled": True, "ens_key_set": True, "ens_key_fingerprint": "68f53d7f",
          "ens_origins": ["http://192.168.1.3:8765"], "ttl_days": 30, "fixed_node_id": None, "stored_bytes": 2048,
          "counts": {"completed": 3, "pending": 1, "downloading": 1, "error": 2},
          "nodes": [{"node_id": 2, "name": "node-1", "online": True, "enabled": True, "free_bytes": 10 * 1024 ** 3,
                     "used_bytes": 1, "busy": False, "chosen": True}]}
MEETING = {"id": 5, "source": "ens", "source_system": "trinetra", "external_ref": "bridge-1a2b", "title": "Notify",
           "started_at": "2026-12-05T10:00:00Z", "ended_at": None, "created_at": "2026-12-05T11:00:00Z",
           "participant_count": 1, "items_total": 2, "items_ready": 1, "items_failed": 1, "items_active": 0,
           "total_bytes": 1000}
READY = {"id": "ev_1", "original_filename": "1.mkv", "scope": "room_composite", "participant_name": None,
         "status": "completed", "content_type": "video/mp4", "size_bytes": 898182196, "size_expected": 979657783,
         "received_bytes": 979657783, "duration_seconds": 4161.6, "attempts": 1, "last_error": None, "node_id": 2,
         "node_name": "node-1", "created_at": "2026-12-05T11:00:00Z"}
FAILED = {**READY, "id": "ev_2", "original_filename": "p1.mp4", "scope": "participant", "participant_name": "Asha",
          "status": "error", "size_bytes": 0, "size_expected": 1000, "attempts": 5, "last_error": "Link expired",
          "node_id": None, "node_name": None}


# ---------------------------------------------------------------------------------------------- pure helpers
def test_texts_match_the_web():
    assert fmt.duration_text(4161.6) == "1:09:22" and fmt.duration_text(245) == "4:05" and fmt.duration_text(None) == "—"
    assert fmt.clock(0) == "0:00" and fmt.clock(61) == "1:01"
    assert fmt.file_label(READY) == "Whole meeting" and fmt.file_label(FAILED) == "Participant: Asha"
    assert fmt.file_label({"scope": "x"}) == "File"
    row = fmt.file_row(READY)
    assert row["ready"] and row["statusLabel"] == "Ready" and row["tone"] == "success" and row["icon"] == "users"
    assert row["meta"] == "856.6 MB · 1:09:22 · on node-1" and row["errorText"] == ""
    bad = fmt.file_row(FAILED)
    assert bad["failed"] and bad["errorText"] == "Link expired" and bad["meta"].endswith("· try 5")
    going = fmt.file_row({**FAILED, "status": "downloading", "received_bytes": 250, "last_error": "old"})
    assert going["statusLabel"] == "Downloading 25%" and going["tone"] == "info" and going["errorText"] == ""
    c = fmt.collection_row(MEETING)
    assert c["titleText"] == "Notify" and c["subText"] == "bridge-1a2b · 1 participant" and c["sourceLabel"] == "Trinetra"
    assert fmt.collection_row({**MEETING, "title": None, "started_at": None})["startedAt"] == MEETING["created_at"]


def test_detail_rows_and_participants():
    rows = fmt.detail_rows({**MEETING, "reason": "external_meeting_ended", "description": "d",
                            "alert": {"message": "Fire", "event_type": "test"}, "created_by": {"username": "control1"}})
    labels = [r["label"] for r in rows]
    assert labels == ["Started", "Ended", "Received", "Created by", "Alert", "Ended by", "Description"]
    assert rows[4]["value"] == "Fire (test)" and rows[5]["value"] == "external meeting ended"
    assert fmt.detail_rows(MEETING)[3:] == []
    assert fmt.participant_rows([{"identity": "t:1"}, "junk"]) == [{"name": "t:1", "role": "—", "joined_at": "",
                                                                     "left_at": ""}]


def test_status_cards():
    assert fmt.status_cards(None) == [] and fmt.status_cards({"enabled": False}) == []
    cards = fmt.status_cards(STATUS)
    assert [c["label"] for c in cards] == ["Stored", "Files ready", "Downloading", "ENS"]
    assert cards[0]["hint"] == "node-1: 10.0 GB free" and cards[0]["tone"] == "info"
    assert cards[1]["value"] == "3" and cards[1]["hint"] == "kept 30 days"
    assert cards[2]["value"] == "2" and cards[2]["hint"] == "2 failed" and cards[2]["tone"] == "danger"
    assert cards[3]["value"] == "key 68f53d7f" and cards[3]["tone"] == "success"
    off = fmt.status_cards({**STATUS, "ens_key_set": False, "ens_origins": [], "ttl_days": 0, "counts": {},
                            "nodes": [{**STATUS["nodes"][0], "online": False}]})
    assert off[0]["hint"].endswith("(offline)") and off[0]["tone"] == "warning"
    assert off[1]["hint"] == "kept until deleted" and off[3]["value"] == "key not set"
    assert off[3]["hint"] == "no download origin set" and off[3]["tone"] == "warning"
    assert fmt.status_cards({**STATUS, "nodes": []})[0]["hint"] == "No storing node reports in"


def test_download_names():
    assert fmt.download_name("bridge-1a2b", "1.mp4", READY) == "bridge-1a2b_1.mp4"
    assert fmt.download_name("", "", READY) == "1.mkv"
    assert fmt.download_name("room", "", {"id": "ev_9"}) == "room_ev_9.mp4"
    assert fmt.download_name("a/b:c", "..\\x?.mp4", READY) == "b_c_x_.mp4"
    assert fmt.download_name("r", "r_1.mp4", READY) == "r_1.mp4"  # no double prefix
    assert safe_name(" . ") == "file" and safe_name("con<>.mp4") == "con_.mp4"
    assert disposition_name('attachment; filename="1.mp4"') == "1.mp4"
    assert disposition_name("attachment; filename*=UTF-8''r%C3%A9union.mp4") == "réunion.mp4"
    assert disposition_name(None) == "" and fmt.base_url("http://10.0.0.5:7100/api/v1/x?t=1") == "http://10.0.0.5:7100"


def test_tokens_are_masked_in_logs():
    url = "http://node:7100/api/v1/extvideo/ev_1/file?t=eyJ.a.b&download=1"
    assert redact(url) == "http://node:7100/api/v1/extvideo/ev_1/file?t=***&download=1"
    assert redact("x?access_token=abc&format=t=1") == "x?access_token=***&format=t=1"
    assert redact("start=3&at=5") == "start=3&at=5"


def test_page_and_permissions():
    assert "extvideo" in PAGES and "extvideo" in NAV_ORDER
    assert NAV_ORDER.index("access") < NAV_ORDER.index("extvideo") < NAV_ORDER.index("audit")  # as on the web
    assert PERM_LABELS[8] == "External videos view" and PERM_LABELS[26] == "External videos manage"
    assert allows(False, [8], PAGE_PERMS["extvideo"]) and allows(False, [26], PAGE_PERMS["extvideo"])
    assert not allows(False, [1, 2], PAGE_PERMS["extvideo"])


# ---------------------------------------------------------------------------------------------- API
@respx.mock
def test_api_calls():
    api = CentralApi(BASE)
    route = respx.get(f"{BASE}/api/v1/extvideo/collections").mock(
        return_value=httpx.Response(200, json={"total": 1, "items": [MEETING]}))
    rows, total = api.extvideo_collections(q=" notify ", source_system="trinetra", state="failed", limit=25, offset=25)
    assert total == 1 and rows[0]["id"] == 5
    assert dict(route.calls.last.request.url.params) == {"q": "notify", "source_system": "trinetra", "state": "failed",
                                                         "limit": "25", "offset": "25"}
    api.extvideo_collections()
    assert dict(route.calls.last.request.url.params) == {"limit": "25", "offset": "0"}
    respx.get(f"{BASE}/api/v1/extvideo/status").mock(return_value=httpx.Response(200, json=STATUS))
    assert api.extvideo_status()["ens_key_fingerprint"] == "68f53d7f"
    respx.get(f"{BASE}/api/v1/extvideo/collections/5").mock(return_value=httpx.Response(200, json=MEETING))
    assert api.extvideo_collection(5)["title"] == "Notify"
    link = respx.get(f"{BASE}/api/v1/extvideo/items/ev_1/link").mock(
        return_value=httpx.Response(200, json={"url": "http://n/x?t=1", "expires_at": None}))
    assert api.extvideo_link("ev_1")["url"] == "http://n/x?t=1"
    assert dict(link.calls.last.request.url.params) == {"access": "lan"}
    api.extvideo_link("ev_1", download=True, access="public")
    assert dict(link.calls.last.request.url.params) == {"access": "public", "download": "true"}
    api.extvideo_link("ev_1", access="weird")
    assert dict(link.calls.last.request.url.params) == {"access": "lan"}
    respx.post(f"{BASE}/api/v1/extvideo/items/ev_2/retry").mock(return_value=httpx.Response(200, json=FAILED))
    assert api.extvideo_retry("ev_2")["id"] == "ev_2"
    item = respx.delete(f"{BASE}/api/v1/extvideo/items/ev_2").mock(return_value=httpx.Response(204))
    whole = respx.delete(f"{BASE}/api/v1/extvideo/collections/5").mock(return_value=httpx.Response(204))
    api.extvideo_delete("ev_2")
    api.extvideo_delete_collection(5)
    assert item.called and whole.called
    respx.get(f"{BASE}/api/v1/extvideo/items/ev_3/link").mock(
        return_value=httpx.Response(409, json={"detail": "This file is not stored yet"}))
    with pytest.raises(ApiError, match="not stored yet"):
        api.extvideo_link("ev_3")


# ---------------------------------------------------------------------------------------------- stores
class FakeApi:
    def __init__(self):
        self.calls: list[tuple] = []
        self.status = dict(STATUS)
        self.detail = {**MEETING, "participants": [{"display_name": "Asha", "role": "participant"}],
                       "files": [READY, FAILED]}
        self.status_error: Exception | None = None

    def extvideo_status(self):
        self.calls.append(("status",))
        if self.status_error:
            raise self.status_error
        return self.status

    def extvideo_collections(self, **kw):
        self.calls.append(("list", kw))
        return [MEETING], 1

    def extvideo_collection(self, cid):
        self.calls.append(("detail", cid))
        if self.detail is None:
            raise ApiError(404, "Meeting not found")
        return self.detail

    def extvideo_link(self, item_id, download=False, access="lan"):
        self.calls.append(("link", item_id, download, access))
        host = "10.0.0.5" if access == "lan" else "nvr.example.com"
        return {"url": f"http://{host}:7100/api/v1/extvideo/{item_id}/file?t=tok{len(self.calls)}", "expires_at": None}

    def extvideo_retry(self, item_id):
        self.calls.append(("retry", item_id))

    def extvideo_delete(self, item_id):
        self.calls.append(("delete", item_id))

    def extvideo_delete_collection(self, cid):
        self.calls.append(("delete_all", cid))


class Prefs(QObject):
    nodeAccessChanged = Signal()

    def __init__(self):
        super().__init__()
        self.nodeAccess = "auto"


class Ctx(QObject):
    centralChanged = Signal()

    def __init__(self, api, perms=None):
        super().__init__()
        self.central = api
        self.prefs = Prefs()
        self.perms = perms  # None = everything (auth off)
        self.errors: list[str] = []
        self.infos: list[str] = []
        self.successes: list[str] = []
        self.toasts = SimpleNamespace(error=self.errors.append, success=self.successes.append, info=self.infos.append)

    def can(self, *perms):
        return self.perms is None or any(int(p) in self.perms for p in perms)


def stores(perms=None):
    api = FakeApi()
    ctx = Ctx(api, perms)
    lst = ExtVideoStore(ctx)
    return api, ctx, lst, ExtVideoDetailStore(ctx, lst)


def test_list_filters_status_and_polling(sync):
    api, ctx, lst, _ = stores()
    lst.setActive(True)  # first poll at once: list + status
    assert ("status",) in api.calls and lst.listModel.count == 1 and lst.cards[0]["label"] == "Stored"
    assert lst.enabled and lst.statusKnown and not lst.missing
    assert lst.listModel.get(0)["titleText"] == "Notify"
    lst.setSource("trinetra")
    lst.setState("failed")
    lst.setSource("nope")  # unknown values are ignored
    assert api.calls[-1] == ("list", {"q": "", "source_system": "trinetra", "state": "failed", "limit": 25, "offset": 0})
    lst.setActive(True)
    lst.setActive(False)
    assert lst._list_poller.active and lst._status_poller.active  # one page still open
    lst.setActive(False)
    assert not lst._list_poller.active and not lst._status_poller.active
    api.status_error = ApiError(404, "Not Found")  # an older central without the module
    lst.refreshStatus()
    assert lst.missing
    ctx.centralChanged.emit()  # another user / server: nothing of the previous one stays
    assert lst.listModel.count == 0 and not lst.statusKnown and not lst.missing


def test_nothing_is_asked_without_permission(sync):
    api, _ctx, lst, det = stores(perms=[1, 2])
    lst.refreshAll()
    det.open(5)
    det.refresh()
    assert api.calls == []
    api, _ctx, lst, det = stores(perms=[8])  # view only
    lst.refreshAll()
    det.open(5)
    det.refresh()
    assert ("detail", 5) in api.calls and not det.canManage
    det.retry("ev_2")
    det.remove("ev_2")
    det.removeAll()
    assert not [c for c in api.calls if c[0] in ("retry", "delete", "delete_all")]
    assert _ctx.errors == ["You may not change external videos"] * 3


def test_detail_poll_interval_and_actions(sync):
    api, ctx, lst, det = stores()
    det.open(5)
    det.refresh()
    assert det.title == "Notify" and det.subtitle == "bridge-1a2b · Trinetra" and det.fileCount == 2
    assert det.files.get(1)["errorText"] == "Link expired" and det.participants[0]["name"] == "Asha"
    assert det._poller._timer.interval() == ev.DETAIL_IDLE_SECONDS * 1000
    api.detail = {**api.detail, "items_active": 1}
    det.refresh()
    assert det._poller._timer.interval() == ev.DETAIL_ACTIVE_SECONDS * 1000
    api.calls.clear()
    det.retry("ev_2")
    assert api.calls[0] == ("retry", "ev_2") and ("detail", 5) in api.calls and ("status",) in api.calls
    assert any(c[0] == "list" for c in api.calls) and ctx.successes[-1] == "Download queued again"
    det.remove("ev_2")
    assert ("delete", "ev_2") in api.calls
    det.removeAll()
    assert ("delete_all", 5) in api.calls and det.collectionId == 0 and not det._poller._timer.isActive()


def test_meeting_deleted_meanwhile(sync):
    api, _ctx, _lst, det = stores()
    det.open(5)
    det.refresh()
    det.play("ev_1")
    assert det.playingId == "ev_1"
    api.detail = None
    det.refresh()
    assert det.missing and det.playingId == "" and not det._poller._timer.isActive()


def test_link_route_and_fresh_links(sync, monkeypatch):
    api, ctx, _lst, det = stores()
    det.open(5)
    det.refresh()
    probes: list[str] = []
    monkeypatch.setattr(ExtVideoDetailStore, "probe", staticmethod(lambda base: probes.append(base) or True))
    det.play("ev_1")  # auto + LAN answers -> the LAN link
    assert det.playingUrl.startswith("http://10.0.0.5:7100/") and probes == ["http://10.0.0.5:7100"]
    assert det.playingLabel == "Whole meeting" and det.resumeAt == 0 and det.playingSeq == 1
    first = det.playingUrl
    det.play("ev_1")  # a fresh link every time; the probe answer is cached
    assert det.playingUrl != first and det.playingSeq == 2 and len(probes) == 1
    # the player failed (e.g. the token expired during a long pause): one fresh link, resume where it was
    assert det.refreshLink(1234.5) is True and det.resumeAt == 1234.5 and det.playingSeq == 3
    assert det.refreshLink(1300.0) is False and det.playingSeq == 3  # only once per play
    det.setResume(99.0)  # panel <-> large view: same URL, new start point
    assert det.resumeAt == 99.0 and det.playingSeq == 3
    monkeypatch.setattr(ExtVideoDetailStore, "probe", staticmethod(lambda base: False))
    det._probe_cache.clear()
    det.play("ev_1")  # LAN does not answer -> public
    assert det.playingUrl.startswith("http://nvr.example.com:7100/")
    ctx.prefs.nodeAccess = "lan"
    det.play("ev_1")
    assert det.playingUrl.startswith("http://10.0.0.5:7100/")
    ctx.prefs.nodeAccess = "public"
    api.calls.clear()
    det.play("ev_1")
    assert api.calls == [("link", "ev_1", False, "public")]
    det.stopPlaying()
    assert det.playingUrl == "" and det.playingId == ""


def test_play_error_is_a_toast(sync):
    api, ctx, _lst, det = stores()
    det.open(5)
    det.refresh()
    ctx.prefs.nodeAccess = "lan"

    def refuse(*_a, **_kw):
        raise ApiError(409, "This file is not stored yet")

    api.extvideo_link = refuse
    det.play("ev_1")
    assert det.playingUrl == "" and ctx.errors == ["This file is not stored yet"]


# ---------------------------------------------------------------------------------------------- downloads
class _FileServer:
    def __init__(self, body: bytes, name: str = "1.mp4", cut: bool = False):
        outer = self
        self.body, self.name, self.cut = body, name, cut

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def do_GET(self):
                if "t=good" not in self.path:
                    self.send_response(401)
                    data = b'{"detail":"Invalid media token"}'
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(len(outer.body)))
                self.send_header("Content-Disposition", f'attachment; filename="{outer.name}"')
                self.end_headers()
                self.wfile.write(outer.body[: len(outer.body) // 2] if outer.cut else outer.body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/api/v1/extvideo/ev_1/file"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


def test_download_to_folder(tmp_path):
    srv = _FileServer(b"x" * 700_000)
    try:
        seen: list[tuple[int, int]] = []
        path = download_to(srv.url + "?download=1&t=good", tmp_path, lambda n: f"room_{n}",
                           lambda done, total: seen.append((done, total)))
        assert path.name == "room_1.mp4" and path.stat().st_size == 700_000 and seen[-1] == (700_000, 700_000)
        again = download_to(srv.url + "?t=good", tmp_path, lambda n: f"room_{n}")
        assert again.name == "room_1 (2).mp4"  # never overwrites
        with pytest.raises(ApiError, match="Invalid media token"):
            download_to(srv.url + "?t=bad", tmp_path, lambda n: n)
        srv.cut = True
        with pytest.raises(ApiError):
            download_to(srv.url + "?t=good", tmp_path, lambda n: "cut.mp4")
        assert sorted(p.name for p in tmp_path.iterdir()) == ["room_1 (2).mp4", "room_1.mp4"]  # no .part left
    finally:
        srv.close()


def test_store_download_progress(sync, tmp_path, monkeypatch):
    srv = _FileServer(b"y" * 600_000)
    try:
        api, ctx, _lst, det = stores()
        api.extvideo_link = lambda item_id, download=False, access="lan": {"url": srv.url + "?download=1&t=good"}
        ctx.prefs.nodeAccess = "lan"
        monkeypatch.setattr(ev, "downloads_folder", lambda: tmp_path)
        det.open(5)
        det.refresh()
        changes: list[dict] = []
        det.downloadsChanged.connect(lambda: changes.append(det.downloads))
        det.download("ev_1")
        qapp.processEvents()  # progress signals from the worker are queued
        assert (tmp_path / "bridge-1a2b_1.mp4").stat().st_size == 600_000
        assert det.lastSaved.endswith("bridge-1a2b_1.mp4") and det.downloads == {}
        assert changes[0] == {"ev_1": 0} and ctx.infos == ["Downloading Whole meeting…"]
        assert ctx.successes[-1].startswith("Saved ")
    finally:
        srv.close()


# ---------------------------------------------------------------- Video Analytics (docs/DESKTOP_PARITY_PLAN.md D1)
def test_va_helpers_match_the_web():
    from app.features.extvideo import va

    files = [{"id": "a", "scope": "participant", "status": "completed", "duration_seconds": 900},
             {"id": "b", "scope": "room_composite", "status": "completed", "duration_seconds": 300},
             {"id": "c", "scope": "room_composite", "status": "error", "duration_seconds": 5000}]
    assert va.main_file(va.ready_files(files))["id"] == "b"  # the composite, even if shorter
    jobs = [{"id": 2, "item_id": "b", "status": "running", "detections": 4},
            {"id": 1, "item_id": "b", "status": "failed", "last_error": "x"}]
    assert va.latest_jobs(jobs)["b"]["id"] == 2
    ch = va.send_choices({"files": files, "alert": {"district_name": "Indore", "landmark": "Rajwada"}}, jobs)
    assert [f["chosen"] for f in ch["files"]] == [False, True] and ch["files"][1]["sent"] == "VA Analysing · 4"
    assert ch["district"] == "Indore" and ch["landmark"] == "Rajwada"
    row = va.job_row(jobs[1], "05 Dec 11:05")
    assert row["canRetry"] and not row["canStop"] and row["errorText"] == "x" and row["badge"] == "VA Failed"
    assert va.job_row(jobs[0])["canStop"] and va.job_row(jobs[0])["active"]
    assert va.send_body(["b"], ["anpr"], "match", " 12 ", "", False) == {
        "item_ids": ["b"], "modes": ["anpr"], "backfill_type": "match", "generated_by": "SATARK", "rerun": False,
        "district": "12"}
    assert va.send_body(["b"], ["frs"], "blacklist", "Indore", " Gate 2 ", True)["district_name"] == "Indore"


class VaApi(FakeApi):
    def __init__(self):
        super().__init__()
        self.va = {"enabled": True, "jobs": [{"id": 3, "item_id": "ev_1", "status": "running", "modes": ["anpr"],
                                              "detections": 2, "created_at": "2026-12-05T11:00:00Z"}]}

    def extvideo_va(self, cid):
        self.calls.append(("va", cid))
        return self.va

    def extvideo_va_send(self, cid, body):
        self.calls.append(("va_send", cid, body))
        return [{"id": 4}]

    def extvideo_va_retry(self, job_id):
        self.calls.append(("va_retry", job_id))
        return {}

    def extvideo_va_stop(self, job_id):
        self.calls.append(("va_stop", job_id))
        return {}


def test_va_store_send_retry_stop(sync):
    api = VaApi()
    ctx = Ctx(api)
    det = ExtVideoDetailStore(ctx, ExtVideoStore(ctx))
    det.open(5)
    det.refresh()
    assert ("va", 5) in api.calls and det.vaKnown and det.vaEnabled and det.vaJobs[0]["badge"] == "VA Analysing · 2"
    assert det._poller._timer.interval() == ev.DETAIL_ACTIVE_SECONDS * 1000  # a running VA job: fast poll
    det.sendVa(["ev_1"], ["anpr", "frs"], "match", "Indore", "", False)
    assert ("va_send", 5, {"item_ids": ["ev_1"], "modes": ["anpr", "frs"], "backfill_type": "match",
                           "generated_by": "SATARK", "rerun": False, "district_name": "Indore"}) in api.calls
    assert ctx.successes[-1] == "1 file sent to Video Analytics"
    det.retryVa(3)
    det.stopVa(3)
    assert ("va_retry", 3) in api.calls and ("va_stop", 3) in api.calls
    det.sendVa([], ["anpr"], "match", "", "", False)
    assert ctx.errors[-1].startswith("Choose at least one file")
    api.va = {"enabled": True, "jobs": []}
    det.refresh()
    assert det._poller._timer.interval() == ev.DETAIL_IDLE_SECONDS * 1000
    det.close()
    assert not det.vaKnown


def test_va_actions_need_manage(sync):
    api = VaApi()
    ctx = Ctx(api, perms=[8])
    det = ExtVideoDetailStore(ctx, ExtVideoStore(ctx))
    det.open(5)
    det.refresh()
    assert det.vaJobs and not det.canManage
    det.sendVa(["ev_1"], ["anpr"], "match", "", "", False)
    det.retryVa(3)
    det.stopVa(3)
    assert not [c for c in api.calls if c[0].startswith("va_")]
