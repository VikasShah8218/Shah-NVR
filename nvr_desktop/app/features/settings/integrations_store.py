"""IntegrationsStore (QML singleton `Integrations`): Settings -> Integrations, port of IntegrationsTab.tsx.

Loads the server's runtime settings while the tab is open (polled every 15 s, like the web) for users with perm 28,
23, 26 or 27; changes need perm 28 (INTEGRATIONS_MANAGE). Every change is saved on central, used at once, and audited
there. List / certificate changes send the page's whole list (the server keeps .env entries apart).
"""

from __future__ import annotations

from PySide6.QtCore import Property, Signal, Slot

from app.core.context import AppContext
from app.core.poller import Poller
from app.core.store import BaseStore
from app.features.settings import integrations as fmt

POLL_SECONDS = 15


class IntegrationsStore(BaseStore):
    changed = Signal()
    previewChanged = Signal()
    testChanged = Signal()

    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(ctx, parent)
        self._data: dict = {}
        self._preview: list[dict] = []   # parsed certificate(s) waiting for "Trust"
        self._preview_pem = ""
        self._tests: dict[str, dict] = {}  # service -> {state: testing | ok | fail, text}
        self._active = 0
        self._poller = Poller(self.refresh, POLL_SECONDS, self)
        ctx.centralChanged.connect(self._forget)

    def _forget(self) -> None:
        self._data, self._preview, self._preview_pem, self._tests = {}, [], "", {}
        self.changed.emit()
        self.previewChanged.emit()
        self.testChanged.emit()

    # ------------------------------------------------------------------ load
    @Slot(bool)
    def setActive(self, active: bool) -> None:
        self._active = max(0, self._active + (1 if active else -1))
        if self._active and self.allowed(*fmt.VIEW_PERMS):
            self._poller.start()
        else:
            self._poller.stop()

    @Slot()
    def refresh(self) -> None:
        if not self.allowed(*fmt.VIEW_PERMS):
            return

        def ok(data: dict) -> None:
            if (data or {}) == self._data:
                return  # unchanged: keep the rows (and what the user is typing in them)
            self._data = data or {}
            self.changed.emit()

        self.fetch("runtime", self.api.runtime_settings, ok)

    def _entry(self, key: str) -> dict:
        return next((e for e in self._data.get("entries") or [] if e.get("key") == key), {})

    def _can_manage(self) -> bool:
        if self.allowed(fmt.MANAGE_PERM) and self._data.get("edit_enabled", True):
            return True
        self.ctx.toasts.error("Changing integrations needs the permission \"Integrations manage\"")
        return False

    def _save(self, key: str, value, after=None) -> None:
        def done(entry):
            self.refresh()
            if after:
                after(entry)

        self.act(lambda: self.api.runtime_save(key, value),
                 success=lambda e: f"{(e or {}).get('label') or key} saved: in use now", after=done)

    # ------------------------------------------------------------------ changes (perm 28)
    @Slot(str, str)
    def saveValue(self, key: str, text: str) -> None:
        if not self._can_manage():
            return
        try:
            value = fmt.value_to_send(self._entry(key), text.strip())
        except ValueError:
            self.ctx.toasts.error("Enter a number")
            return
        self._save(key, value)

    @Slot(str)
    def clear(self, key: str) -> None:
        if self._can_manage():
            self.act(lambda: self.api.runtime_clear(key),
                     success=lambda e: f"{(e or {}).get('label') or key}: page entries removed (.env kept)",
                     after=lambda _r: self.refresh())

    @Slot(str, bool)
    def setSwitch(self, key: str, on: bool) -> None:
        if self._can_manage():
            self._save(key, "on" if on else "paused")

    @Slot(str, str)
    def addItem(self, key: str, value: str) -> None:
        value = value.strip()
        if not value or not self._can_manage():
            return
        items = list(self._entry(key).get("ui") or [])
        if value in items:
            return
        self._save(key, items + [value])

    @Slot(str, str)
    def removeItem(self, key: str, value: str) -> None:
        if self._can_manage():
            self._save(key, [v for v in self._entry(key).get("ui") or [] if v != value])

    @Slot(str)
    def checkCertificate(self, pem: str) -> None:
        """Parse a pasted PEM: the preview shows what would be trusted."""
        if not pem.strip() or not self._can_manage():
            return
        stored = {c.get("fingerprint") for e in self._data.get("entries") or [] for c in e.get("certs") or []}

        def ok(result: dict) -> None:
            self._preview = [{**fmt.cert_row(c), "known": c.get("fingerprint") in stored}
                             for c in (result or {}).get("certs") or []]
            self._preview_pem = pem
            self.previewChanged.emit()

        self.act(lambda: self.api.runtime_parse_certificate(pem), after=ok)

    @Slot(str)
    def trustCertificate(self, key: str) -> None:
        if not self._preview_pem or not any(not c["known"] for c in self._preview) or not self._can_manage():
            return
        pems = list(self._entry(key).get("ui_pems") or []) + [self._preview_pem]
        self._save(key, pems, after=lambda _e: self.clearPreview())

    @Slot()
    def clearPreview(self) -> None:
        if self._preview or self._preview_pem:
            self._preview, self._preview_pem = [], ""
            self.previewChanged.emit()

    @Slot(str, str)
    def removeCertificate(self, key: str, fingerprint: str) -> None:
        if self._can_manage():
            self._save(key, fmt.remove_cert(self._entry(key), fingerprint))

    @Slot(str)
    def test(self, service: str) -> None:
        if not self._can_manage():
            return
        self._tests[service] = {"state": "testing", "text": ""}
        self.testChanged.emit()

        def ok(r: dict) -> None:
            r = r or {}
            self._tests[service] = {"state": "ok" if r.get("ok") else "fail", "text": r.get("message") or ""}
            self.testChanged.emit()

        def err(exc: Exception) -> None:
            self._tests[service] = {"state": "fail", "text": str(exc)}
            self.testChanged.emit()

        self.fetch(f"test-{service}", lambda: self.api.runtime_test(service), ok, track_error=False, on_err=err)

    # ------------------------------------------------------------------ QML
    def _manage(self) -> bool:
        return self.allowed(fmt.MANAGE_PERM) and bool(self._data.get("edit_enabled"))

    known = Property(bool, lambda self: bool(self._data), notify=changed)
    canView = Property(bool, lambda self: self.allowed(*fmt.VIEW_PERMS), notify=changed)
    canManage = Property(bool, _manage, notify=changed)
    editEnabled = Property(bool, lambda self: bool(self._data.get("edit_enabled")), notify=changed)
    lockReason = Property(str, lambda self: self._data.get("lock_reason") or "", notify=changed)
    viewOnly = Property(bool, lambda self: bool(self._data.get("edit_enabled")) and not self.allowed(fmt.MANAGE_PERM),
                        notify=changed)
    statusFlags = Property("QVariantList", lambda self: fmt.status_flags(self._data.get("status") or {}), notify=changed)
    lastChange = Property(str, lambda self: fmt.last_change(self._data.get("status") or {}), notify=changed)
    groups = Property("QVariantList", lambda self: fmt.groups(self._data, self._manage()), notify=changed)
    preview = Property("QVariantList", lambda self: self._preview, notify=previewChanged)
    tests = Property("QVariantMap", lambda self: dict(self._tests), notify=testChanged)
