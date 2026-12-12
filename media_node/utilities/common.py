import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone

logger = logging.getLogger("node")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def run_periodic(name: str, interval: float, func: Callable[[], Awaitable[None]]) -> None:
    """Run `func` forever every `interval` seconds; errors are logged, never fatal."""
    logger.info("Background loop '%s' started (every %ss)", name, interval)
    while True:
        try:
            await func()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Background loop '%s' failed", name)
        await asyncio.sleep(interval)


class OutsideRoot(ValueError):
    """A stored relative path that points outside its storage root (SECURITY_HARDENING_PLAN P8)."""


def inside(root, rel: str):
    """root / rel, refused when rel is absolute or climbs out with "..": every read / serve / write path uses it."""
    import os
    from pathlib import Path

    base = os.path.normpath(os.path.abspath(str(root)))
    full = os.path.normpath(os.path.join(base, str(rel)))
    if os.path.isabs(str(rel)) or Path(str(rel)).drive or os.path.commonpath([base, full]) != base or full == base:
        raise OutsideRoot(f"path {rel!r} is outside {base}")
    return Path(root) / rel
