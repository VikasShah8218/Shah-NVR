"""ScreensStore (QML singleton `Screens`): pop-out Live windows for a second (third…) monitor.
docs/CUSTOM_GRID_PLAN.md Phase 3 (§11, decisions D8–D14).

- Settings → "Extra Live windows" (0–4, per PC, default 0 = off) caps how many pop-out windows may be open.
- Each pop-out window has its own LiveStore (slot 2–5, its own grid keys in Preferences). Stores are created on first
  use and kept for reuse: a closed window's store is deactivated (no polling, no tour, no tracked cameras).
- Pop out moves the main grid into a new window (D9); "Back to main window" moves it back when the main grid is empty.
- One tile with sound in the whole app (D11), one PTZ panel in the whole app (D12).
- Sign-out / user switch closes every pop-out; the windows open at that moment (monitor, place, size, full screen)
  come back at the user's next sign-in or app start (D10, D13). Closing a window yourself forgets it.
- More than 32 playing tiles in all windows together: a warning banner once per session, nothing is blocked (D14).

Windows themselves live in QML (ui/Main.qml → ScreenWindow.qml, one Loader per slot); this store never holds a
window object. Each window reports its place with `noteWindow`, and asks `placement(slot)` where to open.
"""

from __future__ import annotations

import logging
import time
from typing import Callable

from PySide6.QtCore import Property, QCoreApplication, QObject, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication

from app.core.context import AppContext
from app.core.store import BaseStore

logger = logging.getLogger(__name__)

SLOTS = (2, 3, 4, 5)
MAX_EXTRA_WINDOWS = 4
LOAD_WARNING_TILES = 32  # D14: more tiles than this in all Live windows together → one warning per session
DEFAULT_SIZE = (1280, 760)


# ---------------------------------------------------------------------------- pure rules (unit-tested)
def free_slot(open_slots) -> int:
    """The lowest pop-out number not in use (window titles "Live 2" … "Live 5"), 0 when all are taken."""
    return next((s for s in SLOTS if s not in set(open_slots)), 0)


def _intersects(a: list[int], m: dict) -> bool:
    x, y, w, h = a
    return x < m["x"] + m["width"] and m["x"] < x + w and y < m["y"] + m["height"] and m["y"] < y + h


def centered(monitor: dict, size=DEFAULT_SIZE, offset: int = 0) -> list[int]:
    """A normal window of `size` in the middle of `monitor` (shrunk to fit), shifted by `offset` px."""
    w, h = min(size[0], monitor["width"]), min(size[1], monitor["height"])
    x = monitor["x"] + (monitor["width"] - w) // 2 + offset
    y = monitor["y"] + (monitor["height"] - h) // 2 + offset
    return [x, y, w, h]


def placement(entry: dict | None, monitors: list[dict], slot: int) -> dict:
    """Where a pop-out window opens: {monitor, x, y, width, height, fullscreen}.

    - A saved window goes back to its monitor (matched by name) at its place, full screen if it was.
    - Its monitor is gone (or the place is off every screen): a normal window on the main screen (D10).
    - A new window: the middle of the first monitor that is not the main screen (the point of a pop-out), else the
      main screen; each slot is shifted a little so windows never open exactly on top of each other.
    """
    if not monitors:
        x, y, w, h = [100, 100, *DEFAULT_SIZE]
        return {"monitor": "", "x": x, "y": y, "width": w, "height": h, "fullscreen": False}
    primary = next((m for m in monitors if m.get("primary")), monitors[0])
    offset = (slot - 2) * 32
    if entry:
        monitor = next((m for m in monitors if m["name"] == entry.get("monitor")), None)
        geometry = entry.get("geometry")
        if monitor is not None and geometry and _intersects(geometry, monitor):
            x, y, w, h = geometry
            return {"monitor": monitor["name"], "x": x, "y": y, "width": w, "height": h,
                    "fullscreen": bool(entry.get("fullscreen"))}
        size = tuple(geometry[2:]) if geometry else DEFAULT_SIZE
        x, y, w, h = centered(primary, size, offset)
        return {"monitor": primary["name"], "x": x, "y": y, "width": w, "height": h, "fullscreen": False}
    target = next((m for m in monitors if not m.get("primary")), primary)
    x, y, w, h = centered(target, DEFAULT_SIZE, offset)
    return {"monitor": target["name"], "x": x, "y": y, "width": w, "height": h, "fullscreen": False}


def monitors_now() -> list[dict]:
    """Every connected monitor: name, a label for the "Show on" menu and its free area (no task bar)."""
    primary = QGuiApplication.primaryScreen()
    out = []
    for i, screen in enumerate(QGuiApplication.screens()):
        area = screen.availableGeometry()
        size = screen.geometry()
        is_primary = screen == primary
        out.append({"name": screen.name(), "x": area.x(), "y": area.y(), "width": area.width(), "height": area.height(),
                    "primary": is_primary,
                    "label": f"Screen {i + 1} · {size.width()} × {size.height()}" + (" (main)" if is_primary else "")})
    return out


