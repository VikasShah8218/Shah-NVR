"""Downloads to the user's Downloads folder: recorded chunks (MP4) and external video files, with toasts for the result."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime
from email.message import Message
from pathlib import Path

import httpx
from PySide6.QtCore import QStandardPaths

from app.core import media_links
from app.core.api import node as node_api
from app.core.api.errors import ApiError, raise_for_response
from app.core.tasks import run_task
from app.core.toasts import ToastBus
from settings.settings import settings

_UNSAFE = re.compile(r'[<>:"/\|?*\x00-\x1f]+')


def downloads_folder() -> Path:
    return Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation))


def free_name(folder: Path, name: str) -> Path:
    """`folder/name`, or `name (2).ext`, `(3)`... when it exists: a download never overwrites a file."""
    target = folder / name
    stem, suffix, n = target.stem, target.suffix, 2
    while target.exists():
        target = folder / f"{stem} ({n}){suffix}"
        n += 1
    return target


def safe_name(name: str, fallback: str = "file") -> str:
    """A Windows-safe file name: no path parts, no reserved characters, no trailing dots / spaces."""
    name = _UNSAFE.sub("_", (name or "").replace("\\", "/").rsplit("/", 1)[-1]).strip(" .")
    return name[:180] or fallback


def disposition_name(header: str | None) -> str:
    """The file name of a Content-Disposition header ("" when there is none). Handles filename*=UTF-8''…."""
    if not header:
        return ""
    msg = Message()
    msg["content-disposition"] = header
    return msg.get_filename() or ""


def download_to(url: str, folder: Path, name_for: Callable[[str], str],
                on_progress: Callable[[int, int], None] | None = None) -> Path:
    """Stream `url` into `folder`. `name_for(server file name)` picks the name; written to `<name>.part` first and
    renamed only when complete, so a cut download never leaves a broken file. Returns the saved path."""
    part: Path | None = None
    try:
        with httpx.stream("GET", url, timeout=settings.HTTP_TIMEOUT_SECONDS * 60, follow_redirects=True) as response:
            if response.status_code >= 400:
                response.read()  # load the error body so its message can be shown
                raise_for_response(response)
            target = free_name(folder, name_for(disposition_name(response.headers.get("content-disposition"))))
            part = target.with_name(target.name + ".part")
            total = int(response.headers.get("content-length") or 0)
            done = 0
            with open(part, "wb") as f:
                for chunk in response.iter_bytes(256 * 1024):
                    f.write(chunk)
                    done += len(chunk)
                    if on_progress:
                        on_progress(done, total)
        if total and done != total:
            raise ApiError(0, f"Download cut short ({done} of {total} bytes)")
        target = free_name(folder, target.name)  # something may have taken the name meanwhile
        part.replace(target)
        return target
    except httpx.HTTPError as exc:
        raise ApiError(0, f"Download failed: {exc}") from exc
    finally:
        if part is not None and part.exists():
            part.unlink(missing_ok=True)


def download_chunk(toasts: ToastBus, api_url: str, segment_id: str, camera_id: int, profile: str, start: datetime,
                   media_token=None) -> None:
    """`media_token`: callable returning the signed media token (server MEDIA_AUTH) or None; runs in the worker."""
    target = downloads_folder() / f"cam{camera_id}_{profile}_{start:%Y%m%d_%H%M%S}.mp4"
    url = node_api.media_file_url(api_url, segment_id)
    toasts.info(f"Downloading {target.name}…")
    run_task(lambda: node_api.download(media_links.with_token(url, media_token() if media_token else None), target),
             lambda path: toasts.success(f"Saved {path}"),
             lambda exc: toasts.error(str(exc)))
