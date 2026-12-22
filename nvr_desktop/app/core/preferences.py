"""User preferences stored with QSettings (the desktop equivalent of the web client's localStorage).

QML singleton `Prefs`. Every preference is a property with a change signal, so UI bindings and stores
react immediately (e.g. changing the central URL reconnects all stores).
"""

from __future__ import annotations

import json

from PySide6.QtCore import Property, QObject, QRect, QSettings, Signal, Slot

from app.features.live import layouts
from app.features.live.tour import clean_tour
from app.video import gpu_preference
from settings.settings import settings

LIVE_PROTOCOLS = ("auto", "rtsp", "hls")
RENDER_MODES = ("auto", "cpu", "gpu")  # see app/video/render_mode.py
NODE_ACCESS_MODES = ("auto", "lan", "public")


class Preferences(QObject):
    centralUrlChanged = Signal()
    pollSecondsChanged = Signal()
    liveProtocolChanged = Signal()
    hlsBufferSecondsChanged = Signal()
    hwdecChanged = Signal()
    sidebarCollapsedChanged = Signal()
    renderModeChanged = Signal()
    gpuPreferenceChanged = Signal()
    nodeAccessChanged = Signal()
    liveVolumeChanged = Signal()
    playbackVolumeChanged = Signal()
    liveSidebarTabChanged = Signal()
    liveExtraWindowsChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._store = QSettings("ShahNVR", "Desktop")
        self._active_render_mode = "gpu"  # set by main.py at startup; fixed for this process
        self._render_mode_at_start = "auto"
        self._active_gpu = ""  # OpenGL renderer name probed at startup ("" in CPU mode)
        self._gpu_preference_at_start = gpu_preference.read()
        self._profile = ""  # per-user prefix of the Live grid keys ("" = shared, auth off; see set_profile)

    # ------------------------------------------------------------------ helpers
    def _get(self, key: str, default, kind=str):
        value = self._store.value(key, default)
        if kind is bool:
            return value in (True, "true", "1", 1)
        try:
            return kind(value)
        except (TypeError, ValueError):
            return default

    def _set(self, key: str, value, signal: Signal) -> None:
        if self._store.value(key) != value:
            self._store.setValue(key, value)
            signal.emit()

    # ------------------------------------------------------------------ central URL
    def _get_central_url(self) -> str:
        return self._get("centralUrl", settings.CENTRAL_URL)

    def _set_central_url(self, value: str) -> None:
        self._set("centralUrl", value.strip().rstrip("/"), self.centralUrlChanged)

    # ------------------------------------------------------------------ display
    def _get_poll(self) -> int:
        return self._get("pollSeconds", 5, int)

    def _set_poll(self, value: int) -> None:
        self._set("pollSeconds", int(value), self.pollSecondsChanged)

    def _get_protocol(self) -> str:
        value = self._get("liveProtocol", "auto")
        return value if value in LIVE_PROTOCOLS else "auto"

    def _set_protocol(self, value: str) -> None:
        if value in LIVE_PROTOCOLS:
            self._set("liveProtocol", value, self.liveProtocolChanged)

    def _get_hls_buffer(self) -> int:
        return max(2, min(10, self._get("hlsBufferSeconds", 5, int)))

    def _set_hls_buffer(self, value: int) -> None:
        self._set("hlsBufferSeconds", max(2, min(10, int(value))), self.hlsBufferSecondsChanged)

    def _get_hwdec(self) -> str:
        return self._get("hwdec", "auto-safe")

    def _set_hwdec(self, value: str) -> None:
        self._set("hwdec", value, self.hwdecChanged)

    def _get_render_mode(self) -> str:
        value = self._get("renderMode", "auto")
        return value if value in RENDER_MODES else "auto"

    def _set_render_mode(self, value: str) -> None:
        if value in RENDER_MODES:
            self._set("renderMode", value, self.renderModeChanged)  # applies after a restart

    def set_active_render_mode(self, mode: str, gpu_name: str | None = None) -> None:
        self._active_render_mode = mode
        self._render_mode_at_start = self._get_render_mode()
        self._active_gpu = gpu_name or ""

    # Windows' per-app graphics card choice; lives in the registry, not QSettings (app/video/gpu_preference.py).
    def _get_gpu_preference(self) -> str:
        return gpu_preference.read()

    def _set_gpu_preference(self, value: str) -> None:
        if value in gpu_preference.CHOICES and value != gpu_preference.read():
            gpu_preference.write(value)  # applies after a restart
            self.gpuPreferenceChanged.emit()

    def _get_sidebar(self) -> bool:
        return self._get("sidebarCollapsed", False, bool)

    def _set_sidebar(self, value: bool) -> None:
        self._set("sidebarCollapsed", bool(value), self.sidebarCollapsedChanged)

    def _get_live_sidebar_tab(self) -> str:
        value = self._get("live/sidebarTab", "groups")
        return value if value in ("all", "locations") else "groups"

    def _set_live_sidebar_tab(self, value: str) -> None:
        self._set("live/sidebarTab", value if value in ("all", "locations") else "groups", self.liveSidebarTabChanged)

    def _get_node_access(self) -> str:
        value = self._get("nodeAccess", "auto")
        return value if value in NODE_ACCESS_MODES else "auto"

    def _set_node_access(self, value: str) -> None:
        if value in NODE_ACCESS_MODES:
            self._set("nodeAccess", value, self.nodeAccessChanged)

    def _get_live_volume(self) -> float:
        return max(0.0, min(1.0, self._get("liveVolume", 0.8, float)))

    def _set_live_volume(self, value: float) -> None:
        self._set("liveVolume", max(0.0, min(1.0, float(value))), self.liveVolumeChanged)

    def _get_playback_volume(self) -> float:
        return max(0.0, min(1.0, self._get("playbackVolume", 0.8, float)))

    def _set_playback_volume(self, value: float) -> None:
        self._set("playbackVolume", max(0.0, min(1.0, float(value))), self.playbackVolumeChanged)

    centralUrl = Property(str, _get_central_url, _set_central_url, notify=centralUrlChanged)
    pollSeconds = Property(int, _get_poll, _set_poll, notify=pollSecondsChanged)
    liveProtocol = Property(str, _get_protocol, _set_protocol, notify=liveProtocolChanged)
    hlsBufferSeconds = Property(int, _get_hls_buffer, _set_hls_buffer, notify=hlsBufferSecondsChanged)
    hwdec = Property(str, _get_hwdec, _set_hwdec, notify=hwdecChanged)
    sidebarCollapsed = Property(bool, _get_sidebar, _set_sidebar, notify=sidebarCollapsedChanged)
    # Live View sidebar tab: "groups" (the group tree) or "all" (flat camera list); docs/GROUPING_PLAN.md
    liveSidebarTab = Property(str, _get_live_sidebar_tab, _set_live_sidebar_tab, notify=liveSidebarTabChanged)
    renderMode = Property(str, _get_render_mode, _set_render_mode, notify=renderModeChanged)
    activeRenderMode = Property(str, lambda self: self._active_render_mode, constant=True)
    renderModeAtStart = Property(str, lambda self: self._render_mode_at_start, constant=True)
    gpuPreference = Property(str, _get_gpu_preference, _set_gpu_preference, notify=gpuPreferenceChanged)
    gpuPreferenceAtStart = Property(str, lambda self: self._gpu_preference_at_start, constant=True)
    gpuPreferenceSupported = Property(bool, lambda self: gpu_preference.supported(), constant=True)
    activeGpu = Property(str, lambda self: self._active_gpu, constant=True)
    nodeAccess = Property(str, _get_node_access, _set_node_access, notify=nodeAccessChanged)
    liveVolume = Property(float, _get_live_volume, _set_live_volume, notify=liveVolumeChanged)
    playbackVolume = Property(float, _get_playback_volume, _set_playback_volume, notify=playbackVolumeChanged)

    # ------------------------------------------------------------------ live grid (used by LiveStore)
    def set_profile(self, key: str) -> None:
        """Keep the Live grid per signed-in user (docs/DESKTOP_AUTH_PLAN.md DD4): "" = today's shared keys."""
        self._profile = f"profiles/{key}/" if key else ""

    def _json(self, key: str, default):
        try:
            return json.loads(self._store.value(key, "null"))
        except (TypeError, ValueError):
            return default

    def _live(self, name: str, slot: int = 0) -> str:
        """Key of a per-window Live value: the main window keeps the old keys (slot 0), pop-out window n (2–5) has
        its own `live/screen<n>/…` (docs/CUSTOM_GRID_PLAN.md Phase 3)."""
        return f"{self._profile}live/{name}" if not slot else f"{self._profile}live/screen{int(slot)}/{name}"

    def live_layout(self, slot: int = 0) -> tuple[str, list[int | None]]:
        """(layout id, 16 tiles). Grids saved before custom layouts hold 1 / 4 / 9 / 16: read as "1" / "2x2" / …;
        an unknown or deleted layout falls back to 2×2 (docs/CUSTOM_GRID_PLAN.md §3)."""
        known = layouts.BUILTIN_IDS | {layout["id"] for layout in self.custom_layouts()}
        layout_id = layouts.migrate_layout_id(self._store.value(self._live("layout", slot), None), known)
        return layout_id, layouts.clean_tiles(self._json(self._live("tiles", slot), None))

    def save_live_layout(self, layout_id: str, tiles: list[int | None], slot: int = 0) -> None:
        self._store.setValue(self._live("layout", slot), str(layout_id))
        self._store.setValue(self._live("tiles", slot), json.dumps(tiles))

    def custom_layouts(self) -> list[dict]:
        """The user's own grid layouts (validated; broken entries are dropped)."""
        return layouts.clean_custom_layouts(self._json(f"{self._profile}live/customLayouts", []))

    def save_custom_layouts(self, items: list[dict]) -> None:
        self._store.setValue(f"{self._profile}live/customLayouts", json.dumps(items))

    def live_views(self) -> list[dict]:
        """Saved views: layout + the camera in each tile + the played group / location."""
        return layouts.clean_views(self._json(f"{self._profile}live/views", []))

    def save_live_views(self, items: list[dict]) -> None:
        self._store.setValue(f"{self._profile}live/views", json.dumps(items))

    def live_tour(self) -> dict | None:
        """The last camera tour settings (docs/CUSTOM_GRID_PLAN.md Phase 2), or None."""
        return clean_tour(self._json(f"{self._profile}live/tour", None))

    def save_live_tour(self, settings: dict | None) -> None:
        self._store.setValue(f"{self._profile}live/tour", json.dumps(settings))

    def group_tree_expanded(self, key: str) -> str:
        """Expanded group keys of one group tree (a JSON list; app/features/groups/tree_store.py)."""
        return str(self._store.value(f"groupTrees/{key}", "") or "")

    def save_group_tree_expanded(self, key: str, raw: str) -> None:
        self._store.setValue(f"groupTrees/{key}", raw)

    def live_scope(self, slot: int = 0) -> dict | None:
        """The group or location played on the grid ({"groupId" | "locationId", "name"}), or None."""
        try:
            scope = json.loads(self._store.value(self._live("scope", slot), "null"))
        except (TypeError, ValueError):
            return None
        if isinstance(scope, dict) and isinstance(scope.get("groupId"), int) and scope["groupId"] > 0:
            return {"groupId": scope["groupId"], "name": str(scope.get("name") or "")}
        if isinstance(scope, dict) and isinstance(scope.get("locationId"), int) and scope["locationId"] > 0:
            return {"locationId": scope["locationId"], "name": str(scope.get("name") or "")}
        return None

    def save_live_scope(self, scope: dict | None, slot: int = 0) -> None:
        self._store.setValue(self._live("scope", slot), json.dumps(scope))

    # ------------------------------------------------------------------ pop-out Live windows (Phase 3)
    def _get_live_extra_windows(self) -> int:
        return max(0, min(4, self._get("live/extraWindows", 0, int)))

    def _set_live_extra_windows(self, value: int) -> None:
        self._set("live/extraWindows", max(0, min(4, int(value))), self.liveExtraWindowsChanged)

    # per PC (not per user): how many windows this PC can drive depends on its hardware
    liveExtraWindows = Property(int, _get_live_extra_windows, _set_live_extra_windows, notify=liveExtraWindowsChanged)

    def live_screens(self) -> list[dict]:
        """The pop-out windows open at the last quit / sign-out of this user: [{slot, monitor, geometry, fullscreen}]."""
        items = self._json(f"{self._profile}live/screens", [])
        out, seen = [], set()
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict) or item.get("slot") not in (2, 3, 4, 5) or item["slot"] in seen:
                continue
            geometry = item.get("geometry")
            if not (isinstance(geometry, list) and len(geometry) == 4 and all(isinstance(v, int) for v in geometry)):
                geometry = None
            seen.add(item["slot"])
            out.append({"slot": item["slot"], "monitor": str(item.get("monitor") or ""), "geometry": geometry,
                        "fullscreen": bool(item.get("fullscreen"))})
        return out

    def save_live_screens(self, items: list[dict]) -> None:
        self._store.setValue(f"{self._profile}live/screens", json.dumps(items))

    def live_screen_extra(self, slot: int) -> dict:
        """What a pop-out window shows besides its grid: the opened view and the running tour (restored on restart)."""
        value = self._json(self._live("extra", slot), {})
        if not isinstance(value, dict):
            return {"viewId": "", "tour": None}
        return {"viewId": str(value.get("viewId") or ""), "tour": clean_tour(value.get("tour"))}

    def save_live_screen_extra(self, slot: int, view_id: str, tour: dict | None) -> None:
        self._store.setValue(self._live("extra", slot), json.dumps({"viewId": view_id, "tour": tour}))

    # ------------------------------------------------------------------ window state
    def window_state(self) -> tuple[QRect | None, bool]:
        """(last normal geometry or None, was maximized)."""
        geometry = self._store.value("window/geometry")
        maximized = self._store.value("window/maximized", False, type=bool)
        return (geometry if isinstance(geometry, QRect) and geometry.isValid() else None), maximized

    def save_window_state(self, geometry: QRect | None, maximized: bool) -> None:
        if geometry is not None:
            self._store.setValue("window/geometry", geometry)
        self._store.setValue("window/maximized", bool(maximized))

    @Slot()
    def reset(self) -> None:
        self._store.clear()
        for signal in (self.centralUrlChanged, self.pollSecondsChanged, self.liveProtocolChanged,
                       self.hlsBufferSecondsChanged,
                       self.hwdecChanged, self.sidebarCollapsedChanged,
                       self.renderModeChanged, self.nodeAccessChanged, self.liveVolumeChanged,
                       self.playbackVolumeChanged, self.liveSidebarTabChanged, self.liveExtraWindowsChanged):
            signal.emit()