# ---------------------------------------------------------------------------- the store
class ScreensStore(BaseStore):
    windowsChanged = Signal()
    allowedChanged = Signal()
    monitorsChanged = Signal()
    tilesChanged = Signal()
    ptzChanged = Signal()
    quitChanged = Signal()

    def __init__(self, ctx: AppContext, main, make_store: Callable[[int], QObject],
                 make_camera_list: Callable[[], QObject] | None = None, monitors: Callable[[], list[dict]] = monitors_now,
                 parent=None):
        super().__init__(ctx, parent)
        self._main = main
        self._make_store = make_store
        self._make_camera_list = make_camera_list
        self._monitors_fn = monitors
        self._monitors: list[dict] = monitors()
        self._stores: dict[int, QObject] = {}  # slot → LiveStore (kept for reuse)
        self._lists: dict[int, QObject] = {}  # slot → camera list of that window (own search text)
        self._open: list[int] = []  # open slots, oldest first
        self._places: dict[int, dict] = {}  # slot → {slot, monitor, geometry, fullscreen} as last reported
        self._warned = False
        self._quitting = False       # the app is closing: every Live window frees its players, then quits
        self._quit_left: set[int] = set()  # pop-out slots still freeing their players
        self._dirty = False  # the open windows changed since they were last written
        self._load_warning = False
        self._ptz_owner = -1  # slot whose PTZ panel is open (0 = main window), -1 = none
        self._save_timer = QTimer(self, singleShot=True, interval=500)
        self._save_timer.timeout.connect(self.flush)
        self._wire(main)
        ctx.prefs.liveExtraWindowsChanged.connect(self.allowedChanged)
        auth = getattr(ctx, "auth", None)
        if auth is not None:
            auth.sessionEnded.connect(self.closeAll)
            auth.sessionStarted.connect(lambda: QTimer.singleShot(0, self.restore))
        app = QGuiApplication.instance()
        if isinstance(app, QGuiApplication):
            app.screenAdded.connect(self._screen_added)
            app.screenRemoved.connect(self._screens_changed)
            app.primaryScreenChanged.connect(self._screens_changed)
            for screen in app.screens():
                screen.availableGeometryChanged.connect(self._screens_changed)

    # ------------------------------------------------------------------ wiring of one Live window
    def _wire(self, store) -> None:
        store.sharedSaved.connect(lambda s=store: self._shared_saved(s))
        store.audioTaken.connect(lambda s=store: self._audio_taken(s))
        store.gridChanged.connect(self._update_tiles)

    def _all(self) -> list:
        return [self._main] + [self._stores[s] for s in self._open]

    def _shared_saved(self, origin) -> None:
        for store in self._all():
            if store is not origin:
                store.reloadShared()

    def _audio_taken(self, origin) -> None:
        for store in [self._main, *self._stores.values()]:
            if store is not origin:
                store.muteAll()

    def _store(self, slot: int):
        if slot not in self._stores:
            store = self._make_store(slot)
            if store.parent() is None:
                store.setParent(self)  # owned here, never by QML (storeFor hands it to the window)
            self._wire(store)
            self._stores[slot] = store
        return self._stores[slot]

    def _screen_added(self, screen) -> None:
        screen.availableGeometryChanged.connect(self._screens_changed)
        self._screens_changed()

    def _screens_changed(self, *_args) -> None:
        self._monitors = self._monitors_fn()
        self.monitorsChanged.emit()

    # ------------------------------------------------------------------ state for QML
    allowedWindows = Property(int, lambda self: self.ctx.prefs.liveExtraWindows, notify=allowedChanged)
    maxWindows = Property(int, lambda self: MAX_EXTRA_WINDOWS, constant=True)
    openSlots = Property("QVariantList", lambda self: list(self._open), notify=windowsChanged)
    openCount = Property(int, lambda self: len(self._open), notify=windowsChanged)
    canPopOut = Property(bool, lambda self: len(self._open) < self.ctx.prefs.liveExtraWindows,
                         notify=windowsChanged)
    monitors = Property("QVariantList", lambda self: list(self._monitors), notify=monitorsChanged)

    def _total_tiles(self) -> int:
        return sum(len(store.onView) for store in self._all())

    totalTiles = Property(int, _total_tiles, notify=tilesChanged)
    overLimit = Property(bool, lambda self: self._total_tiles() > LOAD_WARNING_TILES, notify=tilesChanged)
    loadWarning = Property(bool, lambda self: self._load_warning, notify=tilesChanged)
    loadWarningTiles = Property(int, lambda self: LOAD_WARNING_TILES, constant=True)

    def _update_tiles(self) -> None:
        over = self._total_tiles() > LOAD_WARNING_TILES
        if over and not self._warned:  # D14: once per session
            self._warned = True
            self._load_warning = True
        elif not over:
            self._load_warning = False
        self.tilesChanged.emit()

    @Slot()
    def dismissLoadWarning(self) -> None:
        self._load_warning = False
        self.tilesChanged.emit()

    @Slot(int, result=QObject)
    def storeFor(self, slot: int):
        """The LiveStore of pop-out window `slot` (0 = the main window's)."""
        return self._main if slot == 0 else self._store(slot)

    @Slot(int, result=QObject)
    def cameraList(self, slot: int):
        """The camera list of a pop-out window (own search text; loaded when the window shows it)."""
        if self._make_camera_list is None:
            return None
        if slot not in self._lists:
            camera_list = self._make_camera_list()
            if camera_list.parent() is None:
                camera_list.setParent(self)
            self._lists[slot] = camera_list
        return self._lists[slot]

    # ------------------------------------------------------------------ open / close
    def _open_slot(self, state: dict | None = None, extra: dict | None = None) -> int:
        slot = free_slot(self._open)
        store = self._store(slot)
        store.activate(state)
        if extra:
            store.restore_extra(extra)
        self._open.append(slot)
        self._places.pop(slot, None)
        self.windowsChanged.emit()
        self._update_tiles()
        self._schedule_save()
        return slot

    def _check_cap(self) -> str:
        allowed = self.ctx.prefs.liveExtraWindows
        if allowed <= 0:
            return "Extra Live windows are off. Turn them on in Settings → Live."
        if len(self._open) >= allowed:
            return f"All {allowed} extra Live window{'s are' if allowed > 1 else ' is'} open (Settings → Live)."
        return ""

    @Slot(result=str)
    def popOut(self) -> str:
        """Move the main grid (layout, cameras, played group, view, running tour) into a new window (D9).
        Returns "" or the reason it cannot open."""
        error = self._check_cap()
        if error:
            return error
        self._open_slot(self._main.takeGrid())
        return ""

    @Slot(str, result=str)
    def openView(self, view_id: str) -> str:
        """A saved view in a new window (Views menu → "Open in new window"); the main grid stays as it is."""
        error = self._check_cap()
        if error:
            return error
        slot = self._open_slot({"layoutId": "", "tiles": [], "scope": None})
        self._store(slot).openView(view_id)
        return ""

    @Slot(int, result=str)
    def backToMain(self, slot: int) -> str:
        """Move a pop-out's grid back into the main window (only when the main grid is empty) and close it."""
        if slot not in self._open:
            return ""
        if self._main.onView or self._main.touring:
            return "The main window's grid is not empty: clear it first."
        self._main.loadGrid(self._store(slot).takeGrid())
        self.close(slot)
        return ""

    @Slot(int)
    def close(self, slot: int) -> None:
        """The user closed window `slot`: it is forgotten (not reopened at the next start)."""
        if slot not in self._open:
            return
        self._stores[slot].deactivate()
        self._open.remove(slot)
        self._places.pop(slot, None)
        self._quit_left.discard(slot)
        self.windowsChanged.emit()
        self.quitChanged.emit()
        self._update_tiles()
        self._dirty = True
        self.flush()

    # ------------------------------------------------------------------ quitting (docs/DESKTOP_LOAD_GUARD_PLAN.md P1)
    # Destroying playing players at exit crashed (0xC0000005) and took > 30 s with many GPU tiles. Main.qml hides
    # every window, calls beginQuit(); each Live window pauses its tiles and frees them one per frame, a pop-out
    # reports quitReleased(slot); when quitPending is 0 (and the main Live page is free) the app really quits.
    @Slot()
    def beginQuit(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        self._quit_left = set(self._open)
        self._quit_started = time.monotonic()
        logger.info("Quit: freeing the Live players (%d tiles, %d pop-out windows)", self._total_tiles(), len(self._open))
        self.flush()  # the windows come back at the next start (D13)
        self.quitChanged.emit()

    @Slot(int)
    def quitReleased(self, slot: int) -> None:
        self._quit_left.discard(slot)
        logger.info("Quit: window %d freed its players after %.2f s", slot, time.monotonic() - self._quit_started)
        self.quitChanged.emit()

    @Slot()
    def finishQuit(self) -> None:
        """Players freed (or 5 s passed): close the pop-out windows and end the event loop. Explicit, because closing
        the main window while a pop-out is still shown never emits lastWindowClosed: the app kept running, windowless,
        and blocked the next start ("already running")."""
        self.closeAll()
        logger.info("Quit: done after %.2f s", time.monotonic() - getattr(self, "_quit_started", time.monotonic()))
        QTimer.singleShot(0, QCoreApplication.quit)

    quitting = Property(bool, lambda self: self._quitting, notify=quitChanged)
    quitPending = Property(int, lambda self: len(self._quit_left), notify=quitChanged)

    @Slot()
    def closeAll(self) -> None:
        """Sign-out / another user / quit: close every window but remember them for this user's next start."""
        if not self._open:
            return
        self.flush()
        for slot in list(self._open):
            self._stores[slot].deactivate()
        self._open.clear()
        self._places.clear()
        self.windowsChanged.emit()
        self._update_tiles()

    @Slot()
    def restore(self) -> None:
        """After sign-in / start: reopen the windows this user had open (up to today's setting) (D10)."""
        if self._open or not getattr(self.ctx, "ready", True) or not self.allowed(1):
            return
        entries = self.ctx.prefs.live_screens()[: self.ctx.prefs.liveExtraWindows]
        for entry in entries:
            slot = entry["slot"]
            extra = self.ctx.prefs.live_screen_extra(slot)
            store = self._store(slot)
            store.activate()
            store.restore_extra(extra)
            self._open.append(slot)
            self._places[slot] = dict(entry)
        if entries:
            self.windowsChanged.emit()
            self._update_tiles()

    @Slot(int, result=int)
    def setAllowed(self, value: int) -> int:
        """Settings → Extra Live windows. Lower than the open windows: the newest ones close (after a confirm in
        QML). Returns how many windows were closed."""
        value = max(0, min(MAX_EXTRA_WINDOWS, int(value)))
        self.ctx.prefs.liveExtraWindows = value
        closed = 0
        while len(self._open) > value:
            self.close(self._open[-1])
            closed += 1
        self.windowsChanged.emit()
        return closed

    # ------------------------------------------------------------------ where the windows are
    @Slot(int, result="QVariant")
    def placement(self, slot: int):
        return placement(self._places.get(slot), self._monitors, slot)

    @Slot(str, int, int, result="QVariant")
    def centeredOn(self, monitor_name: str, width: int, height: int):
        """"Show on" menu: a window of this size in the middle of that monitor."""
        monitor = next((m for m in self._monitors if m["name"] == monitor_name), None)
        if monitor is None:
            return None
        x, y, w, h = centered(monitor, (max(320, int(width)), max(240, int(height))))
        return {"x": x, "y": y, "width": w, "height": h}

    @Slot(int, str, int, int, int, int, bool)
    def noteWindow(self, slot: int, monitor: str, x: int, y: int, width: int, height: int, fullscreen: bool) -> None:
        """A window moved / resized / went full screen (its normal geometry is kept while it is full screen)."""
        if slot not in self._open:
            return
        old = self._places.get(slot) or {}
        geometry = old.get("geometry") if fullscreen and old.get("geometry") else [int(x), int(y), int(width), int(height)]
        self._places[slot] = {"slot": slot, "monitor": monitor or old.get("monitor", ""), "geometry": geometry,
                              "fullscreen": bool(fullscreen)}
        self._schedule_save()

    def _schedule_save(self) -> None:
        self._dirty = True
        self._save_timer.start()

    @Slot()
    def flush(self) -> None:
        """Write the open windows (oldest first) for this user's next start, if they changed. Also called on quit
        and at sign-out (the profile is still the leaving user's then); never writes an emptied list after closeAll."""
        self._save_timer.stop()
        if not self._dirty:
            return
        self._dirty = False
        items = []
        for slot in self._open:
            place = self._places.get(slot) or {}
            items.append({"slot": slot, "monitor": place.get("monitor", ""), "geometry": place.get("geometry"),
                          "fullscreen": bool(place.get("fullscreen"))})
        self.ctx.prefs.save_live_screens(items)

    # ------------------------------------------------------------------ one PTZ panel in the whole app (D12)
    # A closing window's PtzOverlay releases PTZ itself when it is destroyed (and closes the session if it owned it).
    ptzOwner = Property(int, lambda self: self._ptz_owner, notify=ptzChanged)

    @Slot(int)
    def claimPtz(self, slot: int) -> None:
        """Window `slot` opens its PTZ panel: any other open panel closes (it sees ptzOwner change)."""
        if self._ptz_owner != slot:
            self._ptz_owner = slot
            self.ptzChanged.emit()

    @Slot(int, result=bool)
    def releasePtz(self, slot: int) -> bool:
        """The panel of `slot` closed. True when it still owned PTZ (so it should close the PTZ session)."""
        if self._ptz_owner != slot:
            return False
        self._ptz_owner = -1
        self.ptzChanged.emit()
        return True

