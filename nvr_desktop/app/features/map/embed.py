"""Serving the embedded map page (docs/DESKTOP_MAP_PLAN.md §3.2).

The page is the web map built by `npm run build:embed` into ui/map_embed/. It is served from a custom scheme,
nvrmap://app/…, registered as secure (clipboard, crypto) with CORS (module scripts, the map's worker). Only files
inside that folder are served, plus Qt's qwebchannel.js. Central calls never come here: they go through MapHost.
"""

from __future__ import annotations

import logging
import mimetypes
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QFile, QIODevice
from PySide6.QtWebEngineCore import QWebEngineUrlRequestJob, QWebEngineUrlScheme, QWebEngineUrlSchemeHandler

logger = logging.getLogger(__name__)

SCHEME = b"nvrmap"
HOST = "app"
EMBED_DIR = Path(__file__).resolve().parents[3] / "ui" / "map_embed"
ENTRY = "map-embed.html"
PAGE_URL = f"{SCHEME.decode()}://{HOST}/{ENTRY}"

TYPES = {".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css", ".html": "text/html",
         ".svg": "image/svg+xml", ".woff2": "font/woff2", ".json": "application/json", ".png": "image/png"}


# Chromium switches for the map page (added to any QTWEBENGINE_CHROMIUM_FLAGS already set):
# Windows "native occlusion" marks the view hidden when other windows cover the app (or it sits idle behind them) and
# Chromium drops its frame: the map flashed black before drawing again. The renderer is never put in the background.
CHROMIUM_FLAGS = "--disable-features=CalculateNativeWinOcclusion --disable-backgrounding-occluded-windows"
CACHE_MB = 512  # map tiles on disk, like Chrome's cache (the page is reloaded on every visit)


# CPU render mode: Qt draws in software and Qt WebEngine then turns WebGL off, so MapLibre could not draw. Chromium's
# own GL can still be forced for the page: Direct3D 11 through ANGLE (the graphics card, or Windows' software
# adapter), and SwiftShader (software WebGL) when that fails. The rest of the app stays in CPU mode.
CPU_MODE_FLAGS = "--use-gl=angle --use-angle=d3d11 --disable-gpu-compositing --enable-unsafe-swiftshader --ignore-gpu-blocklist"


def chromium_flags(current: str, render_mode: str = "gpu") -> str:
    extra = CHROMIUM_FLAGS + (" " + CPU_MODE_FLAGS if render_mode == "cpu" else "")
    return " ".join(f for f in (current.strip(), extra) if f)


def make_profile(handler, parent=None):
    """The map page's own browser profile: tiles kept in a disk cache across visits and app restarts (the default
    profile is off-the-record with a small memory cache: every pan downloaded the tiles again). No cookies kept."""
    from PySide6.QtWebEngineQuick import QQuickWebEngineProfile

    profile = QQuickWebEngineProfile(parent)
    profile.setStorageName("map")  # → <AppData>/QtWebEngine/map
    profile.setOffTheRecord(False)
    profile.setHttpCacheType(QQuickWebEngineProfile.HttpCacheType.DiskHttpCache)
    profile.setHttpCacheMaximumSize(CACHE_MB * 1024 * 1024)
    profile.setPersistentCookiesPolicy(QQuickWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
    profile.installUrlSchemeHandler(SCHEME, handler)
    return profile


def register_scheme() -> None:
    """Must run before QGuiApplication is created."""
    scheme = QWebEngineUrlScheme(SCHEME)
    scheme.setSyntax(QWebEngineUrlScheme.Syntax.Host)
    scheme.setFlags(QWebEngineUrlScheme.Flag.SecureScheme | QWebEngineUrlScheme.Flag.CorsEnabled)
    QWebEngineUrlScheme.registerScheme(scheme)


def resolve(url_path: str, root: Path = EMBED_DIR) -> Path | None:
    """The file for a request path, or None (missing, a folder, or outside the page folder)."""
    rel = url_path.lstrip("/") or ENTRY
    try:
        path = (root / rel).resolve()
        path.relative_to(root.resolve())
    except (ValueError, OSError):
        return None
    return path if path.is_file() else None


def content_type(path: Path) -> str:
    return TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def embed_built(root: Path = EMBED_DIR) -> bool:
    return (root / ENTRY).is_file()


class EmbedSchemeHandler(QWebEngineUrlSchemeHandler):
    def requestStarted(self, job: QWebEngineUrlRequestJob) -> None:  # noqa: N802 (Qt name)
        url = job.requestUrl()
        if url.host() != HOST or job.requestMethod() != b"GET":
            job.fail(QWebEngineUrlRequestJob.Error.RequestDenied)
            return
        if url.path() == "/qwebchannel.js":
            file = QFile(":/qtwebchannel/qwebchannel.js")
            if not file.open(QIODevice.OpenModeFlag.ReadOnly):
                job.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
                return
            self._reply(job, b"text/javascript", file.readAll())
            return
        path = resolve(url.path())
        if path is None:
            logger.debug("Map page: no file for %s", url.path())
            job.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
            return
        self._reply(job, content_type(path).encode(), QByteArray(path.read_bytes()))

    @staticmethod
    def _reply(job: QWebEngineUrlRequestJob, kind: bytes, data: QByteArray) -> None:
        buffer = QBuffer(job)  # lives as long as the job
        buffer.setData(data)
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        job.reply(kind, buffer)
