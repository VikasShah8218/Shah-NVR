"""MapHost: the desktop's side of the embedded map page (QML singleton `MapHost`, WebChannel object `mapHost`;
docs/DESKTOP_MAP_PLAN.md §3.2).

- `request`: the page's central calls, sent with this app's session (no token in the page, no CORS); the answer
  comes back as `reply` (status included, so the web code sees 404 / 304 like in a browser).
- `navigate`: a map link (/cameras/12, /playback?…, /live?cameras=…) → the desktop page (app/features/map/links.py).
- `video` / `videoHide` / `expand`: the card's live video is a native mpv tile over the page (QtWebEngine has no
  H.264); MapPage.qml draws it where the page says.
- `session`: the page's sessionStorage (view, layers) kept for this app run, so the map opens where it was left.
"""

from __future__ import annotations

import logging
from urllib.parse import urlsplit

import httpx

from PySide6.QtCore import Property, QObject, QRectF, Signal, Slot
from PySide6.QtGui import QGuiApplication

from app.core.auth.permissions import ALL_PERMS
from app.core.tasks import run_task
from app.features.map.embed import PAGE_URL, embed_built
from app.features.map.links import desktop_target, map_path

logger = logging.getLogger(__name__)

LOCAL_ADMIN = {"id": "0", "username": "local", "display_name": "Local admin", "is_admin": True,
               "permissions": list(ALL_PERMS), "roles": ["Admin"]}
SESSION_MAX = 64  # keys kept from the page's sessionStorage


class MapHost(QObject):
    reply = Signal(int, int, str, str)   # request id, status (0 = unreachable), content type, body
    videoInfo = Signal(int, str)         # camera id, "1920×1080"
    go = Signal(str)                     # desktop → page: open this map path
    probed = Signal(int, bool)           # probe id, the node's LAN address answered
    initChanged = Signal()
    videoChanged = Signal()
    expandRequested = Signal(int, str)   # camera id, profile

    def __init__(self, ctx, router, live, profile=None, parent=None):
        super().__init__(parent)
        self._profile = profile  # the page's browser profile (disk tile cache), app/features/map/embed.py
        self.ctx = ctx
        self.router = router
        self.live = live
        self._path = "/map"
        self._session: dict[str, str] = {}
        self._video: dict = {}  # {camera, profile, rect: QRectF}

    # ------------------------------------------------------------------ page life
    @Slot(int)
    def prepare(self, camera_id: int = 0) -> None:
        """Before the page loads: where it starts (one camera's card, else the map as it was)."""
        self._path = map_path(camera_id)
        self.initChanged.emit()

    @Slot(int)
    def showCamera(self, camera_id: int) -> None:
        """Show on map while the page is already open."""
        if camera_id > 0:
            self.go.emit(map_path(camera_id))

    def _init(self) -> dict:
        auth = self.ctx.auth
        user = dict(auth.user) if auth is not None and auth.state == "signed_in" and auth.user else LOCAL_ADMIN
        return {
            "user": {k: user.get(k) for k in ("id", "username", "display_name", "is_admin", "permissions", "roles")},
            "authEnabled": bool(auth is not None and auth.enabled),
            "webUrl": "",  # share links need the web app's address; the desktop does not know it (no link buttons)
            "nodeAccess": self.ctx.prefs.nodeAccess,
            "path": self._path,
            "session": dict(self._session),
        }

    init = Property("QVariantMap", _init, notify=initChanged)
    pageUrl = Property(str, lambda self: PAGE_URL, constant=True)
    profile = Property(QObject, lambda self: self._profile, constant=True)
    built = Property(bool, lambda self: embed_built(), constant=True)  # ui/map_embed exists (npm run build:embed)

    @Slot(str, str)
    def saveSession(self, key: str, value: str) -> None:
        if key in self._session or len(self._session) < SESSION_MAX:
            self._session[key] = value

    # ------------------------------------------------------------------ central calls
    @Slot(int, str, str, str, str)
    def request(self, request_id: int, method: str, path: str, content_type: str, body: str) -> None:
        central = self.ctx.central
        run_task(lambda: central.passthrough(method.upper(), path, content_type, body),
                 lambda res: self.reply.emit(request_id, res[0], res[1], res[2]),
                 lambda exc: self.reply.emit(request_id, 0, "", ""))

    # ------------------------------------------------------------------ node LAN probe
    @Slot(int, str)
    def probe(self, probe_id: int, ping_url: str) -> None:
        """Is a media node's LAN address reachable? The page cannot ask itself: nodes allow only the web app's origin
        (CORS), so the probe failed and the camera pictures used the node's public address. Only <node>/api/v1/ping."""
        if not is_ping_url(ping_url):
            self.probed.emit(probe_id, False)
            return
        run_task(lambda: reachable(ping_url), lambda ok: self.probed.emit(probe_id, bool(ok)),
                 lambda exc: self.probed.emit(probe_id, False))

    # ------------------------------------------------------------------ links, clipboard
    @Slot(str)
    def navigate(self, path: str) -> None:
        target = desktop_target(path)
        if target is None:
            logger.info("Map link with no desktop page: %s", path)
            return
        live = target.get("live")
        if live and "cameras" in live:
            self.live.playCameras(live["cameras"])
        elif live and "location" in live:
            self.live.playLocation(live["location"], live["name"])
        self.router.go(target["page"], target["id"], target["params"])

    @Slot(str)
    def copy(self, text: str) -> None:
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)

    # ------------------------------------------------------------------ native video over the card
    @Slot(int, str, float, float, float, float)
    def video(self, camera_id: int, profile: str, x: float, y: float, width: float, height: float) -> None:
        new = {"camera": camera_id, "profile": profile, "rect": QRectF(x, y, width, height)}
        if new != self._video:
            if self.live is not None and camera_id != self._video.get("camera"):
                self.live.ensureUrls(camera_id)
            self._video = new
            self.videoChanged.emit()

    @Slot()
    def videoHide(self) -> None:
        if self._video:
            self._video = {}
            self.videoChanged.emit()

    @Slot(int, str)
    def expand(self, camera_id: int, profile: str) -> None:
        self.expandRequested.emit(camera_id, profile)

    @Slot(int, str)
    def reportVideoSize(self, camera_id: int, text: str) -> None:
        self.videoInfo.emit(camera_id, text)

    videoCamera = Property(int, lambda self: self._video.get("camera", 0), notify=videoChanged)
    videoProfile = Property(str, lambda self: self._video.get("profile", ""), notify=videoChanged)
    videoRect = Property(QRectF, lambda self: self._video.get("rect", QRectF()), notify=videoChanged)


def is_ping_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname) and parts.path.endswith("/api/v1/ping") \
        and not parts.query and ".." not in parts.path


def reachable(url: str) -> bool:
    """Any HTTP answer below 500 = reachable (the same rule as the web probe)."""
    try:
        return httpx.get(url, timeout=1.5).status_code < 500
    except httpx.HTTPError:
        return False

