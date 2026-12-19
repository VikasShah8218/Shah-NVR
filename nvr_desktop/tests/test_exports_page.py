"""Exports page (evidence export packages, docs/EVIDENCE_EXPORT_PLAN.md E1): helpers, store, API, registration."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
import respx
from PySide6.QtCore import QCoreApplication, QObject, Signal

from app.core.api.central import CentralApi
from app.core.auth.permissions import NAV_ORDER, PAGE_PERMS, Perm
from app.core.router import PAGES
from app.core.store import BaseStore
from app.features.exports import format as fmt
from app.features.exports import store as ex
from app.features.exports.store import ExportsStore

BASE = "http://central:8000"
qapp = QCoreApplication.instance() or QCoreApplication([])
DAY_MS = 86_400_000
NOW = 1_800_000_000_000.0


@pytest.fixture
def sync(monkeypatch):
    """BaseStore.fetch / act run at once (no worker thread); act reports like the real one."""
    def fetch(self, name, fn, on_ok, track_error=True, on_err=None):
        try:
            result = fn()
        except Exception as exc:  # noqa: BLE001
            if on_err:
                on_err(exc)
            return
        on_ok(result)

    def act(self, fn, success=None, after=None, on_error=None):
        try:
            result = fn()
        except Exception as exc:  # noqa: BLE001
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


def package(state="RUNNING", **extra) -> dict:
    p = {"id": "p1", "reference": "FIR 02/2026", "created_by": "op", "created_at": "2026-12-16T10:00:00Z",
         "camera_ids": [1, 2], "start_time": "2026-12-15T00:00:00Z", "end_time": "2026-12-16T00:00:00Z",
         "mode": "original", "state": state, "percent": 40.0, "parts_total": 48, "parts_done": 19, "parts_failed": 0,
         "estimated_bytes": 10 * 1024 ** 3, "zip_size_bytes": None, "zip_sha256": None, "zip_name": None,
         "assembler_node_id": None, "expires_at": None, "error_message": None,
         "cameras": [{"camera_id": 1, "name": "Gate", "parts_total": 24, "parts_done": 10, "parts_failed": 0,
                      "bytes": 5 * 1024 ** 3, "gap_seconds": 600},
                     {"camera_id": 2, "name": "Lobby", "parts_total": 24, "parts_done": 9, "parts_failed": 1,
                      "bytes": 5 * 1024 ** 3, "gap_seconds": 0}],
         "failed_parts": []}
    p.update(extra)
    return p


class FakeApi:
    def __init__(self):
        self.calls: list[tuple] = []
        self.detail = package()

    def export_packages(self, limit=25, offset=0):
        self.calls.append(("list", limit, offset))
        return [self.detail], 1

    def export_package(self, pid):
        self.calls.append(("get", pid))
        return dict(self.detail)

    def export_package_estimate(self, body):
        self.calls.append(("estimate", body))
        return {"parts": 2, "bytes": 1024 ** 3, "recorded_seconds": 7000, "cameras": [
            {"camera_id": 1, "name": "Gate", "recorded": True, "parts": 2, "bytes": 1024 ** 3,
             "gaps": [{"seconds": 200}]},
            {"camera_id": 2, "name": "Lobby", "recorded": True, "parts": 0, "bytes": 0, "gaps": []}]}

    def export_package_create(self, body):
        self.calls.append(("create", body))
        return package(state="QUEUED", id="p2")

    def export_package_action(self, pid, action):
        self.calls.append((action, pid))
        return package(state="CANCELLED" if action == "cancel" else "RUNNING")

    def export_package_download_url(self, pid, access="lan"):
        return f"{BASE}/api/v1/export-packages/{pid}/download?access={access}"

    def auth_headers(self):
        return {}

    def evidence_public_key(self):
        self.calls.append(("key",))
        return {"algorithm": "Ed25519", "public_key_pem": "x", "fingerprint": self.fingerprint}

    fingerprint = "AAAA BBBB"


class Ctx(QObject):
    centralChanged = Signal()

    def __init__(self, api, perms=None):
        super().__init__()
        self.central = api
        self.perms = perms
        self.errors: list[str] = []
        self.infos: list[str] = []
        self.successes: list[str] = []
        self.toasts = SimpleNamespace(error=self.errors.append, success=self.successes.append, info=self.infos.append)

    def can(self, *perms):
        return self.perms is None or any(int(p) in self.perms for p in perms)


# ------------------------------------------------------------------ helpers
def test_rows_and_labels():
    row = fmt.package_row(package())
    assert row["reference"] == "FIR 02/2026" and row["stateLabel"] == "Exporting" and row["active"]
    assert row["cameras"] == 2 and row["size"].startswith("~")
    assert fmt.package_row(package(state="READY", zip_size_bytes=2048))["size"] == "2.0 KB"
    assert fmt.package_row(package(reference=None))["reference"] == "No reference"
    cams = fmt.camera_rows(package())
    assert cams[0]["gaps"].startswith("gaps ") and cams[1]["failed"] == 1 and cams[1]["gaps"] == ""
    assert fmt.progress_text(package(state="ASSEMBLING")) == "Building the ZIP"


def test_problem_checks_limits():
    assert fmt.problem([], NOW - 3600_000, NOW, NOW) == "Choose at least one camera."
    assert "16" in fmt.problem(list(range(1, 18)), NOW - 3600_000, NOW, NOW)
    assert fmt.problem([1], NOW, NOW - 1, NOW) == "The end must be after the start."
    assert "7 days" in fmt.problem([1], NOW - 8 * DAY_MS, NOW, NOW)
    assert fmt.problem([1], NOW - 7 * DAY_MS, NOW, NOW) == ""
    assert "future" in fmt.problem([1], NOW - 3600_000, NOW + 3600_000, NOW)


def test_body_is_utc_and_safe():
    body = fmt.package_body([1, 2], 0, 3600_000, "weird", "nope", "  ref  ")
    assert body["start_time"] == "1970-01-01T00:00:00Z" and body["end_time"] == "1970-01-01T01:00:00Z"
    assert body["mode"] == "original" and body["quality"] == "balanced" and body["reference"] == "ref"
    assert fmt.package_body([1], 0, 1, "compressed", "small", " ")["reference"] is None


def test_estimate_rows():
    est = FakeApi().export_package_estimate({})
    rows = fmt.estimate_rows(est)
    assert rows[0]["tone"] == "muted" and rows[0]["gaps"] != ""
    assert rows[1]["text"] == "no recording in this period" and rows[1]["tone"] == "danger"
    assert "2 files" in fmt.estimate_total(est)


# ------------------------------------------------------------------ store
def test_list_open_and_actions(sync):
    api = FakeApi()
    ctx = Ctx(api)
    s = ExportsStore(ctx)
    s.refresh()
    assert s.total == 1 and s.rows[0]["id"] == "p1"
    s.open("p1")
    assert s.known and s.dStateLabel == "Exporting" and s.dActive and len(s.dCameras) == 2
    assert any(f["label"] == "Files" for f in s.dFacts)
    s.packageAction("cancel")
    assert ("cancel", "p1") in api.calls and ctx.successes[-1] == "Package cancelled" and s.dState == "CANCELLED"
    s.packageAction("delete")  # unknown action: nothing sent
    assert not any(c[0] == "delete" for c in api.calls)
    s.close()
    assert not s.known and s.openId == ""


def test_dialog_estimate_and_create(sync, monkeypatch):
    monkeypatch.setattr(ex.time, "time", lambda: NOW / 1000)
    api = FakeApi()
    s = ExportsStore(Ctx(api))
    s.startDialog([{"id": 3, "name": "Gate"}])
    s.addCamera(4, "Lobby")
    s.addCamera(4, "Lobby")  # twice: once
    assert [c["id"] for c in s.dialogCameras] == [3, 4]
    s.estimate(NOW - 3600_000, NOW, "original", "balanced", "FIR")
    assert s.estimateTotal and len(s.estimateRows) == 2 and not s.busy
    s.removeCamera(4)
    assert s.estimateTotal == ""  # any change makes the check stale
    created = []
    s.created.connect(created.append)
    s.create(NOW - 3600_000, NOW, "original", "balanced", "FIR")
    body = next(c[1] for c in api.calls if c[0] == "create")
    assert body["camera_ids"] == [3] and body["reference"] == "FIR"
    assert created == ["p2"] and s.openId == "p2"
    # a bad range never reaches the server
    n = len(api.calls)
    s.create(NOW, NOW - 1, "original", "balanced", "")
    assert len(api.calls) == n


def test_no_export_permission_no_requests(sync):
    api = FakeApi()
    s = ExportsStore(Ctx(api, perms={int(Perm.PLAYBACK)}))
    s.refresh()
    s.open("p1")
    assert api.calls == []


def test_download_saves_zip_via_part_file(sync, monkeypatch, tmp_path):
    api = FakeApi()
    api.detail = package(state="READY", zip_name="FIR_02-2026.zip", zip_size_bytes=4, assembler_node_id=7)
    ctx = Ctx(api)
    nodes = SimpleNamespace(access=lambda node_id: "public" if node_id == 7 else "lan")
    s = ExportsStore(ctx, nodes)
    s.open("p1")
    seen = {}

    def download(url, target, on_progress=None, headers=None):
        seen["url"], seen["target"] = url, target
        target.write_bytes(b"ZIP!")
        on_progress(4, 4)
        return target

    monkeypatch.setattr(ex, "downloads_folder", lambda: tmp_path)
    monkeypatch.setattr(ex.node_api, "download", download)
    monkeypatch.setattr(ex, "run_task", lambda fn, ok, err: ok(fn()))
    s.download()
    assert seen["url"].endswith("/p1/download?access=public") and seen["target"].name == "FIR_02-2026.zip.part"
    assert (tmp_path / "FIR_02-2026.zip").read_bytes() == b"ZIP!" and not seen["target"].exists()
    assert s.downloadPct == -1 and ctx.successes and "FIR_02-2026.zip" in ctx.successes[-1]


# ------------------------------------------------------------------ API + registration
@respx.mock
def test_central_api_paths():
    api = CentralApi(BASE)
    respx.get(f"{BASE}/api/v1/export-packages").mock(return_value=httpx.Response(200, json={"items": [], "total": 0}))
    respx.post(f"{BASE}/api/v1/export-packages/estimate").mock(return_value=httpx.Response(200, json={"parts": 0}))
    respx.post(f"{BASE}/api/v1/export-packages/p1/retry").mock(return_value=httpx.Response(200, json={"id": "p1"}))
    assert api.export_packages() == ([], 0)
    assert api.export_package_estimate({"camera_ids": [1]}) == {"parts": 0}
    assert api.export_package_action("p1", "retry") == {"id": "p1"}
    with pytest.raises(ValueError):
        api.export_package_action("p1", "delete")
    assert api.export_package_download_url("p/1", "public") == f"{BASE}/api/v1/export-packages/p%2F1/download?access=public"


def test_page_is_registered():
    assert "exports" in PAGES and PAGE_PERMS["exports"] == (Perm.EXPORT,)
    assert NAV_ORDER.index("exports") == NAV_ORDER.index("playback") + 1


# ------------------------------------------------------------------ E2: verify a package
def _signed_package(folder, key):
    """A small package folder like the node builds (manifest + sig + key + one file)."""
    import base64
    import hashlib
    import json

    from cryptography.hazmat.primitives import serialization
    from app.features.exports import verify_export

    folder.mkdir()
    (folder / "Gate").mkdir()
    data = b"video" * 1000
    (folder / "Gate" / "a.mp4").write_bytes(data)
    manifest = {"format": verify_export.FORMAT, "package": {"id": "p1", "reference": "FIR 02/2026", "created_by": "op",
                "requested_start": "s", "requested_end": "e"},
                "files": [{"path": "Gate/a.mp4", "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}]}
    pem = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2))
    (folder / "manifest.sig").write_bytes(base64.b64encode(key.sign(verify_export.canonical(manifest))))
    (folder / "public_key.pem").write_bytes(pem)
    return verify_export.fingerprint(pem)


def test_verify_package_uses_this_nvrs_key(sync, monkeypatch, tmp_path):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    folder = tmp_path / "pkg"
    fp = _signed_package(folder, Ed25519PrivateKey.generate())
    monkeypatch.setattr(ex, "run_task", lambda fn, ok, err: ok(fn()))
    api = FakeApi()
    api.fingerprint = fp
    s = ExportsStore(Ctx(api))
    s.loadKey()
    assert s.keyFingerprint == fp
    s.verifyPackage((folder / "manifest.json").as_uri())  # manifest.json picked -> its folder is checked
    r = s.verifyResult
    assert r["valid"] and r["title"] == "VALID" and "this NVR" in r["note"] and s.verifyPct == -1
    assert any(f["label"] == "Reference" and f["value"] == "FIR 02/2026" for f in r["facts"])
    # the same package against another NVR's key: not valid
    api.fingerprint = "0000 1111"
    s.loadKey()
    s.verifyPackage(str(folder))
    assert not s.verifyResult["valid"] and any("different key" in p for p in s.verifyResult["problems"])
    (folder / "Gate" / "a.mp4").write_bytes(b"changed")
    s.loadKey()
    s.verifyPackage(str(folder))
    assert not s.verifyResult["valid"]
    s.clearVerify()
    assert s.verifyResult == {}


def test_verify_unreadable_input(sync, monkeypatch, tmp_path):
    monkeypatch.setattr(ex, "run_task", lambda fn, ok, err: _call(fn, ok, err))
    s = ExportsStore(Ctx(FakeApi()))
    s.verifyPackage(str(tmp_path / "missing.zip"))
    assert s.verifyResult["title"] == "NOT VALID" and "Cannot read" in s.verifyResult["note"]


def _call(fn, ok, err):
    try:
        result = fn()
    except Exception as exc:  # noqa: BLE001
        err(exc)
        return
    ok(result)


def test_central_public_key_path():
    with respx.mock:
        respx.get(f"{BASE}/api/v1/export-packages/public-key").mock(
            return_value=httpx.Response(200, json={"algorithm": "Ed25519", "public_key_pem": "k", "fingerprint": "F"}))
        assert CentralApi(BASE).evidence_public_key()["fingerprint"] == "F"
