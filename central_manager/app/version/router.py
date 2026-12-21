"""Version of the running central manager (docs/VERSIONING_PLAN.md V1), for Settings -> About, and the oldest node and
desktop versions it works with (V2, docs/V2_COMPAT_PLAN.md)."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app.version import compat
from utilities.version import BUILD

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/version", tags=["System"])
STARTED_AT = datetime.now(timezone.utc)
CLIENT_HEADER = "X-Client-Version"  # sent by the desktop app: "1.0.0+61c3017"
_warned: set[str] = set()


class VersionOut(BaseModel):
    version: str = Field(description="MAJOR.MINOR.PATCH, the same for every part of the product")
    commit: str | None = Field(None, description="first 7 characters; None when it cannot be found")
    built_at: str | None = Field(None, description="release bundles only")
    started_at: datetime
    min_node: str = Field(compat.MIN_NODE, description="oldest media node version this server works with")
    min_desktop: str = Field(compat.MIN_DESKTOP, description="oldest desktop app version this server works with")


@router.get("", response_model=VersionOut, summary="Version and commit of the running central manager")
async def get_version(request: Request):
    client = (request.headers.get(CLIENT_HEADER) or "")[:64]
    if client and client not in _warned and len(_warned) < 50:  # bounded: the header comes from the caller
        status, note = compat.desktop_status(client)
        if status != compat.VersionStatus.OK:
            _warned.add(client)  # once per version, not on every call
            logger.warning("Desktop app %r: %s", client, note)
    return VersionOut(version=BUILD.version, commit=BUILD.commit, built_at=BUILD.built_at, started_at=STARTED_AT)
