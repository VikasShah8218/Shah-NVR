"""License page API (docs/LICENSING_PLAN.md L3): see the license, install a key, remove it."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.audit.services import record
from app.auth.deps import client_ip
from app.auth.principal import current
from app.license import codec, features as F, machine, service
from app.nodes.models import MediaNode

router = APIRouter(prefix="/api/v1/license", tags=["license"])


class FeatureOut(BaseModel):
    key: str
    label: str
    enabled: bool


class LicenseOut(BaseModel):
    state: str = Field(description="trial | active | expiring | grace | restricted | tampered")
    source: str = Field(description="trial | key | legacy | none")
    tier: str
    days_left: int | None = Field(None, description="None = never expires")
    expires_at: datetime | None = None
    serial: int | None = None
    machine_bound: bool
    machine_code: str = Field(description="this server's code, sent when ordering a machine-bound key")
    cameras_max: int
    cameras_used: int
    nodes_max: int | None = Field(None, description="None = unlimited")
    nodes_used: int
    features: list[FeatureOut]
    message: str
    installed_at: datetime | None = None
    installed_by: str | None = None
    key_hint: str | None = Field(None, description="first and last group of the installed key, never the whole key")


class ActivateIn(BaseModel):
    key: str = Field(min_length=1, max_length=400)


async def license_out() -> LicenseOut:
    ent = service.entitlements()
    key = service.installed_key()
    info = service.installed_info()
    return LicenseOut(
        state=ent.state, source=ent.source, tier=ent.tier, days_left=ent.days_left, expires_at=ent.expires_at,
        serial=ent.serial, machine_bound=ent.bound, machine_code=machine.machine_code(),
        cameras_max=ent.cameras, cameras_used=await service.cameras_in_use(), nodes_max=ent.nodes,
        nodes_used=await MediaNode.all().count(),
        features=[FeatureOut(key=k, label=F.LABELS[k], enabled=ent.has(k)) for k in F.BITS],
        message=ent.message, installed_at=info["installed_at"] if key else None,
        installed_by=info["installed_by"] if key else None,
        key_hint=f"{key[:5]}…{key[-5:]}" if key else None)


def _admin() -> str:
    p = current()
    if not p.is_admin:
        raise HTTPException(403, "Only an administrator can change the license")
    return p.username or "admin"


@router.get("", response_model=LicenseOut, summary="This install's license: state, tier, limits, usage, features")
async def get_license():
    return await license_out()


@router.post("", response_model=LicenseOut, summary="Install a license key (applies at once, no restart)")
async def activate(body: ActivateIn, request: Request):
    who = _admin()
    try:
        ent = await service.activate(body.key, who)
    except codec.LicenseError as exc:
        await record(current(), "license.activate", method="POST", path=request.url.path, status="failed",
                     detail={"reason": exc.code}, ip=client_ip(request))
        raise HTTPException(400, {"code": exc.code, "message": exc.message}) from None
    await record(current(), "license.activate", method="POST", path=request.url.path,
                 detail={"serial": ent.serial, "tier": ent.tier, "state": ent.state}, ip=client_ip(request))
    return await license_out()


@router.delete("", response_model=LicenseOut, summary="Remove the installed key (back to trial or restricted)")
async def remove(request: Request):
    who = _admin()
    ent = await service.remove(who)
    await record(current(), "license.remove", method="DELETE", path=request.url.path,
                 detail={"state": ent.state}, ip=client_ip(request))
    return await license_out()
