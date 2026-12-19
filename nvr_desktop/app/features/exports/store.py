"""Exports page (docs/EVIDENCE_EXPORT_PLAN.md E1): evidence export packages, port of the web ExportsPage.

* `ExportsStore` (singleton `Exports`): the packages, one page at a time; fast poll while one is running.
* The open package (`open(id)`), its actions and the ZIP download (Downloads folder, `.part` until complete).
* The "Evidence export" dialog state: cameras, period, quality, reference, the coverage check, create.
Needs the EXPORT permission (the server checks each camera's scope too).
"""

from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import Property, QUrl, Signal, Slot

from app.core.api import node as node_api
from app.core.auth.permissions import Perm
from app.core.context import AppContext
from app.core.downloads import downloads_folder, free_name
from app.core.paged_store import PagedStore
from app.core.poller import Poller
from app.core.tasks import run_task
from app.features.exports import format as fmt
from app.features.exports import verify_export

FAST, SLOW = 3, 15


class ExportsStore(PagedStore):
    PERMS = (Perm.EXPORT,)
    detailChanged = Signal()
    dialogChanged = Signal()
    downloadChanged = Signal()
    created = Signal(str)
    keyChanged = Signal()
    verifyChanged = Signal()
    _verify_progress = Signal(int)
    _progress = Signal(int)

    def __init__(self, ctx: AppContext, nodes=None, parent=None):
        super().__init__(ctx, fmt.ROLES, page_size=25, parent=parent)
        self._nodes = nodes
        self._active = 0
        self._list_poller = Poller(self._poll, SLOW, self)
        self._open_id = ""
        self._detail: dict = {}
        self._detail_poller = Poller(self.refreshDetail, FAST, self)
        # dialog
        self._cameras: list[dict] = []  # {"id", "name"}
        self._estimate: dict = {}
        self._dlg_busy = False
        # download of the open package's ZIP
        self._dl_pct = -1
        self._progress.connect(self._on_progress)
        # E2: this NVR's signing key, and the "Verify a package" result
        self._fingerprint = ""
        self._verify: dict = {}
        self._verify_pct = -1
        self._verify_progress.connect(self._on_verify_progress)
        ctx.centralChanged.connect(self._clear)

    def _clear(self) -> None:
        self.close()
        self._fingerprint, self._verify = "", {}
        self.keyChanged.emit()
        self.verifyChanged.emit()
        self._apply([], 0)

    def _load(self, limit: int, offset: int):
        rows, total = self.api.export_packages(limit=limit, offset=offset)
        return [fmt.package_row(r) for r in rows], total

    def _apply(self, rows: list[dict], total: int) -> None:
        super()._apply(rows, total)
        self._list_poller.set_interval(FAST if any(r.get("active") for r in rows) else SLOW)

    @Slot(bool)
    def setActive(self, active: bool) -> None:
        self._active = max(0, self._active + (1 if active else -1))
        if self._active and not self._list_poller.active:
            self._list_poller.start()
            self.loadKey()
        elif not self._active:
            self._list_poller.stop()
            self._detail_poller.stop()

    # ------------------------------------------------------------------ one package
    @Slot(str)
    def open(self, package_id: str) -> None:
        self._open_id, self._detail = package_id, {}
        self.detailChanged.emit()
        self.refreshDetail()
        self._detail_poller.start(immediately=False)

    @Slot()
    def close(self) -> None:
        self._detail_poller.stop()
        if self._open_id or self._detail:
            self._open_id, self._detail = "", {}
            self.detailChanged.emit()

    @Slot()
    def refreshDetail(self) -> None:
        pid = self._open_id
        if not pid or not self.allowed(*self.PERMS):
            return

        def ok(detail: dict) -> None:
            if pid != self._open_id:
                return
            if detail != self._detail:
                self._detail = detail or {}
                self.detailChanged.emit()
            if self._detail.get("state") not in fmt.ACTIVE:
                self._detail_poller.stop()

        self.fetch(f"package-{pid}", lambda: self.api.export_package(pid), ok)

    def _after(self, detail: dict) -> None:
        self._detail = detail or {}
        self.detailChanged.emit()
        if self._detail.get("state") in fmt.ACTIVE:
            self._detail_poller.start(immediately=False)
        self.refresh()

    @Slot(str)
    def packageAction(self, action: str) -> None:
        pid = self._open_id
        messages = {"cancel": "Package cancelled", "retry": "Failed parts queued again",
                    "accept": "Building the ZIP from the parts that worked"}
        if pid and action in messages:
            self.act(lambda: self.api.export_package_action(pid, action), messages[action], self._after)

    @Slot()
    def download(self) -> None:
        d = self._detail
        if d.get("state") != "READY" or self._dl_pct >= 0:
            return
        access = self._nodes.access(d.get("assembler_node_id")) if self._nodes is not None else "lan"
        url = self.api.export_package_download_url(str(d["id"]), access)
        target = free_name(downloads_folder(), d.get("zip_name") or f"evidence-{d['id']}.zip")
        part = target.with_name(target.name + ".part")
        api, last = self.api, [-1]
        self._dl_pct = 0
        self.downloadChanged.emit()

        def progress(done: int, total: int) -> None:  # worker thread: only a signal crosses over
            pct = int(done * 100 / total) if total else 0
            if pct != last[0]:
                last[0] = pct
                self._progress.emit(pct)

        def run():
            node_api.download(url, part, on_progress=progress, headers=api.auth_headers())
            final = free_name(target.parent, target.name)
            part.replace(final)
            return final

        def done(path) -> None:
            self._dl_pct = -1
            self.downloadChanged.emit()
            self.ctx.toasts.success(f"Saved {path}")

        def failed(exc: Exception) -> None:
            part.unlink(missing_ok=True)
            self._dl_pct = -1
            self.downloadChanged.emit()
            self.ctx.toasts.error(str(exc))

        self.ctx.toasts.info(f"Downloading {target.name}…")
        run_task(run, done, failed)

    @Slot(int)
    def _on_progress(self, pct: int) -> None:
        if self._dl_pct >= 0:
            self._dl_pct = pct
            self.downloadChanged.emit()

    # ------------------------------------------------------------------ E2: signing key + verify a package
    @Slot()
    def loadKey(self) -> None:
        def ok(key: dict) -> None:
            self._fingerprint = str((key or {}).get("fingerprint") or "")
            self.keyChanged.emit()

        self.fetch("evidence-key", self.api.evidence_public_key, ok, track_error=False)

    @Slot(str)
    def verifyPackage(self, url: str) -> None:
        """A ZIP, or manifest.json inside an unpacked package folder (FileDialog URL or a plain path)."""
        if self._verify_pct >= 0 or not url:
            return
        path = Path(QUrl(url).toLocalFile() if url.startswith("file:") else url)
        if path.name.lower() == "manifest.json":
            path = path.parent
        expected, last = self._fingerprint or None, [-1]
        self._verify, self._verify_pct = {}, 0
        self.verifyChanged.emit()

        def progress(done: int, total: int) -> None:  # worker thread
            pct = int(done * 100 / total) if total else 0
            if pct != last[0]:
                last[0] = pct
                self._verify_progress.emit(pct)

        def done(result) -> None:
            self._verify_pct = -1
            self._verify = fmt.verify_view(result, str(path), expected)
            self.verifyChanged.emit()

        def failed(exc: Exception) -> None:
            self._verify_pct = -1
            self._verify = fmt.verify_error(str(path), exc)
            self.verifyChanged.emit()

        run_task(lambda: verify_export.verify(path, expected_fingerprint=expected, progress=progress), done, failed)

    @Slot()
    def clearVerify(self) -> None:
        self._verify = {}
        self.verifyChanged.emit()

    @Slot(int)
    def _on_verify_progress(self, pct: int) -> None:
        if self._verify_pct >= 0:
            self._verify_pct = pct
            self.verifyChanged.emit()

    # ------------------------------------------------------------------ the dialog
    @Slot("QVariantList")
    def startDialog(self, cameras) -> None:
        """cameras: [{id, name}] chosen beforehand (e.g. the Playback page's camera)."""
        self._cameras = [{"id": int(c["id"]), "name": str(c.get("name") or f"Camera #{c['id']}")}
                         for c in (cameras or []) if c and c.get("id")][:fmt.MAX_CAMERAS]
        self._estimate = {}
        self.dialogChanged.emit()

    @Slot(int, str)
    def addCamera(self, camera_id: int, name: str) -> None:
        if camera_id and all(c["id"] != camera_id for c in self._cameras) and len(self._cameras) < fmt.MAX_CAMERAS:
            self._cameras.append({"id": camera_id, "name": name or f"Camera #{camera_id}"})
            self._estimate = {}
            self.dialogChanged.emit()

    @Slot(int)
    def removeCamera(self, camera_id: int) -> None:
        self._cameras = [c for c in self._cameras if c["id"] != camera_id]
        self._estimate = {}
        self.dialogChanged.emit()

    @Slot()
    def invalidate(self) -> None:
        if self._estimate:
            self._estimate = {}
            self.dialogChanged.emit()

    @Slot(float, float, result=str)
    def problem(self, start_ms: float, end_ms: float) -> str:
        return fmt.problem([c["id"] for c in self._cameras], start_ms, end_ms, time.time() * 1000)

    def _body(self, start_ms, end_ms, mode, quality, reference) -> dict:
        return fmt.package_body([c["id"] for c in self._cameras], start_ms, end_ms, mode, quality, reference)

    def _set_busy(self, value: bool) -> None:
        self._dlg_busy = value
        self.dialogChanged.emit()

    @Slot(float, float, str, str, str)
    def estimate(self, start_ms: float, end_ms: float, mode: str, quality: str, reference: str) -> None:
        if self.problem(start_ms, end_ms):
            return
        body = self._body(start_ms, end_ms, mode, quality, reference)
        self._set_busy(True)

        def ok(result: dict) -> None:
            self._estimate = result or {}
            self._set_busy(False)

        self.act(lambda: self.api.export_package_estimate(body), None, ok, on_error=lambda _e: self._set_busy(False))

    @Slot(float, float, str, str, str)
    def create(self, start_ms: float, end_ms: float, mode: str, quality: str, reference: str) -> None:
        if self.problem(start_ms, end_ms):
            return
        body = self._body(start_ms, end_ms, mode, quality, reference)
        self._set_busy(True)

        def ok(detail: dict) -> None:
            self._set_busy(False)
            self.created.emit(str(detail.get("id") or ""))
            self.refresh()
            self.open(str(detail.get("id") or ""))

        self.act(lambda: self.api.export_package_create(body), "Evidence export queued", ok,
                 on_error=lambda _e: self._set_busy(False))

    # ------------------------------------------------------------------ QML
    openId = Property(str, lambda self: self._open_id, notify=detailChanged)
    known = Property(bool, lambda self: bool(self._detail), notify=detailChanged)
    detail = Property("QVariant", lambda self: self._detail, notify=detailChanged)
    dState = Property(str, lambda self: self._detail.get("state") or "", notify=detailChanged)
    dStateLabel = Property(str, lambda self: fmt.state_label(self._detail.get("state") or ""), notify=detailChanged)
    dStateTone = Property(str, lambda self: fmt.state_tone(self._detail.get("state") or ""), notify=detailChanged)
    dActive = Property(bool, lambda self: self._detail.get("state") in fmt.ACTIVE, notify=detailChanged)
    dTitle = Property(str, lambda self: self._detail.get("reference") or "Evidence export", notify=detailChanged)
    dSubtitle = Property(str, lambda self: (f"{fmt.when(self._detail.get('start_time'))} → "
                                            f"{fmt.when(self._detail.get('end_time'))} · "
                                            + ("original quality" if self._detail.get("mode") == "original"
                                               else "compressed")) if self._detail else "Loading…",
                         notify=detailChanged)
    dProgressText = Property(str, lambda self: fmt.progress_text(self._detail), notify=detailChanged)
    dPercent = Property(float, lambda self: float(self._detail.get("percent") or 0), notify=detailChanged)
    dCameras = Property("QVariantList", lambda self: fmt.camera_rows(self._detail), notify=detailChanged)
    dFailed = Property("QVariantList", lambda self: [{"path": f.get("path") or "", "error": f.get("error_message") or ""}
                                                     for f in self._detail.get("failed_parts") or []],
                       notify=detailChanged)
    dFacts = Property("QVariantList", lambda self: [x for x in [
        {"label": "Created", "value": f"{self._detail.get('created_by') or '—'} · "
                                       f"{fmt.when(self._detail.get('created_at'))}"},
        {"label": "Files", "value": f"{self._detail.get('parts_done', 0)} / {self._detail.get('parts_total', 0)}"
                                    + (f" · {self._detail['parts_failed']} failed"
                                       if self._detail.get("parts_failed") else "")},
        {"label": "ZIP SHA-256", "value": self._detail.get("zip_sha256") or ""},
        {"label": "Kept until", "value": fmt.when(self._detail.get("expires_at")) if self._detail.get("expires_at")
         else ""},
    ] if x["value"]] if self._detail else [], notify=detailChanged)
    dZipSize = Property(str, lambda self: fmt.format_bytes(self._detail.get("zip_size_bytes")), notify=detailChanged)
    downloadPct = Property(int, lambda self: self._dl_pct, notify=downloadChanged)
    dialogCameras = Property("QVariantList", lambda self: list(self._cameras), notify=dialogChanged)
    estimateRows = Property("QVariantList", lambda self: fmt.estimate_rows(self._estimate), notify=dialogChanged)
    estimateTotal = Property(str, lambda self: fmt.estimate_total(self._estimate), notify=dialogChanged)
    busy = Property(bool, lambda self: self._dlg_busy, notify=dialogChanged)
    modes = Property("QVariantList", lambda self: fmt.MODES, constant=True)
    qualities = Property("QVariantList", lambda self: fmt.QUALITIES, constant=True)
    maxCameras = Property(int, lambda self: fmt.MAX_CAMERAS, constant=True)
    keyFingerprint = Property(str, lambda self: self._fingerprint, notify=keyChanged)
    verifyResult = Property("QVariant", lambda self: self._verify, notify=verifyChanged)
    verifyPct = Property(int, lambda self: self._verify_pct, notify=verifyChanged)
