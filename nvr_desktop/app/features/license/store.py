"""LicenseStore (QML singleton `License`): Settings -> License and the license banner (docs/LICENSING_PLAN.md L5).

Port of nvr_client/src/features/license/LicenseTab.tsx. Loaded when a session starts and every 5 minutes, because
the sidebar (unlicensed pages hidden, via AuthSession.set_features) and the banner need it on every page. Installing
a key applies at once: the store reloads and the pages / sidebar follow without a restart.
"""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Property, Signal, Slot

from app.core.context import AppContext
from app.core.poller import Poller
from app.core.store import BaseStore
from app.core.tasks import run_task

POLL_SECONDS = 300

STATE_TEXT = {"trial": "Trial", "active": "Active", "expiring": "Ending soon", "grace": "Grace period",
              "restricted": "Restricted", "tampered": "Clock problem"}


def tone(state: str) -> str:
    if state == "active":
        return "ok"
    if state in ("trial", "expiring", "grace"):
        return "warn"
    return "bad"


def expires_text(data: dict) -> str:
    raw = data.get("expires_at")
    if not raw:
        return "Never expires"
    try:
        when = datetime.fromisoformat(str(raw).replace("Z", "+00:00")).astimezone()
    except ValueError:
        return str(raw)
    text = when.strftime("%d %b %Y")
    left = data.get("days_left")
    return f"{text} · {left} days left" if left is not None else text


def usage_text(used, maximum) -> str:
    return f"{used or 0} / {maximum if maximum is not None else 'unlimited'}"


def usage_percent(used, maximum) -> int:
    return min(100, round(100 * (used or 0) / maximum)) if maximum else 0


class LicenseStore(BaseStore):
    changed = Signal()
    keyErrorChanged = Signal()
    busyChanged = Signal()
    activated = Signal()  # a key was installed: the page clears the key field

    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(ctx, parent)
        self._data: dict = {}
        self._key_error = ""
        self._busy = False
        self._license_poller = Poller(self.refresh, POLL_SECONDS, self)
        self._license_poller.start()
        ctx.centralChanged.connect(self._forget)
        auth = getattr(ctx, "auth", None)
        if auth is not None:
            auth.sessionStarted.connect(self.refresh)

    def _forget(self) -> None:
        self._set(None)

    def _set(self, data: dict | None) -> None:
        self._data = data or {}
        auth = getattr(self.ctx, "auth", None)
        if auth is not None and hasattr(auth, "set_features"):
            auth.set_features([f["key"] for f in self._data.get("features") or [] if f.get("enabled")]
                              if data else None)
        self.changed.emit()

    def _set_busy(self, value: bool) -> None:
        if value != self._busy:
            self._busy = value
            self.busyChanged.emit()

    def _set_key_error(self, text: str) -> None:
        if text != self._key_error:
            self._key_error = text
            self.keyErrorChanged.emit()

    # ------------------------------------------------------------------ load / actions
    @Slot()
    def refresh(self) -> None:
        def err(exc: Exception) -> None:
            if getattr(exc, "status", None) == 404:  # older central without licensing: show every page
                self._set(None)

        def ok(data: dict) -> None:
            if (data or {}) != self._data:
                self._set(data)

        self.fetch("license", self.api.license, ok, on_err=err)

    @Slot(str)
    def activate(self, key: str) -> None:
        if not key.strip() or self._busy:
            return
        self._set_key_error("")
        self._set_busy(True)

        def ok(data: dict) -> None:
            self._set_busy(False)
            self._set(data)
            self.activated.emit()
            self.ctx.toasts.success(f"License installed: {data.get('tier', '')}")

        def fail(exc: Exception) -> None:
            self._set_busy(False)
            self._set_key_error(str(exc))

        run_task(lambda: self.api.license_activate(key), ok, fail)

    @Slot()
    def remove(self) -> None:
        self.act(self.api.license_remove, success="License key removed", after=self._set)

    @Slot()
    def clearKeyError(self) -> None:
        self._set_key_error("")

    # ------------------------------------------------------------------ properties
    def _features(self) -> list:
        return [{"key": f.get("key"), "label": f.get("label"), "enabled": bool(f.get("enabled"))}
                for f in self._data.get("features") or []]

    loaded = Property(bool, lambda self: bool(self._data), notify=changed)
    state = Property(str, lambda self: self._data.get("state", ""), notify=changed)
    stateText = Property(str, lambda self: STATE_TEXT.get(self._data.get("state", ""), self._data.get("state", "")),
                         notify=changed)
    tone = Property(str, lambda self: tone(self._data.get("state", "")), notify=changed)
    banner = Property(bool, lambda self: self._data.get("state", "active") not in ("active", "trial"), notify=changed)
    tier = Property(str, lambda self: self._data.get("tier", "") + (
        " (existing install)" if self._data.get("source") == "legacy" else ""), notify=changed)
    message = Property(str, lambda self: self._data.get("message") or "Everything in your license is available.",
                       notify=changed)
    expiresText = Property(str, lambda self: expires_text(self._data) if self._data else "", notify=changed)
    machineCode = Property(str, lambda self: self._data.get("machine_code", ""), notify=changed)
    hasKey = Property(bool, lambda self: self._data.get("serial") is not None, notify=changed)
    keyText = Property(str, lambda self: (f"#{self._data.get('serial')} · {self._data.get('key_hint') or ''}"
                                          + (" · for this machine only" if self._data.get("machine_bound") else ""))
                       if self._data.get("serial") is not None else "", notify=changed)
    camerasText = Property(str, lambda self: usage_text(self._data.get("cameras_used"), self._data.get("cameras_max")),
                           notify=changed)
    camerasPercent = Property(int, lambda self: usage_percent(self._data.get("cameras_used"),
                                                              self._data.get("cameras_max")), notify=changed)
    nodesText = Property(str, lambda self: usage_text(self._data.get("nodes_used"), self._data.get("nodes_max")),
                         notify=changed)
    nodesPercent = Property(int, lambda self: usage_percent(self._data.get("nodes_used"), self._data.get("nodes_max")),
                            notify=changed)
    features = Property("QVariantList", _features, notify=changed)
    keyError = Property(str, lambda self: self._key_error, notify=keyErrorChanged)
    busy = Property(bool, lambda self: self._busy, notify=busyChanged)
