"""Field Streams page (docs/DESKTOP_PARITY_PLAN.md D4), port of nvr_client/src/features/field/FieldStreamsPage.tsx.

* `FieldStore` (singleton `Field`): the status tiles and the broadcasts, one page at a time, filters state / search;
  polled every 5 s while the page is open (like the web).
* `FieldDetailStore` (singleton `FieldDetail`): one broadcast (report, clips, GIS / VA hand-offs, connections) and its
  actions. Clips are External Video Store items: playing / downloading them reuses ExtVideoDetailStore (signed link,
  LAN / public probe, refresh after a player error, Downloads folder).
Needs FIELD_VIEW (FIELD_MANAGE for the actions); playing a clip also needs EXTVIDEO_VIEW (the server's link rule).
"""

from __future__ import annotations

from PySide6.QtCore import Property, Signal, Slot

from app.core.api.errors import ApiError
from app.core.auth.permissions import Perm
from app.core.context import AppContext
from app.core.paged_store import PagedStore
from app.core.poller import Poller
from app.features.extvideo.store import ExtVideoDetailStore
from app.features.field import format as fmt

VIEW_PERMS = (Perm.FIELD_VIEW, Perm.FIELD_MANAGE)
POLL_SECONDS = 5


class FieldStore(PagedStore):
    PERMS = VIEW_PERMS
    filtersChanged = Signal()
    statusChanged = Signal()

    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(ctx, fmt.ROLES, page_size=25, parent=parent)
        self._state = "open"
        self._status: dict = {}
        self._active = 0
        self._list_poller = Poller(self._poll, POLL_SECONDS, self)
        self._status_poller = Poller(self.refreshStatus, POLL_SECONDS, self)
        ctx.centralChanged.connect(self._clear)

    def _clear(self) -> None:
        self._page = 1
        self._status = {}
        self.statusChanged.emit()
        self._apply([], 0)

    def _load(self, limit: int, offset: int):
        rows, total = self.api.field_broadcasts(state=None if self._state == "all" else self._state, q=self._query,
                                                limit=limit, offset=offset)
        return [fmt.broadcast_row(r) for r in rows], total

    @Slot(bool)
    def setActive(self, active: bool) -> None:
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
            if (status or {}) != self._status:
                self._status = status or {}
                self.statusChanged.emit()

        self.fetch("field-status", self.api.field_status, ok, track_error=False)

    @Slot()
    def refreshAll(self) -> None:
        self.refresh()
        self.refreshStatus()

    @Slot(str)
    def setState(self, value: str) -> None:
        if value in {s["value"] for s in fmt.STATES} and value != self._state:
            self._state = value
            self.filtersChanged.emit()
            self.reset()

    state = Property(str, lambda self: self._state, notify=filtersChanged)
    states = Property("QVariantList", lambda self: fmt.STATES, constant=True)
    statusKnown = Property(bool, lambda self: bool(self._status), notify=statusChanged)
    enabled = Property(bool, lambda self: bool(self._status.get("enabled")), notify=statusChanged)
    cards = Property("QVariantList", lambda self: fmt.status_cards(self._status), notify=statusChanged)


