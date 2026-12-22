"""AboutStore (QML singleton `About`): the version of this app and of the server (docs/VERSIONING_PLAN.md V1), and
whether this app still fits the server (V2, docs/V2_COMPAT_PLAN.md): a red banner on every page when it is too old.

Port of nvr_client/src/features/settings/AboutCard.tsx. Loaded at start, after sign-in, every 10 minutes and when the
Settings page opens.
"""

from __future__ import annotations

from PySide6.QtCore import Property, Signal, Slot

from app.core.branding import PRODUCT_NAME
from app.core.context import AppContext
from app.core.poller import Poller
from app.core.store import BaseStore
from app.core.version import BUILD, Build
from app.core.version_compat import desktop_status

POLL_SECONDS = 600


class AboutStore(BaseStore):
    changed = Signal()

    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(ctx, parent)
        self._server = "…"
        self._started = ""
        self._compat = ("ok", "")
        ctx.centralChanged.connect(self._forget)
        auth = getattr(ctx, "auth", None)
        if auth is not None:
            auth.sessionStarted.connect(self.refresh)
        self._poller = Poller(self.refresh, POLL_SECONDS, self)
        self._poller.start()

    def _forget(self) -> None:
        self._set("…")
        self.refresh()

    def _set(self, server: str, started: str = "", compat: tuple[str, str] = ("ok", "")) -> None:
        if (server, started, compat) != (self._server, self._started, self._compat):
            self._server, self._started, self._compat = server, started, compat
            self.changed.emit()

    @Slot()
    def refresh(self) -> None:
        def ok(data: dict) -> None:
            self._set(Build(data.get("version") or "?", data.get("commit")).label, data.get("started_at") or "",
                      desktop_status(BUILD.version, data.get("version"), data.get("min_desktop")))

        def err(exc: Exception) -> None:
            self._set("Older than 1.0.0" if getattr(exc, "status", None) == 404 else "Not available")

        self.fetch("version", self.api.version, ok, on_err=err)

    appVersion = Property(str, lambda self: BUILD.label, constant=True)
    serverVersion = Property(str, lambda self: self._server, notify=changed)
    serverStarted = Property(str, lambda self: self._started, notify=changed)
    compatStatus = Property(str, lambda self: self._compat[0], notify=changed)  # ok | recommended | needed
    compatNote = Property(str, lambda self: self._compat[1], notify=changed)
    banner = Property(bool, lambda self: self._compat[0] == "needed", notify=changed)
    summary = Property(str, lambda self: f"{PRODUCT_NAME}: desktop app {BUILD.label}, server {self._server}",
                       notify=changed)
