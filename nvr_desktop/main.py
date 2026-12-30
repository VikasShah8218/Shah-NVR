"""Shah-NVR desktop client (Python + PySide6 QML + libmpv).

Run:  py main.py   (inside `workon nvr`)

Startup order matters:
1. logging, then libmpv on PATH (before anything imports `mpv`);
2. the basic render loop (rendering on the GUI thread, required by both video surfaces);
3. QGuiApplication, fonts, the "C" numeric locale libmpv requires;
   then the render mode (GPU/OpenGL or CPU/software, app/video/render_mode.py) - before any window;
4. the stores (Python state for every page), registered as QML singletons under `import App`;
5. ui/Main.qml, then the sign-in session starts (`Auth`: asks central whether sign-in is needed; the shell is
   shown once the user is signed in, or right away when auth is off; docs/DESKTOP_AUTH_PLAN.md).
"""

import gc
import locale
import logging
import os
import sys
import time

from settings.settings import BASE_DIR, settings

logging.basicConfig(level=settings.LOG_LEVEL, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("nvr_desktop")

from app.video.loader import LibmpvMissingError, prepare_libmpv  # noqa: E402

try:
    prepare_libmpv(settings.MPV_DLL_DIR)
except LibmpvMissingError as exc:
    logger.error("%s", exc)
    sys.exit(1)

os.environ.setdefault("QSG_RENDER_LOOP", "basic")  # see app/video/gl_surface.py

from PySide6.QtCore import QSettings, QThreadPool, QUrl  # noqa: E402
from PySide6.QtGui import QFontDatabase, QGuiApplication, QIcon, QWindow  # noqa: E402
from PySide6.QtQml import QQmlApplicationEngine, qmlRegisterSingletonInstance  # noqa: E402
from PySide6.QtQuick import QQuickWindow, QSGRendererInterface  # noqa: E402
from PySide6.QtQuickControls2 import QQuickStyle  # noqa: E402

from app.core.auth.permissions import PAGE_PERMS  # noqa: E402
from app.core.branding import PRODUCT_LOGO_PATH, PRODUCT_NAME  # noqa: E402
from app.core.version import log_version  # noqa: E402

UI_DIR = BASE_DIR / "ui"
ASSETS_DIR = BASE_DIR / "assets"


def load_fonts() -> None:
    for font in (ASSETS_DIR / "fonts").glob("*.ttf"):
        if QFontDatabase.addApplicationFont(str(font)) < 0:
            logger.warning("Could not load font %s", font.name)


def choose_render_mode(preference: str) -> tuple[str, str | None]:
    """GPU (OpenGL) or CPU (software) drawing for this run, plus the GPU's name. Must run before the first window."""
    from app.video import render_mode

    renderer = render_mode.gl_renderer_name() if preference != "cpu" else None
    mode = render_mode.resolve(preference, renderer)
    logger.info("Render mode: %s (preference %s, OpenGL renderer: %s)", mode.upper(), preference,
                renderer if preference != "cpu" else "not probed")
    api = QSGRendererInterface.GraphicsApi
    QQuickWindow.setGraphicsApi(api.OpenGL if mode == "gpu" else api.Software)
    return mode, renderer if mode == "gpu" else None


def build_app():
    """Create the application, stores and QML engine. Returns (app, engine, singletons)."""
    QQuickStyle.setStyle("Basic")  # fully re-skinned by ui/theme + ui/components

    # Map page (docs/DESKTOP_MAP_PLAN.md): Qt WebEngine and the page's nvrmap: scheme must exist before the app
    from PySide6.QtWebEngineQuick import QtWebEngineQuick
    from app.features.map.embed import register_scheme
    register_scheme()
    QtWebEngineQuick.initialize()

    qt_app = QGuiApplication(sys.argv)
    qt_app.setApplicationName(PRODUCT_NAME)
    qt_app.setOrganizationName("ShahNVR")
    qt_app.setWindowIcon(QIcon(str(PRODUCT_LOGO_PATH)))
    locale.setlocale(locale.LC_NUMERIC, "C")  # libmpv requirement
    load_fonts()

    # Imported after QGuiApplication exists (QML types / image provider need it).
    from app.core.auth.session import AuthSession
    from app.core.context import AppContext
    from app.core.format import Formatter
    from app.core.icons import IconProvider
    from app.core.preferences import Preferences
    from app.core.router import Router
    from app.core.status import StatusHelper
    from app.core.toasts import ToastBus
    from app.core.utils import Utils
    from app.features.access.store import AccessStore
    from app.features.apiclients.store import ApiClientsStore
    from app.features.assignments.store import AssignmentsStore
    from app.features.audit.store import AuditStore
    from app.features.cameras.detail_store import CameraDetailStore
    from app.features.cameras.backfill_store import BackfillStore
    from app.features.cameras.options_store import EncoderCamerasStore, LiveCamerasStore, PlaybackCamerasStore
    from app.features.cameras.store import CamerasStore
    from app.features.dashboard.cluster_store import ClusterStore
    from app.features.dashboard.store import DashboardStore
    from app.features.groups.store import GroupsStore
    from app.features.groups.tree_store import LiveGroupsStore, ManageGroupsStore, PickerGroupsStore
    from app.features.hierarchy.store import LocationsStore
    from app.features.hierarchy.tree_store import LiveLocationsStore, ManageLocationsStore, PickerLocationsStore
    from app.features.live.screens import ScreensStore
    from app.features.live.store import LiveStore
    from app.features.live.ptz_store import PtzStore
    from app.features.live.ptz_ws_store import PtzWsStore
    from app.features.nodes.detail_store import NodeDetailStore
    from app.features.nodes.store import NodesStore
    from app.features.onvif.store import DiscoverStore
    from app.features.encoder.store import EncoderStore
    from app.features.events.store import EventsStore
    from app.features.exports.store import ExportsStore
    from app.features.extvideo.store import ExtVideoDetailStore, ExtVideoStore
    from app.features.field.store import FieldDetailStore, FieldStore
    from app.features.playback.bookmarks_store import BookmarksStore
    from app.features.playback.store import PlaybackStore
    from app.features.playback.sync_store import SyncStore
    from app.features.schedules.store import SchedulesStore
    from app.features.settings.integrations_store import IntegrationsStore
    from app.features.settings.about_store import AboutStore
    from app.features.settings.store import SettingsStore
    from app.features.license.store import LicenseStore
    from app.features.map.embed import EmbedSchemeHandler, make_profile
    from app.features.map.host import MapHost
    from app.video import register_video_types
    from app.video.player import set_source_signer

    prefs = Preferences()
    mode, gpu_name = choose_render_mode(settings.RENDER_MODE or prefs.renderMode)
    prefs.set_active_render_mode(mode, gpu_name)
    register_video_types(mode)  # import Nvr.Video: MpvPlayer + MpvSurface (GPU or CPU)
    # the map page's Chromium switches (read when the first web profile is made, below); CPU mode forces its WebGL
    from app.features.map.embed import chromium_flags
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = chromium_flags(os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", ""), mode)
    toasts = ToastBus()
    auth = AuthSession(prefs.centralUrl)
    set_source_signer(auth.sign_url)  # playback playlists get a fresh token on every load
    ctx = AppContext(prefs, toasts, auth)
    router = Router()
    auth.sessionStarted.connect(lambda: _open_start_page(auth, router))
    cluster = ClusterStore(ctx)
    cameras = CamerasStore(ctx)
    nodes = NodesStore(ctx)
    playback_cameras = PlaybackCamerasStore(ctx)
    playback = PlaybackStore(ctx, cameras, nodes, playback_cameras)
    live_groups, manage_groups, picker_groups = LiveGroupsStore(ctx), ManageGroupsStore(ctx), PickerGroupsStore(ctx)
    groups = GroupsStore(ctx, [live_groups, manage_groups, picker_groups])
    camera_detail = CameraDetailStore(ctx, nodes)
    # location hierarchy (docs/ESSI-Service-doc/21_HIERARCHY_DESKTOP_PLAN.md)
    location_trees = [LiveLocationsStore(ctx), ManageLocationsStore(ctx), PickerLocationsStore(ctx)]
    locations = LocationsStore(ctx, location_trees, [cameras.refresh, cameras._refresh_tracked, camera_detail.refresh])
    cameras.saved.connect(lambda _id: [tree.invalidate() for tree in location_trees])
    # recording schedules: after an apply / a schedule change the camera pages show the new recording mode
    schedules = SchedulesStore(ctx, [cameras.refresh, cameras._refresh_tracked, camera_detail.refresh, groups.refreshAll])
    cameras.saved.connect(lambda _id: schedules.notify_camera_changed())
    bookmarks = BookmarksStore(ctx, playback)
    sync = SyncStore(ctx, cameras, nodes, playback)  # synchronized multi-camera playback
    ext_videos = ExtVideoStore(ctx)  # External videos (ENS meeting recordings)
    field = FieldStore(ctx)  # Field streams (phones / drones / body cams)
    live = LiveStore(ctx, cameras, nodes)
    # pop-out Live windows (docs/CUSTOM_GRID_PLAN.md Phase 3): one LiveStore per extra window, own camera list
    screens = ScreensStore(ctx, live, lambda slot: LiveStore(ctx, cameras, nodes, slot=slot),
                           lambda: LiveCamerasStore(ctx, poll=False))
    map_profile = make_profile(EmbedSchemeHandler(qt_app), qt_app)  # disk tile cache (docs/DESKTOP_MAP_PLAN.md §8)
    singletons = {
        "Prefs": prefs,
        "Toasts": toasts,
        "Auth": auth,
        "Router": router,
        "Fmt": Formatter(),
        "Status": StatusHelper(),
        "Utils": Utils(toasts),
        "Cluster": cluster,
        "Cameras": cameras,
        "LiveCameras": LiveCamerasStore(ctx),
        "PlaybackCameras": playback_cameras,
        "EncoderCameras": EncoderCamerasStore(ctx),
        "LiveGroups": live_groups,
        "ManageGroups": manage_groups,
        "PickerGroups": picker_groups,
        "Groups": groups,
        "LiveLocations": location_trees[0],
        "ManageLocations": location_trees[1],
        "PickerLocations": location_trees[2],
        "Locations": locations,
        "Schedules": schedules,
        "Nodes": nodes,
        "Discover": DiscoverStore(ctx, cameras, nodes),
        "Dashboard": DashboardStore(ctx, cluster, nodes),
        "CameraDetail": camera_detail,
        "Backfill": BackfillStore(ctx),
        "Encoder": EncoderStore(ctx, cameras),
        "NodeDetail": NodeDetailStore(ctx, cameras, nodes),
        "Assignments": AssignmentsStore(ctx),
        "Live": live,
        "MapHost": MapHost(ctx, router, live, map_profile),  # the embedded map page's bridge (docs/DESKTOP_MAP_PLAN.md)
        "Screens": screens,
        "Ptz": PtzStore(ctx),
        "PtzWs": PtzWsStore(ctx, cameras, nodes),
        "Playback": playback,
        "Sync": sync,
        "Exports": ExportsStore(ctx, nodes),  # evidence export packages (EVIDENCE_EXPORT_PLAN E1)
        "Bookmarks": bookmarks,
        "Events": EventsStore(ctx, playback, bookmarks),
        "SettingsPage": SettingsStore(ctx),
        "Integrations": IntegrationsStore(ctx),  # Settings -> Integrations (server settings)
        "License": LicenseStore(ctx),  # Settings -> License + banner + licensed pages (LICENSING_PLAN L5)
        "About": AboutStore(ctx),  # Settings -> About + sidebar line (VERSIONING_PLAN V1)
        "Access": AccessStore(ctx),
        "ApiClients": ApiClientsStore(ctx),  # outside applications of the external API
        "AuditLog": AuditStore(ctx),
        "ExtVideos": ext_videos,
        "ExtVideoDetail": ExtVideoDetailStore(ctx, ext_videos),
        "Field": field,
        "FieldDetail": FieldDetailStore(ctx, field),
    }
    for name, instance in singletons.items():
        qmlRegisterSingletonInstance(type(instance), "App", 1, 0, name, instance)

    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("ProductName", PRODUCT_NAME)
    engine.rootContext().setContextProperty("ProductLogo", QUrl.fromLocalFile(str(PRODUCT_LOGO_PATH)))
    engine.addImageProvider("icon", IconProvider())
    engine.load(UI_DIR / "Main.qml")
    return qt_app, engine, singletons


def _open_start_page(auth, router) -> None:
    """After sign-in: another user starts on their start page; the same user keeps their page if still allowed."""
    if auth.user_switched() or not auth.can(*PAGE_PERMS.get(router.page, ())) or not auth._pages().get(router.page, True):
        router.reset(auth.start_page())


def restore_window(window: QQuickWindow, prefs) -> None:
    """Reopen where the user left the window (if that place is still on a connected screen)."""
    geometry, maximized = prefs.window_state()
    if geometry is not None and any(s.availableGeometry().intersects(geometry) for s in QGuiApplication.screens()):
        window.setGeometry(geometry)
    if maximized:
        window.showMaximized()


def save_window(window: QQuickWindow, prefs) -> None:
    visibility = window.visibility()
    if visibility == QWindow.Visibility.FullScreen:  # Live/Playback fullscreen is not a window state to keep
        return
    maximized = visibility == QWindow.Visibility.Maximized
    prefs.save_window_state(None if maximized else window.geometry(), maximized)


def main() -> int:
    log_version(logger, "Desktop app")
    from app.core.single_instance import SingleInstance  # docs/DESKTOP_AUTH_PLAN.md DD2
    if SingleInstance.notify_running():
        logger.info("Shah-NVR is already running: showing that window")
        return 0
    qt_app, engine, singletons = build_app()
    if not engine.rootObjects():
        logger.error("Failed to load ui/Main.qml")
        return 1
    instance = SingleInstance(qt_app)
    instance.listen()
    window = engine.rootObjects()[0]
    def bring_to_front():
        if window.visibility() == QWindow.Visibility.Minimized:
            window.showNormal()
        window.raise_()
        window.requestActivate()

    instance.activated.connect(bring_to_front)
    singletons["Auth"].bringToFront.connect(bring_to_front)  # browser sign-in finished (DESKTOP_AUTH_V2_PLAN)
    from app.core.window_chrome import apply_window_chrome
    apply_window_chrome(window)
    restore_window(window, singletons["Prefs"])
    qt_app.aboutToQuit.connect(lambda: save_window(window, singletons["Prefs"]))
    # the pop-out Live windows are written for the next start before QML (and the windows) go away
    qt_app.aboutToQuit.connect(singletons["Screens"].flush)
    singletons["Auth"].start()
    code = qt_app.exec()
    # Orderly shutdown: destroy QML (and with it every video player) while Python is fully alive,
    # then let running background requests finish.
    t0 = time.monotonic()
    del engine
    t1 = time.monotonic()
    QThreadPool.globalInstance().waitForDone(3000)
    logger.info("Exit: QML destroyed in %.2f s, background work done in %.2f s", t1 - t0, time.monotonic() - t1)
    # Every player is freed by now (Main.qml quit sequence, DESKTOP_LOAD_GUARD_PLAN P1) and QML is destroyed.
    # Letting Python + Qt tear down the rest crashed after Live had played: access violation inside Qt's Windows
    # platform plugin (qwindows.dll), with all mpv players already terminated. So: write the settings, flush the
    # logs and end the process here. (os._exit is safe only now: with GPU decoders still open it left processes
    # stuck in the driver, docs/memory/11 "Benchmark gotcha".)
    for obj in gc.get_objects():
        if isinstance(obj, QSettings):
            obj.sync()
    logging.shutdown()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)


if __name__ == "__main__":
    sys.exit(main())
