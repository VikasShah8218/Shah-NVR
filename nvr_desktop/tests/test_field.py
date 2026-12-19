"""Field Streams page (docs/DESKTOP_PARITY_PLAN.md D4): helpers + stores, port of FieldStreamsPage.tsx."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal

from app.core.auth.permissions import NAV_ORDER, PAGE_PERMS, Perm, allows
from app.core.router import PAGES
from app.features.field import format as fmt
from app.features.field.store import FieldDetailStore, FieldStore

ROW = {"id": "fb_1", "client_id": 2, "source": "satark", "label": None, "device_id": "d-9", "device_name": "Pixel 7",
       "state": "ended", "camera_id": 41, "node_id": 1, "node_name": "node-1", "camera_name": "Satark · Officer Rao",
       "username": "Officer Rao", "user_ref": "u7", "was_online": True, "drops": 2, "live_seconds": 3725.4,
       "started_at": "2026-12-14T09:00:00Z", "first_live_at": "2026-12-14T09:00:05Z", "ended_at": "2026-12-14T10:02:10Z",
       "closed_at": None, "end_reason": "heartbeat_lost", "has_report": True, "clip_status": "completed",
       "gis_status": "done", "va_status": None, "collection_id": 5}
DETAIL = {**ROW,
          "report": {"username": "Officer Rao", "user_id": 7, "purpose": "Patrol", "location_lat": 34.08361,
                     "location_lon": 74.79722, "location_text": "Lal Chowk", "district_name": "Srinagar",
                     "require_analytics": True, "analytics_types": ["anpr"], "blacklisted_vehicle": True,
                     "blacklisted_vehicle_number": "JK01 1234", "notes": "<b>not html</b>"},
          "sessions": [{"id": "s1", "created_at": "2026-12-14T09:00:00Z", "last_heartbeat_at": None,
                        "released_at": "2026-12-14T09:30:00Z", "release_reason": "heartbeat_lost"},
                       {"id": "s2", "created_at": "2026-12-14T09:31:00Z", "last_heartbeat_at": None,
                        "released_at": None, "release_reason": None}],
          "clips": [{"id": "it_1", "filename": "rao.mp4", "status": "completed", "size_bytes": 50_000_000,
                     "size_expected": 50_000_000, "received_bytes": 50_000_000, "duration_seconds": 3700,
                     "last_error": None, "created_at": "2026-12-14T10:03:00Z", "completed_at": None,
                     "expires_at": None},
                    {"id": "it_2", "filename": "b.mp4", "status": "receiving", "size_bytes": 0, "size_expected": 200,
                     "received_bytes": 50, "duration_seconds": None, "last_error": None,
                     "created_at": "2026-12-14T10:03:00Z", "completed_at": None, "expires_at": None}],
          "jobs": [{"id": 11, "kind": "gis", "process_id": "P-1", "trigger": "auto", "modes": [], "status": "done",
                    "attempts": 1, "last_error": None, "remote_id": None, "remote_status": None, "detections": None,
                    "next_try_at": None, "created_at": "2026-12-14T10:03:00Z", "finished_at": None, "created_by": None},
                   {"id": 12, "kind": "va", "process_id": "P-2", "trigger": "operator", "modes": ["anpr"],
                    "status": "failed", "attempts": 3, "last_error": "VA down", "remote_id": None,
                    "remote_status": None, "detections": 4, "next_try_at": None,
                    "created_at": "2026-12-14T10:03:00Z", "finished_at": None, "created_by": "admin"}]}


def test_helpers_match_the_web():
    r = fmt.broadcast_row(ROW)
    assert r["title"] == "Officer Rao" and r["sub"] == "satark · Pixel 7 · Satark · Officer Rao"
    assert r["live"] == "1:02:05 · 2×" and r["clip"] == "Ready" and r["endReason"] == "Field app went silent"
    assert r["gis"] == {"text": "GIS done", "tone": "success"} and r["va"] == {"text": "VA —", "tone": "muted"}
    assert fmt.duration(65) == "1:05" and fmt.duration(0) == "—"
    assert fmt.title({"id": "x", "device_name": "Drone"}) == "Drone"
    report = {x["label"]: x["value"] for x in fmt.report_rows(DETAIL["report"])}
    assert report["Officer"] == "Officer Rao (#7)" and report["Analytics"] == "asked: anpr"
    assert report["Location"] == "Lal Chowk · Srinagar  (34.08361, 74.79722)" and report["Vehicle"] == "Blacklisted JK01 1234"
    assert fmt.report_rows(None) == []
    clips = [fmt.clip_row(c) for c in DETAIL["clips"]]
    assert clips[0]["ready"] and clips[1]["statusLabel"] == "Uploading 25%" and not clips[1]["ready"]
    jobs = [fmt.job_row(j) for j in DETAIL["jobs"]]
    assert jobs[0]["name"] == "GIS map" and not jobs[0]["canRetry"] and not jobs[0]["canStop"]
    assert jobs[1]["canRetry"] and jobs[1]["extra"] == "anpr · 4 detections" and "try 3" in jobs[1]["meta"]
    sessions = fmt.session_rows(DETAIL["sessions"])
    assert sessions[0]["state"] == "heartbeat lost" and sessions[1] == {**sessions[1], "open": True, "state": "open"}
    assert fmt.status_cards({"enabled": False}) == []
    cards = fmt.status_cards({"enabled": True, "live": 2, "reconnecting": 1, "today": 5, "uploads_active": 0,
                              "analytics_running": 1, "hook_failures": 0, "gis_enabled": True, "va_enabled": True,
                              "va_login": False, "satark_enabled": True, "satark_auth_mode": "key",
                              "satark_client": None, "publish_clients": 1})
    assert [c["title"] for c in cards] == ["2 live", "0 uploading", "GIS on · VA on, no login", "Satark on (key)"]
    assert cards[3]["hint"] == 'create the API client "satark" with Push video' and cards[3]["tone"] == "warning"


def test_page_is_registered_like_the_web():
    assert "field" in PAGES and NAV_ORDER.index("field") == NAV_ORDER.index("extvideo") + 1
    assert allows(False, [9], PAGE_PERMS["field"]) and allows(False, [27], PAGE_PERMS["field"])
    assert not allows(False, [8], PAGE_PERMS["field"])


class FakeApi:
    def __init__(self):
        self.calls = []

    def field_status(self):
        return {"enabled": True}

    def field_broadcasts(self, **kw):
        self.calls.append(("list", kw))
        return [ROW], 1

    def field_broadcast(self, bid):
        self.calls.append(("get", bid))
        return DETAIL

    def field_end(self, bid):
        self.calls.append(("end", bid))

    def field_delete(self, bid):
        self.calls.append(("delete", bid))

    def field_analyse(self, item_id, rerun):
        self.calls.append(("analyse", item_id, rerun))

    def field_job_retry(self, job_id):
        self.calls.append(("retry", job_id))

    def field_job_stop(self, job_id):
        self.calls.append(("stop", job_id))

    def extvideo_link(self, item_id, download=False, access="lan"):
        self.calls.append(("link", item_id, download, access))
        return {"url": f"http://node/{item_id}.mp4?t=x"}


class Prefs(QObject):
    nodeAccessChanged = Signal()

    def __init__(self):
        super().__init__()
        self.nodeAccess = "public"


class Ctx(QObject):
    centralChanged = Signal()

    def __init__(self, api, perms=None):
        super().__init__()
        self.central, self.perms = api, perms
        self.errors, self.successes = [], []
        self.toasts = SimpleNamespace(error=self.errors.append, success=self.successes.append, info=lambda m: None)
        self.prefs = Prefs()

    def can(self, *perms):
        return self.perms is None or any(int(p) in self.perms for p in perms)


@pytest.fixture
def run_sync(monkeypatch):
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

    from app.core.store import BaseStore
    monkeypatch.setattr(BaseStore, "fetch", fetch)
    monkeypatch.setattr(BaseStore, "act", act)


def test_list_filters(run_sync):
    api = FakeApi()
    s = FieldStore(Ctx(api))
    s.refresh()
    assert api.calls[-1][1]["state"] == "open" and s.total == 1 and s.rows[0]["title"] == "Officer Rao"
    s.setState("all")
    assert api.calls[-1][1]["state"] is None and s.state == "all"
    s.setState("nonsense")
    assert s.state == "all"
    s.refreshStatus()
    assert s.statusKnown and s.enabled


def test_detail_actions_and_clip_play(run_sync):
    api = FakeApi()
    lst = FieldStore(Ctx(api))
    d = FieldDetailStore(lst.ctx, lst)
    d.openBroadcast("fb_1")
    d.refresh()
    assert d.known and d.bTitle == "Officer Rao" and d.cameraId == 41 and not d.isOpen
    assert len(d.clips) == 2 and len(d.jobs) == 2 and len(d.sessions) == 2 and d.canManageField
    d.play("it_1")
    assert d.playingUrl == "http://node/it_1.mp4?t=x" and d.playingLabel == "File: rao.mp4"
    assert ("link", "it_1", False, "public") in api.calls
    d.analyse("it_1")
    d.retryJob(12)
    d.stopJob(12)
    d.endBroadcast()
    assert ("analyse", "it_1", False) in api.calls and ("retry", 12) in api.calls and ("stop", 12) in api.calls
    assert ("end", "fb_1") in api.calls
    d.deleteBroadcast()
    assert ("delete", "fb_1") in api.calls and d.broadcastId == "" and d.playingUrl == ""


def test_view_only_user_cannot_act(run_sync):
    api = FakeApi()
    d = FieldDetailStore(Ctx(api, perms=[int(Perm.FIELD_VIEW)]))
    d.openBroadcast("fb_1")
    d.refresh()
    assert d.known and not d.canManageField and not d.canPlay
    d.endBroadcast()
    d.analyse("it_1")
    assert not any(c[0] in ("end", "analyse") for c in api.calls) and d.ctx.errors
