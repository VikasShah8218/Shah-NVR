"""AboutStore (QML singleton `About`): the version of this app and of the server (docs/VERSIONING_PLAN.md V1).

Port of nvr_client/src/features/settings/AboutCard.tsx. The server part is loaded when the Settings page opens.
"""

from __future__ import annotations

from PySide6.QtCore import Property, Signal, Slot

from app.core.branding import PRODUCT_NAME
from app.core.context import AppContext
from app.core.store import BaseStore
from app.core.version import BUILD, Build


class AboutStore(BaseStore):
    changed = Signal()

    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(ctx, parent)
        self._server = "…"
        self._started = ""
        ctx.centralChanged.connect(self._forget)

    def _forget(self) -> None:
        self._set("…")
        self.refresh()

    def _set(self, server: str, started: str = "") -> None:
        if (server, started) != (self._server, self._started):
            self._server, self._started = server, started
            self.changed.emit()

    @Slot()
    def refresh(self) -> None:
        def ok(data: dict) -> None:
            self._set(Build(data.get("version") or "?", data.get("commit")).label, data.get("started_at") or "")

        def err(exc: Exception) -> None:
            self._set("Older than 1.0.0" if getattr(exc, "status", None) == 404 else "Not available")

        self.fetch("version", self.api.version, ok, on_err=err)

    appVersion = Property(str, lambda self: BUILD.label, constant=True)
    serverVersion = Property(str, lambda self: self._server, notify=changed)
    serverStarted = Property(str, lambda self: self._started, notify=changed)
    summary = Property(str, lambda self: f"{PRODUCT_NAME}: desktop app {BUILD.label}, server {self._server}",
                       notify=changed)
