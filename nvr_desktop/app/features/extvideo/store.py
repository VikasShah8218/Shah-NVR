"""External Video Store page (ENS meeting recordings): docs/ESSI-Service-doc/32_EXTERNAL_VIDEO_DESKTOP_PLAN.md §3.

Port of nvr_client/src/features/extvideo/ExternalVideosPage.tsx.
* `ExtVideoStore` (singleton `ExtVideos`): status tiles + meetings, one page at a time, filters source / state / search.
* `ExtVideoDetailStore` (singleton `ExtVideoDetail`): the open meeting (files, participants), its actions, the file
  playing in the page and downloads to the Downloads folder.
Both poll only while the page is open (`setActive`) and only for users with perm 8 or 26.

Play links: central signs a node address (`xv` token, `EXTVIDEO_LINK_TTL_SECONDS`). A link is fetched fresh for every
play and never kept; after a player error the page asks once more (`refreshLink`) and resumes where it was. The LAN /
public address follows the "Node access" setting: auto probes the LAN address first (cached 60 s).
"""

from __future__ import annotations

import logging
import threading
import time

from PySide6.QtCore import Property, QObject, Signal, Slot

from app.core.api.errors import ApiError
from app.core.auth.permissions import Perm
from app.core.context import AppContext
from app.core.downloads import download_to, downloads_folder
from app.core.format import fmt_date_time
from app.core.list_model import DictListModel
from app.core.node_access import NodeAccessResolver
from app.core.paged_store import PagedStore
from app.core.poller import Poller
from app.core.store import BaseStore
from app.features.extvideo.format import (
    SOURCES,
    STATES,
    base_url,
    clock,
    collection_row,
    detail_rows,
    download_name,
    duration_text,
    file_label,
    file_row,
    participant_rows,
    source_label,
    status_cards,
)
from app.features.extvideo import va as va_fmt

logger = logging.getLogger(__name__)

VIEW_PERMS = (Perm.EXTVIDEO_VIEW, Perm.EXTVIDEO_MANAGE)
LIST_POLL_SECONDS = 10
STATUS_POLL_SECONDS = 15
DETAIL_ACTIVE_SECONDS = 3
DETAIL_IDLE_SECONDS = 15
PROBE_CACHE_SECONDS = 60.0

COLLECTION_ROLES = ["id", "title", "external_ref", "source", "source_system", "started_at", "created_at",
                    "participant_count", "items_total", "items_ready", "items_failed", "items_active", "total_bytes",
                    "titleText", "subText", "sourceLabel", "startedAt"]
FILE_ROLES = ["id", "original_filename", "scope", "participant_name", "status", "size_bytes", "size_expected",
              "received_bytes", "duration_seconds", "attempts", "last_error", "node_id", "node_name", "label", "icon",
              "statusLabel", "tone", "meta", "errorText", "ready", "failed"]


