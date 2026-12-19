"""Version of the running central manager (docs/VERSIONING_PLAN.md V1), for Settings -> About."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter
from pydantic import BaseModel, Field

from utilities.version import BUILD

router = APIRouter(prefix="/api/v1/version", tags=["System"])
STARTED_AT = datetime.now(timezone.utc)


class VersionOut(BaseModel):
    version: str = Field(description="MAJOR.MINOR.PATCH, the same for every part of the product")
    commit: str | None = Field(None, description="first 7 characters; None when it cannot be found")
    built_at: str | None = Field(None, description="release bundles only")
    started_at: datetime


@router.get("", response_model=VersionOut, summary="Version and commit of the running central manager")
async def get_version():
    return VersionOut(version=BUILD.version, commit=BUILD.commit, built_at=BUILD.built_at, started_at=STARTED_AT)
