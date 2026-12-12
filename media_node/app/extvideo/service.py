"""External Video Store on the media node (docs/ESSI-Service-doc/30_EXTERNAL_VIDEO_STORE_PLAN.md §6).

download_tick(): one file at a time. Claim a job from central, stream the signed ENS link into `_tmp/<id>.part`
(10 s to connect, 120 s waiting for data, at most 3 redirects on the same origin, never after the link's expiry),
check the size, finish it (duration, audio to AAC when needed, index at the front), move it to
`<EXTVIDEO_DIR>/<YYYY-MM-DD>/<id>/<file name>` and report it. Failures go back to central, which plans the next try.

cleanup_tick(): remove the files central marked for deletion, and partial downloads older than 24 h.

The folder is this module's own: camera recording, the indexer and disk retention never look at it.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import shutil
import ssl
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import certifi
import httpx

from app.node.utils import CentralError, central, runtime
from settings.settings import settings

logger = logging.getLogger("node.extvideo")

ID_RE = re.compile(r"^ev_[0-9a-f]{24}$")
MAX_REDIRECTS = 3
CONNECT_TIMEOUT, READ_TIMEOUT = 10.0, 120.0
PROGRESS_EVERY_SECONDS = 15
TMP_MAX_AGE_SECONDS = 24 * 3600


class _State:
    busy: bool = False
    current: str | None = None


state = _State()


class DownloadError(Exception):
    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


class Dropped(Exception):
    """Central no longer wants this file (deleted, or the claim moved to another try)."""


def root() -> Path:
    return settings.EXTVIDEO_DIR


def free_bytes() -> int | None:
    try:
        root().mkdir(parents=True, exist_ok=True)
        return max(shutil.disk_usage(root()).free - int(settings.EXTVIDEO_MIN_FREE_GB * 1024 ** 3), 0)
    except OSError:
        return None


def _used_bytes() -> int:
    total = 0
    if root().exists():
        for path in root().rglob("*"):
            try:
                if path.is_file():
                    total += path.stat().st_size
            except OSError:
                continue
    return total


async def report() -> dict:
    if not settings.EXTVIDEO_ENABLED:
        return {"enabled": False}
    return {"enabled": True, "free_bytes": free_bytes(), "used_bytes": await asyncio.to_thread(_used_bytes),
            "busy": state.busy}


def safe_name(name: str) -> str:
    """A file name that cannot leave its folder (ENS names look like recording-group-<subject>-<room>-<time>.mp4)."""
    base = Path(str(name).replace("\\", "/")).name
    cleaned = re.sub(r"[^A-Za-z0-9._ -]", "_", base).strip(" .") or "video.mp4"
    return cleaned[:180]


def find_file(item_id: str) -> Path | None:
    """The stored file of an item: `<root>/<date>/<id>/<one file>`."""
    if not ID_RE.match(item_id) or not root().exists():
        return None
    for folder in root().glob(f"*/{item_id}"):
        if folder.is_dir():
            for path in folder.iterdir():
                if path.is_file() and not path.name.endswith((".part", ".tmp.mp4")):
                    return path
    return None


def tls_verify() -> ssl.SSLContext | bool:
    """Normal CA list, plus EXTVIDEO_CA_FILE (.env) and the certificates added on central's Settings → Integrations
    page (60_RUNTIME_SETTINGS_PLAN.md), for a LAN ENS with a self-signed certificate. Checks are never switched off."""
    extra = settings.EXTVIDEO_CA_FILE.strip()
    pems = list(runtime.extvideo_ca_pems)
    if not extra and not pems:
        return True
    ctx = ssl.create_default_context(cafile=certifi.where())
    if extra:
        path = Path(extra)
        if not path.is_absolute():
            path = Path(__file__).resolve().parents[2] / path
        try:
            ctx.load_verify_locations(cafile=str(path))
        except (OSError, ssl.SSLError) as exc:
            raise DownloadError(f"EXTVIDEO_CA_FILE cannot be loaded: {exc.__class__.__name__}") from None
    for pem in pems:
        try:
            ctx.load_verify_locations(cadata=pem)
        except (ssl.SSLError, ValueError):
            logger.warning("A certificate from central's runtime settings could not be loaded; skipped")
    return ctx


def _origin(url: str) -> tuple[str, str, int]:
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    return scheme, (parts.hostname or "").lower(), parts.port or (443 if scheme == "https" else 80)


# ---------------------------------------------------------------- download

async def _download(job: dict, part: Path) -> int:
    url = job["url"]
    expires = job.get("link_expires_at")
    if expires and time.time() >= expires:
        raise DownloadError("Download link expired; ENS must send the meeting again", retryable=False)
    origin = _origin(url)
    timeout = httpx.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT)
    proxy = settings.EXTVIDEO_DOWNLOAD_PROXY or None
    received = 0
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, proxy=proxy, verify=tls_verify()) as client:
        for hop in range(MAX_REDIRECTS + 1):
            async with client.stream("GET", url) as resp:
                if resp.status_code in (301, 302, 303, 307, 308):
                    location = resp.headers.get("location")
                    if not location or hop >= MAX_REDIRECTS:
                        raise DownloadError("Too many redirects")
                    url = urljoin(url, location)
                    if _origin(url) != origin:
                        raise DownloadError("Redirect to another origin refused", retryable=False)
                    continue
                if resp.status_code != 200:
                    raise DownloadError(f"ENS answered HTTP {resp.status_code}")
                last_report = time.monotonic()
                with part.open("wb") as out:
                    async for block in resp.aiter_bytes(1024 * 1024):
                        out.write(block)
                        received += len(block)
                        if time.monotonic() - last_report >= PROGRESS_EVERY_SECONDS:
                            last_report = time.monotonic()
                            try:
                                await central.extvideo_progress(job["id"], runtime.node_id, received)
                            except CentralError as exc:
                                if exc.status_code in (404, 409):
                                    raise Dropped() from exc
                length = resp.headers.get("content-length")
                if length and length.isdigit() and int(length) != received:
                    raise DownloadError(f"Download cut short ({received} of {length} bytes)")
                return received
    raise DownloadError("Too many redirects")


# ---------------------------------------------------------------- finish (duration, AAC, faststart)

def moov_after_mdat(path: Path) -> bool:
    """True when the MP4 index (moov) comes after the media (mdat): the file then cannot play while loading."""
    try:
        with path.open("rb") as f:
            size_total = path.stat().st_size
            pos = 0
            while pos + 8 <= size_total:
                f.seek(pos)
                header = f.read(16)
                size = int.from_bytes(header[:4], "big")
                kind = header[4:8]
                if size == 1:
                    size = int.from_bytes(header[8:16], "big")
                elif size == 0:
                    size = size_total - pos
                if kind == b"moov":
                    return False
                if kind == b"mdat":
                    return True
                if size < 8:
                    return False
                pos += size
    except OSError:
        return False
    return False


async def _run(*args: str, timeout: float = 600) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return -1, "", "timeout"
    return proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")


async def probe(path: Path) -> dict:
    code, out, err = await _run(settings.FFPROBE_BIN, "-v", "error", "-show_entries",
                                "format=duration:stream=codec_type,codec_name", "-of", "json", str(path), timeout=60)
    if code != 0:
        raise DownloadError(f"Not a readable video file ({err.strip()[:120] or code})", retryable=False)
    try:
        return json.loads(out or "{}")
    except ValueError:
        return {}


MP4_LIKE = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime"}


async def finish(path: Path) -> tuple[Path, float | None, str]:
    """(stored path, duration, content type). Rewrites the file only when needed: another container (MKV, AVI, TS...)
    becomes MP4 (video copied, never re-encoded) so every browser plays it; audio -> AAC; index to the front."""
    info = await probe(path)
    streams = info.get("streams") or []
    if not any(s.get("codec_type") == "video" for s in streams):
        raise DownloadError("The file has no video", retryable=False)
    audio = next((s.get("codec_name") for s in streams if s.get("codec_type") == "audio"), None)
    audio_args = ["-c:a", "copy"] if audio in (None, "aac") else ["-c:a", "aac", "-b:a", "128k"]
    mp4 = path.suffix.lower() in MP4_LIKE
    rewrite = None
    if not mp4:  # first video + first audio only: subtitle / data tracks would stop the MP4 muxer
        rewrite = ["-map", "0:v:0", "-map", "0:a:0?", "-c:v", "copy", *audio_args]
    elif audio and audio != "aac":
        rewrite = ["-c:v", "copy", *audio_args]
    elif moov_after_mdat(path):
        rewrite = ["-c", "copy"]
    if rewrite:
        target = path if mp4 else path.with_suffix(".mp4")
        tmp = path.with_name(path.stem + ".tmp.mp4")
        code, _, err = await _run(settings.FFMPEG_BIN, "-hide_banner", "-loglevel", "error", "-y", "-i", str(path),
                                  *rewrite, "-movflags", "+faststart", str(tmp), timeout=3600)
        if code == 0 and tmp.exists() and tmp.stat().st_size > 0:
            tmp.replace(target)
            if target != path:
                path.unlink(missing_ok=True)
                path = target
        else:
            tmp.unlink(missing_ok=True)
            logger.warning("External video %s: rewrite failed, kept as received: %s", path.name, err.strip()[:200])
    duration = info.get("format", {}).get("duration")
    try:
        seconds = float(duration) if duration else None
    except ValueError:
        seconds = None
    if rewrite:
        try:
            seconds = float((await probe(path)).get("format", {}).get("duration") or seconds or 0) or seconds
        except DownloadError:
            pass
    content_type = MP4_LIKE.get(path.suffix.lower(), "video/x-matroska" if path.suffix.lower() == ".mkv"
                                else "application/octet-stream")
    return path, seconds, content_type


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


# ---------------------------------------------------------------- loops

async def download_tick() -> None:
    if not settings.EXTVIDEO_ENABLED or runtime.node_id is None or state.busy:
        return
    try:
        job = await central.extvideo_claim(runtime.node_id, free_bytes())
    except CentralError as exc:
        logger.debug("Cannot claim external video work: %s", exc)
        return
    if not job:
        return
    state.busy, state.current = True, job["id"]
    try:
        await process(job)
    finally:
        state.busy, state.current = False, None


async def process(job: dict) -> None:
    item_id = job["id"]
    if not ID_RE.match(item_id):
        logger.error("Central sent a bad external video id %r", item_id)
        return
    tmp_dir = root() / "_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    part = tmp_dir / f"{item_id}.part"
    created = str(job.get("created_date") or time.strftime("%Y-%m-%d"))
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", created):  # P8 / assessment L4: never a path from the job
        logger.error("Central sent a bad external video date %r for %s", created, item_id)
        return
    final_dir = root() / created / item_id
    final = final_dir / safe_name(job.get("filename") or "video.mp4")
    try:
        need = int(job.get("size_expected") or 0)
        free = free_bytes()
        if free is not None and need and need > free:
            raise DownloadError("Not enough free disk space on the storing node")
        logger.info("External video %s: downloading try %s of %s", item_id, job.get("attempt"), job.get("max_attempts"))
        received = await _download(job, part)
        if need and received != need:
            raise DownloadError(f"Size mismatch ({received} of {need} bytes)")
        if received == 0:
            raise DownloadError("ENS sent an empty file")
        final_dir.mkdir(parents=True, exist_ok=True)
        part.replace(final)
        final, duration, content_type = await finish(final)
        size = final.stat().st_size
        digest = await asyncio.to_thread(_sha256, final)
        relpath = final.relative_to(root()).as_posix()
        try:
            await central.extvideo_complete(item_id, runtime.node_id, relpath=relpath, size_bytes=size, sha256=digest,
                                            duration_seconds=duration, content_type=content_type)
        except CentralError as exc:
            if exc.status_code in (404, 409):  # deleted meanwhile: do not keep an orphan
                raise Dropped() from exc
            raise
        logger.info("External video %s stored (%s bytes, %.1f s)", item_id, size, duration or 0)
    except Dropped:
        logger.info("External video %s dropped: central no longer wants it", item_id)
        part.unlink(missing_ok=True)
        shutil.rmtree(final_dir, ignore_errors=True)
    except CentralError as exc:
        logger.warning("External video %s: lost central contact (%s); the lease will hand it out again", item_id, exc)
        part.unlink(missing_ok=True)
        shutil.rmtree(final_dir, ignore_errors=True)
    except (DownloadError, httpx.HTTPError, OSError) as exc:
        message = str(exc) if isinstance(exc, DownloadError) else _http_reason(exc)
        retryable = exc.retryable if isinstance(exc, DownloadError) else True
        logger.warning("External video %s failed: %s", item_id, message)
        part.unlink(missing_ok=True)
        shutil.rmtree(final_dir, ignore_errors=True)
        try:
            await central.extvideo_fail(item_id, runtime.node_id, message, retryable)
        except CentralError:
            pass


def _http_reason(exc: Exception) -> str:
    if isinstance(exc, httpx.ConnectTimeout):
        return "Could not connect to ENS (timeout)"
    if isinstance(exc, httpx.ReadTimeout):
        return "ENS stopped sending data (timeout)"
    if isinstance(exc, httpx.ConnectError):
        return "Could not connect to ENS"
    if isinstance(exc, httpx.HTTPError):
        return "Download interrupted"
    return "Could not write the file on the storing node"


async def cleanup_tick() -> None:
    if runtime.node_id is None or (not settings.EXTVIDEO_ENABLED and not root().exists()):
        return
    try:
        rows = await central.extvideo_deletions(runtime.node_id)
    except CentralError as exc:
        logger.debug("Cannot fetch external video deletions: %s", exc)
        rows = []
    for row in rows:
        item_id = str(row.get("id", ""))
        if not ID_RE.match(item_id):
            continue
        path = find_file(item_id)
        if path is not None and path.parent.name == item_id and root() in path.parents:
            shutil.rmtree(path.parent, ignore_errors=True)
            parent = path.parent.parent
            try:
                if parent != root() and not any(parent.iterdir()):
                    parent.rmdir()
            except OSError:
                pass
        try:
            await central.extvideo_deleted(item_id, runtime.node_id)
        except CentralError:
            continue
        logger.info("External video %s removed", item_id)
    tmp_dir = root() / "_tmp"
    if tmp_dir.exists():
        cutoff = time.time() - TMP_MAX_AGE_SECONDS
        for path in tmp_dir.iterdir():
            try:
                if path.is_file() and path.stat().st_mtime < cutoff and path.stem != state.current:
                    path.unlink()
            except OSError:
                continue