class ExtVideoStore(PagedStore):
    PERMS = VIEW_PERMS
    filtersChanged = Signal()
    statusChanged = Signal()

    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(ctx, COLLECTION_ROLES, page_size=25, parent=parent)
        self._source = ""
        self._state = ""
        self._status: dict = {}
        self._missing = False  # central has no External Video Store (older server)
        self._active = 0
        self._list_poller = Poller(self._poll, LIST_POLL_SECONDS, self)
        self._status_poller = Poller(self.refreshStatus, STATUS_POLL_SECONDS, self)
        ctx.centralChanged.connect(self._clear)

    def _clear(self) -> None:
        """Another user or server: drop what the previous one saw (the page reloads when opened)."""
        self._page = 1
        self._status, self._missing = {}, False
        self.statusChanged.emit()
        self._apply([], 0)

    def _load(self, limit: int, offset: int):
        rows, total = self.api.extvideo_collections(q=self._query, source_system=self._source or None,
                                                    state=self._state or None, limit=limit, offset=offset)
        return [collection_row(r) for r in rows], total

    @Slot(bool)
    def setActive(self, active: bool) -> None:
        """The page calls this on open / close: poll only while it is open."""
        self._active = max(0, self._active + (1 if active else -1))
        if self._active:
            if not self._list_poller.active:
                self._list_poller.start()
                self._status_poller.start()
        else:
            self._list_poller.stop()
            self._status_poller.stop()

    @Slot()
    def refreshStatus(self) -> None:
        if not self.allowed(*self.PERMS):
            return

        def ok(status: dict) -> None:
            self._status, self._missing = status or {}, False
            self.statusChanged.emit()

        def err(exc: Exception) -> None:
            if isinstance(exc, ApiError) and exc.status == 404 and not self._missing:
                self._missing = True
                self.statusChanged.emit()

        self.fetch("status", self.api.extvideo_status, ok, track_error=False, on_err=err)

    @Slot()
    def refreshAll(self) -> None:
        self.refresh()
        self.refreshStatus()

    def _set(self, attr: str, value: str) -> None:
        if getattr(self, attr) != value:
            setattr(self, attr, value)
            self.filtersChanged.emit()
            self.reset()

    @Slot(str)
    def setSource(self, value: str) -> None:
        if value in {s["value"] for s in SOURCES}:
            self._set("_source", value)

    @Slot(str)
    def setState(self, value: str) -> None:
        if value in {s["value"] for s in STATES}:
            self._set("_state", value)

    @Slot(float, result=str)
    def clock(self, seconds: float) -> str:
        """Player time "1:02:13" (QML)."""
        return clock(seconds)

    @Slot("QVariant", result=str)
    def duration(self, seconds) -> str:
        return duration_text(seconds)

    source = Property(str, lambda self: self._source, notify=filtersChanged)
    state = Property(str, lambda self: self._state, notify=filtersChanged)
    sources = Property("QVariantList", lambda self: SOURCES, constant=True)
    states = Property("QVariantList", lambda self: STATES, constant=True)
    status = Property("QVariant", lambda self: self._status, notify=statusChanged)
    statusKnown = Property(bool, lambda self: bool(self._status), notify=statusChanged)
    enabled = Property(bool, lambda self: bool(self._status.get("enabled")), notify=statusChanged)
    missing = Property(bool, lambda self: self._missing, notify=statusChanged)
    cards = Property("QVariantList", lambda self: status_cards(self._status), notify=statusChanged)


