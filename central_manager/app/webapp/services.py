"""The web app (nvr_client's built dist) served by central itself (docs/WEB_APP_SERVING_PLAN.md).

Same origin as the API: no CORS, and the server-side sign-in cookie just works. Only GET/HEAD requests whose first
path segment is not an API one (/api, /docs, /redoc, /openapi.json: read from the app's own routes) are answered
here; everything else goes to the API untouched. The page files hold no data, so they are public; every API call
still goes through the guard.

- a file that exists in the folder is sent as it is (gzip when the browser accepts it);
- `assets/*` (Vite's hashed names) are cached for a year, everything else is revalidated (ETag) on every load, so a
  new build shows at once;
- any other path without a file extension is a page of the app (/playback, /cameras/12 ...): index.html;
- a missing file with an extension (an old asset) is a real 404, never index.html.
"""

import gzip
import hashlib
import logging
import mimetypes
from pathlib import Path

from settings.settings import BASE_DIR, settings

logger = logging.getLogger(__name__)

SERVED_BY_META = b'<meta name="snvr-served-by" content="central">'
ASSET_CACHE = "public, max-age=31536000, immutable"
REVALIDATE = "no-cache"
CACHE_LIMIT = 2 * 1024 * 1024  # files up to this size are kept in memory (raw + gzip); bigger ones are read per request
# Windows' registry can map .js to text/plain, which browsers refuse for modules: never trust it for these
TYPES = {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".json": "application/json", ".map": "application/json", ".webmanifest": "application/manifest+json",
    ".svg": "image/svg+xml", ".wasm": "application/wasm", ".woff2": "font/woff2", ".woff": "font/woff",
    ".png": "image/png", ".ico": "image/x-icon", ".txt": "text/plain; charset=utf-8",
}
COMPRESSIBLE = {".html", ".js", ".mjs", ".css", ".json", ".map", ".webmanifest", ".svg", ".txt", ".geojson"}

_cache: dict[Path, tuple[tuple[int, int], bytes, bytes | None, str]] = {}


def dist_dir() -> Path:
    path = Path(settings.WEB_DIST_DIR)
    return path if path.is_absolute() else BASE_DIR / path


def active() -> bool:
    return settings.WEB_APP_ENABLED and (dist_dir() / "index.html").is_file()


def describe() -> str:
    if not settings.WEB_APP_ENABLED:
        return "Web app: off (WEB_APP_ENABLED=false), API only"
    if active():
        return f"Web app: served from {dist_dir()}"
    return f"Web app: no build in {dist_dir()} (copy nvr_client/dist there), API only"


def _content_type(path: Path) -> str:
    suffix = path.suffix.lower()
    return TYPES.get(suffix) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def _load(path: Path, stat) -> tuple[bytes, bytes | None, str]:
    """(raw, gzip or None, etag) of a file, cached by (mtime, size). index.html gets the served-by marker."""
    stamp = (stat.st_mtime_ns, stat.st_size)
    hit = _cache.get(path)
    if hit and hit[0] == stamp:
        return hit[1], hit[2], hit[3]
    raw = path.read_bytes()
    if path.name == "index.html" and SERVED_BY_META not in raw:
        raw = raw.replace(b"<head>", b"<head>" + SERVED_BY_META, 1)
    zipped = None
    if path.suffix.lower() in COMPRESSIBLE and len(raw) > 1024:
        zipped = gzip.compress(raw, compresslevel=6, mtime=0)
    etag = '"' + hashlib.sha256(raw).hexdigest()[:20] + '"'
    if len(raw) <= CACHE_LIMIT:
        _cache[path] = (stamp, raw, zipped, etag)
    return raw, zipped, etag


def _resolve(root: Path, url_path: str) -> Path | None:
    """The file under `root` for a URL path, or None (missing, a folder, or outside root)."""
    parts = [p for p in url_path.split("/") if p]
    if any(p in (".", "..") or "\\" in p or ":" in p or "\0" in p for p in parts):
        return None
    if not parts:
        return None
    candidate = (root / Path(*parts)).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


class WebAppMiddleware:
    """Pure ASGI middleware in front of everything (outside CORS, audit and the guard)."""

    def __init__(self, app, routes_of=None):
        self.app = app
        self.routes_of = routes_of  # the FastAPI app, to learn the API's first path segments
        self._reserved: set[str] | None = None

    def reserved(self) -> set[str]:
        if self._reserved is None:
            names = {"api"}
            for route in getattr(self.routes_of, "routes", []):
                first = getattr(route, "path", "").strip("/").split("/")[0]
                if first:
                    names.add(first)
            self._reserved = names
        return self._reserved

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in ("GET", "HEAD") or not active():
            await self.app(scope, receive, send)
            return
        path: str = scope["path"]
        first = path.strip("/").split("/")[0]
        if first in self.reserved():
            await self.app(scope, receive, send)
            return
        root = dist_dir()
        target = _resolve(root, path)
        is_asset = target is not None and first == "assets"
        if target is None:
            last = path.rstrip("/").rsplit("/", 1)[-1]
            if "." in last:  # a file that is not there (e.g. an asset of an older build)
                await _send(send, scope, 404, b'{"detail":"Not Found"}', [(b"content-type", b"application/json")])
                return
            target = root / "index.html"
        await self._serve_file(scope, send, target, is_asset)

    async def _serve_file(self, scope, send, target: Path, is_asset: bool) -> None:
        try:
            stat = target.stat()
            raw, zipped, etag = _load(target, stat)
        except OSError:
            await _send(send, scope, 404, b'{"detail":"Not Found"}', [(b"content-type", b"application/json")])
            return
        headers = [
            (b"content-type", _content_type(target).encode()),
            (b"cache-control", (ASSET_CACHE if is_asset else REVALIDATE).encode()),
            (b"etag", etag.encode()),
            (b"x-content-type-options", b"nosniff"),
        ]
        if target.name == "index.html":
            headers.append((b"referrer-policy", b"same-origin"))
        request = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        if etag in request.get("if-none-match", ""):
            await _send(send, scope, 304, b"", [h for h in headers if h[0] != b"content-type"])
            return
        body = raw
        if zipped is not None:
            headers.append((b"vary", b"accept-encoding"))
            if "gzip" in request.get("accept-encoding", ""):
                body = zipped
                headers.append((b"content-encoding", b"gzip"))
        await _send(send, scope, 200, body, headers)


async def _send(send, scope, status: int, body: bytes, headers: list[tuple[bytes, bytes]]) -> None:
    headers = [*headers, (b"content-length", str(len(body)).encode())]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": b"" if scope["method"] == "HEAD" else body})