class FieldDetailStore(ExtVideoDetailStore):
    """One broadcast. Inherits the clip player / download of the External Video Store panel."""

    broadcastChanged = Signal()

    def __init__(self, ctx: AppContext, field: FieldStore | None = None, parent=None):
        super().__init__(ctx, None, parent)
        self._field = field
        self._bid = ""
        self._b: dict = {}
        self._b_missing = False
        self._poller.set_interval(POLL_SECONDS)

    # ------------------------------------------------------------------ open / load
    @Slot(str)
    def openBroadcast(self, broadcast_id: str) -> None:
        self.stopPlaying()
        self._seq += 1
        self._bid, self._b, self._b_missing = broadcast_id, {}, False
        self._id = 1  # "something is open" for the inherited player (a broadcast id is a string)
        self._set_loading(True)
        self._set_error("")
        self.broadcastChanged.emit()
        self._poller.set_interval(POLL_SECONDS)
        self._poller.start()

    @Slot()
    def close(self) -> None:
        super().close()
        if self._bid:
            self._bid, self._b = "", {}
            self.broadcastChanged.emit()

    @Slot()
    def refresh(self) -> None:
        if not self._bid or not self.allowed(*VIEW_PERMS):
            return
        seq, bid = self._seq, self._bid

        def ok(detail: dict) -> None:
            if seq == self._seq:
                self._set_loading(False)
                if (detail or {}) != self._b:
                    self._b = detail or {}
                    self.broadcastChanged.emit()

        def err(exc: Exception) -> None:
            if seq == self._seq and isinstance(exc, ApiError) and exc.status == 404:
                self._b_missing = True
                self._poller.stop()
                self.stopPlaying()
                self.broadcastChanged.emit()

        self.fetch(f"field-{bid}-{seq}", lambda: self.api.field_broadcast(bid), ok, on_err=err)

    def _after(self, _result=None) -> None:
        self.refresh()
        if self._field is not None:
            self._field.refreshAll()

    # ------------------------------------------------------------------ clips (inherited player / download)
    def _file(self, item_id: str) -> dict:
        clip = next((c for c in self._b.get("clips") or [] if c.get("id") == item_id), {})
        return {**clip, "original_filename": clip.get("filename"), "scope": "", "participant_name": clip.get("filename")}

    def _apply(self, detail: dict) -> None:  # the meeting loader is not used here
        pass

    # ------------------------------------------------------------------ actions (FIELD_MANAGE)
    def _manage(self) -> bool:
        if self.allowed(Perm.FIELD_MANAGE):
            return True
        self.ctx.toasts.error("You may not change field streams")
        return False

    @Slot()
    def endBroadcast(self) -> None:
        if self._bid and self._manage():
            bid = self._bid
            self.act(lambda: self.api.field_end(bid), success="Broadcast ended", after=self._after)

    @Slot()
    def deleteBroadcast(self) -> None:
        if self._bid and self._manage():
            bid = self._bid

            def gone(_r=None) -> None:
                self.close()
                if self._field is not None:
                    self._field.refreshAll()

            self.act(lambda: self.api.field_delete(bid), success="Broadcast deleted", after=gone)

    @Slot(str)
    def analyse(self, item_id: str) -> None:
        if not self._manage():
            return
        rerun = any(j.get("kind") == "va" and j.get("status") == "done" for j in self._b.get("jobs") or [])
        self.act(lambda: self.api.field_analyse(item_id, rerun), success="Sent to Video Analytics", after=self._after)

    @Slot(int)
    def retryJob(self, job_id: int) -> None:
        if self._manage():
            self.act(lambda: self.api.field_job_retry(job_id), success="Hand-off queued again", after=self._after)

    @Slot(int)
    def stopJob(self, job_id: int) -> None:
        if self._manage():
            self.act(lambda: self.api.field_job_stop(job_id), success="Stopped following the job", after=self._after)

    # ------------------------------------------------------------------ QML
    def _b_get(self, key: str, default=None):
        return self._b.get(key, default)

    broadcastId = Property(str, lambda self: self._bid, notify=broadcastChanged)
    known = Property(bool, lambda self: bool(self._b), notify=broadcastChanged)
    gone = Property(bool, lambda self: self._b_missing, notify=broadcastChanged)
    bTitle = Property(str, lambda self: fmt.title(self._b) if self._b else "Broadcast", notify=broadcastChanged)
    bSubtitle = Property(str, lambda self: f"{self._b.get('source')} · {self._b.get('id')}" if self._b else "Loading…",
                         notify=broadcastChanged)
    bState = Property(str, lambda self: self._b.get("state") or "", notify=broadcastChanged)
    bStateTone = Property(str, lambda self: fmt.STATE_TONE.get(self._b.get("state") or "", "muted"),
                          notify=broadcastChanged)
    isOpen = Property(bool, lambda self: self._b.get("state") in fmt.OPEN_STATES, notify=broadcastChanged)
    cameraId = Property(int, lambda self: self._b.get("camera_id") or 0, notify=broadcastChanged)
    recordingAt = Property(str, lambda self: self._b.get("first_live_at") or self._b.get("started_at") or "",
                           notify=broadcastChanged)
    bFacts = Property("QVariantList", lambda self: fmt.facts(self._b) if self._b else [], notify=broadcastChanged)
    reportRows = Property("QVariantList", lambda self: fmt.report_rows(self._b.get("report")), notify=broadcastChanged)
    clips = Property("QVariantList", lambda self: [fmt.clip_row(c) for c in self._b.get("clips") or []],
                     notify=broadcastChanged)
    jobs = Property("QVariantList", lambda self: [fmt.job_row(j) for j in self._b.get("jobs") or []],
                    notify=broadcastChanged)
    sessions = Property("QVariantList", lambda self: fmt.session_rows(self._b.get("sessions") or []),
                        notify=broadcastChanged)
    canManageField = Property(bool, lambda self: self.allowed(Perm.FIELD_MANAGE), notify=broadcastChanged)
    canPlay = Property(bool, lambda self: self.allowed(Perm.EXTVIDEO_VIEW, Perm.EXTVIDEO_MANAGE), notify=broadcastChanged)