class ExtVideoDetailStore(BaseStore):
    changed = Signal()
    playingChanged = Signal()
    downloadsChanged = Signal()
    vaChanged = Signal()
    _progress = Signal(str, int)  # (item id, percent) from a download worker -> GUI thread

    probe = staticmethod(NodeAccessResolver._probe_lan)  # tests replace it

    def __init__(self, ctx: AppContext, collections: ExtVideoStore | None = None, parent=None):
        super().__init__(ctx, parent)
        self._collections = collections
        self._id = 0
        self._detail: dict = {}
        self._missing = False
        self.files = DictListModel(FILE_ROLES, parent=self)
        self._participants: list[dict] = []
        self._va: dict = {}  # {enabled, jobs[]}: Video Analytics of this meeting's files ({} = not loaded)
        self._poller = Poller(self.refresh, DETAIL_IDLE_SECONDS, self)
        self._seq = 0  # newest open() wins
        # playing
        self._playing_id = ""
        self._playing_url = ""
        self._playing_label = ""
        self._playing_seq = 0  # +1 for every fresh link (the page reloads even when the URL did not change)
        self._resume_at = 0.0
        self._refreshed = False  # one fresh link after a player error, then the error stays
        # downloads
        self._downloads: dict[str, int] = {}
        self._last_saved = ""
        self._probe_cache: dict[str, tuple[float, bool]] = {}
        self._probe_lock = threading.Lock()
        self._progress.connect(self._on_progress)
        ctx.centralChanged.connect(self.close)
        ctx.prefs.nodeAccessChanged.connect(self._probe_cache.clear)

    # ------------------------------------------------------------------ open / load
    @Slot(int)
    def open(self, collection_id: int) -> None:
        self.stopPlaying()
        self._seq += 1
        self._id, self._detail, self._missing = collection_id, {}, False
        self._va = {}
        self.vaChanged.emit()
        self.files.set_items([])
        self._participants = []
        self._set_loading(True)
        self._set_error("")
        self.changed.emit()
        self._poller.set_interval(DETAIL_IDLE_SECONDS)
        self._poller.start()

    @Slot()
    def close(self) -> None:
        self._poller.stop()
        self.stopPlaying()
        self._seq += 1
        if self._va:
            self._va = {}
            self.vaChanged.emit()
        if self._id:
            self._id, self._detail = 0, {}
            self.files.set_items([])
            self._participants = []
            self.changed.emit()

    @Slot()
    def refresh(self) -> None:
        if not self._id or not self.allowed(*VIEW_PERMS):
            return
        seq, cid = self._seq, self._id

        def ok(detail: dict) -> None:
            if seq != self._seq:
                return
            self._apply(detail)

        def err(exc: Exception) -> None:
            if seq == self._seq and isinstance(exc, ApiError) and exc.status == 404:
                self._missing = True  # deleted meanwhile (here or elsewhere)
                self._poller.stop()
                self.stopPlaying()
                self.changed.emit()

        self.fetch(f"detail-{cid}-{seq}", lambda: self.api.extvideo_collection(cid), ok, on_err=err)

        def va_ok(status: dict) -> None:
            if seq == self._seq:
                self._va = status or {}
                self._set_interval()
                self.vaChanged.emit()

        self.fetch(f"va-{cid}-{seq}", lambda: self.api.extvideo_va(cid), va_ok, track_error=False)

    def _set_interval(self) -> None:
        busy = self._detail.get("items_active") or any(j.get("status") in va_fmt.ACTIVE
                                                       for j in self._va.get("jobs") or [])
        self._poller.set_interval(DETAIL_ACTIVE_SECONDS if busy else DETAIL_IDLE_SECONDS)

    def _apply(self, detail: dict) -> None:
        self._detail = detail or {}
        files = [file_row(f) for f in self._detail.get("files") or []]
        self.files.sync_items(files)
        self._participants = participant_rows(self._detail.get("participants") or [])
        self._set_interval()
        if self._playing_id and not any(f["id"] == self._playing_id and f["ready"] for f in files):
            self.stopPlaying()  # the file playing was deleted
        self.changed.emit()

    def _after_change(self, _result=None) -> None:
        self.refresh()
        if self._collections is not None:
            self._collections.refreshAll()

    # ------------------------------------------------------------------ actions (perm 26)
    def _can_manage(self) -> bool:
        if self.allowed(Perm.EXTVIDEO_MANAGE):
            return True
        self.ctx.toasts.error("You may not change external videos")
        return False

    @Slot(str)
    def retry(self, item_id: str) -> None:
        if self._can_manage():
            self.act(lambda: self.api.extvideo_retry(item_id), success="Download queued again", after=self._after_change)

    @Slot(str)
    def remove(self, item_id: str) -> None:
        if not self._can_manage():
            return
        if item_id == self._playing_id:
            self.stopPlaying()
        self.act(lambda: self.api.extvideo_delete(item_id), success="File deleted", after=self._after_change)

    @Slot()
    def removeAll(self) -> None:
        if not self._id or not self._can_manage():
            return
        cid = self._id
        self.stopPlaying()
        self.act(lambda: self.api.extvideo_delete_collection(cid), success="Meeting deleted",
                 after=lambda _r: (self.close(), self._collections.refreshAll() if self._collections else None))

    # ------------------------------------------------------------------ Video Analytics (perm 26)
    @Slot("QVariantList", "QVariantList", str, str, str, bool)
    def sendVa(self, item_ids, modes, backfill: str, district: str, landmark: str, rerun: bool) -> None:
        if not self._id or not self._can_manage():
            return
        if not item_ids or not modes:
            self.ctx.toasts.error("Choose at least one file and one analytics type")
            return
        cid = self._id
        body = va_fmt.send_body([str(i) for i in item_ids], [str(m) for m in modes], backfill or "match", district,
                                landmark, rerun)
        self.act(lambda: self.api.extvideo_va_send(cid, body),
                 success=lambda jobs: f"{len(jobs or [])} file{'' if len(jobs or []) == 1 else 's'} sent to Video Analytics",
                 after=self._after_change)

    @Slot(int)
    def retryVa(self, job_id: int) -> None:
        if self._can_manage():
            self.act(lambda: self.api.extvideo_va_retry(job_id), success="Sent to Video Analytics again",
                     after=self._after_change)

    @Slot(int)
    def stopVa(self, job_id: int) -> None:
        if self._can_manage():
            self.act(lambda: self.api.extvideo_va_stop(job_id), success="Stopped following the job",
                     after=self._after_change)

    def _va_rows(self) -> list[dict]:
        return [va_fmt.job_row(j, fmt_date_time(j.get("created_at"))) for j in self._va.get("jobs") or []]

    # ------------------------------------------------------------------ links
    def _probe_ok(self, base: str) -> bool:
        now = time.monotonic()
        with self._probe_lock:
            hit = self._probe_cache.get(base)
        if hit and now - hit[0] < PROBE_CACHE_SECONDS:
            return hit[1]
        ok = bool(base) and self.probe(base)
        with self._probe_lock:
            self._probe_cache[base] = (now, ok)
        return ok

    def _link(self, item_id: str, download: bool, mode: str) -> dict:
        """Runs in a worker. `mode` = the "Node access" setting, read on the GUI thread."""
        if mode == "public":
            return self.api.extvideo_link(item_id, download=download, access="public")
        link = self.api.extvideo_link(item_id, download=download, access="lan")
        if mode == "lan" or self._probe_ok(base_url(link.get("url") or "")):
            return link
        return self.api.extvideo_link(item_id, download=download, access="public")

    def _file(self, item_id: str) -> dict:
        return next((f for f in self.files.items() if f.get("id") == item_id), {})

    @Slot(str)
    def play(self, item_id: str) -> None:
        self._refreshed = False
        self._load_link(item_id, 0.0)

    @Slot(float, result=bool)
    def refreshLink(self, resume_at: float) -> bool:
        """The player failed (e.g. the link expired during a long pause): fetch a new link once and resume."""
        if not self._playing_id or self._refreshed:
            return False
        self._refreshed = True
        self._load_link(self._playing_id, max(0.0, resume_at))
        return True

    def _load_link(self, item_id: str, resume_at: float) -> None:
        mode, label = self.ctx.prefs.nodeAccess, file_label(self._file(item_id))

        def ok(link: dict) -> None:
            if not self._id:
                return  # closed meanwhile
            self._playing_id, self._playing_url, self._playing_label = item_id, link.get("url") or "", label
            self._resume_at = resume_at
            self._playing_seq += 1
            self.playingChanged.emit()

        self.act(lambda: self._link(item_id, False, mode), after=ok)

    @Slot(float)
    def setResume(self, seconds: float) -> None:
        """Where the next player (panel <-> large view) starts; the URL stays the same, so nothing reloads."""
        if self._playing_id and abs(seconds - self._resume_at) > 0.01:
            self._resume_at = max(0.0, seconds)
            self.playingChanged.emit()

    @Slot()
    def stopPlaying(self) -> None:
        if self._playing_id or self._playing_url:
            self._playing_id = self._playing_url = self._playing_label = ""
            self._resume_at = 0.0
            self.playingChanged.emit()

    # ------------------------------------------------------------------ downloads
    @Slot(str)
    def download(self, item_id: str) -> None:
        if item_id in self._downloads:
            return  # already running
        item = self._file(item_id)
        room = self._detail.get("external_ref") or ""
        mode = self.ctx.prefs.nodeAccess
        folder = downloads_folder()
        self._downloads[item_id] = 0
        self.downloadsChanged.emit()
        last = [-1]

        def progress(done: int, total: int) -> None:  # worker thread: only signals cross over
            pct = int(done * 100 / total) if total else 0
            if pct != last[0]:
                last[0] = pct
                self._progress.emit(item_id, pct)

        def run():
            url = self._link(item_id, True, mode)["url"]
            return download_to(url, folder, lambda server_name: download_name(room, server_name, item), progress)

        def done(_result=None) -> None:
            self._downloads.pop(item_id, None)
            self.downloadsChanged.emit()

        def saved(path) -> None:
            self._last_saved = str(path)
            done()

        self.ctx.toasts.info(f"Downloading {file_label(item) if item else 'file'}…")
        self.act(run, success=lambda path: f"Saved {path}", after=saved, on_error=done)

    @Slot(str, int)
    def _on_progress(self, item_id: str, pct: int) -> None:
        if item_id in self._downloads and self._downloads[item_id] != pct:
            self._downloads[item_id] = pct
            self.downloadsChanged.emit()

    # ------------------------------------------------------------------ properties
    collectionId = Property(int, lambda self: self._id, notify=changed)
    detail = Property("QVariant", lambda self: self._detail, notify=changed)
    missing = Property(bool, lambda self: self._missing, notify=changed)
    title = Property(str, lambda self: self._detail.get("title") or self._detail.get("external_ref") or "Meeting",
                     notify=changed)
    subtitle = Property(str, lambda self: f"{self._detail.get('external_ref')} · {source_label(self._detail)}"
                        if self._detail else "Loading…", notify=changed)
    facts = Property("QVariantList", lambda self: detail_rows(self._detail) if self._detail else [], notify=changed)
    participants = Property("QVariantList", lambda self: self._participants, notify=changed)
    fileModel = Property(QObject, lambda self: self.files, constant=True)
    fileCount = Property(int, lambda self: len(self._detail.get("files") or []), notify=changed)
    canManage = Property(bool, lambda self: self.allowed(Perm.EXTVIDEO_MANAGE), notify=changed)
    playingId = Property(str, lambda self: self._playing_id, notify=playingChanged)
    playingUrl = Property(str, lambda self: self._playing_url, notify=playingChanged)
    playingLabel = Property(str, lambda self: self._playing_label, notify=playingChanged)
    playingSeq = Property(int, lambda self: self._playing_seq, notify=playingChanged)
    resumeAt = Property(float, lambda self: self._resume_at, notify=playingChanged)
    downloads = Property("QVariantMap", lambda self: dict(self._downloads), notify=downloadsChanged)
    lastSaved = Property(str, lambda self: self._last_saved, notify=downloadsChanged)
    vaKnown = Property(bool, lambda self: bool(self._va), notify=vaChanged)
    vaEnabled = Property(bool, lambda self: bool(self._va.get("enabled")), notify=vaChanged)
    vaJobs = Property("QVariantList", _va_rows, notify=vaChanged)
    vaReadyCount = Property(int, lambda self: len(va_fmt.ready_files(self._detail.get("files") or [])), notify=changed)
    vaModes = Property("QVariantList", lambda self: va_fmt.MODES, constant=True)
    vaBackfillOptions = Property("QVariantList", lambda self: va_fmt.BACKFILL, constant=True)

    @Slot(result="QVariant")
    def vaChoices(self) -> dict:
        """What the send dialog starts with (read when it opens)."""
        return va_fmt.send_choices(self._detail, self._va.get("jobs") or [])
