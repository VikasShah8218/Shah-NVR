"""Settings → Integrations API (docs/ESSI-Service-doc/60_RUNTIME_SETTINGS_PLAN.md §7).

Reading needs one of the integration permissions; every change needs INTEGRATIONS_MANAGE (28) and is written to the
audit log with the old and new value (the guard's generic audit is off for these routes: plan R8).
"""

from __future__ import annotations

import httpx
from fastapi import APIRouter, HTTPException, Request

from app.audit.services import record
from app.auth.deps import client_ip
from app.auth.principal import current
from app.extvideo import ens_auth
from app.runtime import service as rt
from app.runtime.models import RuntimeSetting
from app.runtime.schemas import (
    CertParseIn, CertParseOut, CertView, RuntimeEntry, RuntimeOut, RuntimeStatus, RuntimeUpdate, TestOut,
)
from settings.settings import settings

router = APIRouter(prefix="/api/v1/settings/runtime", tags=["runtime-settings"])


def _entry(spec: rt.Spec) -> RuntimeEntry:
    ok, reason = rt.editable(spec)
    m = rt.meta(spec.key)
    e = RuntimeEntry(key=spec.key, kind=spec.kind, group=spec.group, label=spec.label, help=spec.help, item=spec.item,
                     lo=spec.lo, hi=spec.hi, choices=list(spec.choices), editable=ok, reason=reason,
                     updated_by=m.get("updated_by"), updated_at=m.get("updated_at"))
    ui = rt.ui_value(spec.key)
    if spec.kind == "list":
        e.env, e.ui, e.effective = rt.env_list(spec.key), ui or [], rt.effective_list(spec.key)
        e.source = "merged" if e.env and e.ui else ("ui" if e.ui else "env")
    elif spec.kind == "certs":
        e.ui = len(ui or [])
        e.effective = e.ui
        e.source = "ui" if ui else "default"
        e.ui_pems = [pem for pem in (ui or []) if rt.parse_certs_lenient(pem)]
        e.certs = [CertView(**rt.parse_certs_lenient(pem)[0].view()) for pem in e.ui_pems]
    elif spec.kind == "switch":
        e.env, e.ui, e.effective = bool(getattr(settings, spec.key)), ui or "on", rt.on(spec.key)
        e.source = "ui" if ui == "paused" else "env"
    else:
        e.env = getattr(settings, spec.key) if rt.env_sets(spec.key) else None
        e.ui, e.effective = ui, rt.value(spec.key)
        e.source = "env" if rt.env_sets(spec.key) else ("ui" if ui not in (None, "") else "default")
    return e


def _status() -> RuntimeStatus:
    last = max(((k, m) for k, m in ((k, rt.meta(k)) for k in rt.BY_KEY) if m.get("updated_at")),
               key=lambda km: km[1]["updated_at"], default=(None, {}))
    return RuntimeStatus(
        ens_key_set=bool(ens_auth.secrets()), ens_key_fingerprint=ens_auth.fingerprint(),
        satark_auth_mode=settings.SATARK_AUTH_MODE, satark_login_set=bool(settings.SATARK_PASSWORD_HASH),
        gis_key_set=bool(settings.GIS_API_KEY), va_account_set=bool(settings.VA_USERNAME and
                                                                   (settings.VA_PASSWORD or settings.VA_PASSWORD_FILE)),
        last_change_key=last[0], last_change_by=last[1].get("updated_by"), last_change_at=last[1].get("updated_at"))


def _spec(key: str) -> rt.Spec:
    spec = rt.BY_KEY.get(key)
    if spec is None:
        raise HTTPException(404, "Unknown setting")
    ok, reason = rt.editable(spec)
    if not ok:
        raise HTTPException(409, reason)
    return spec


def _audit_value(spec: rt.Spec, v):
    if spec.kind == "certs":  # fingerprints only, never the whole PEM
        return [c.fingerprint[:16] for pem in (v or []) for c in rt.parse_certs_lenient(pem)]
    return v


async def _save(request: Request, spec: rt.Spec, new) -> RuntimeEntry:
    who = current()
    old = rt.ui_value(spec.key)
    row = await RuntimeSetting.get_or_none(key=spec.key)
    if new is None:
        if row is not None:
            await row.delete()
    elif row is None:
        await RuntimeSetting.create(key=spec.key, value={"v": new}, version=1, updated_by=who.username[:128],
                                    updated_ip=client_ip(request))
    else:
        row.value, row.version = {"v": new}, row.version + 1
        row.updated_by, row.updated_ip = who.username[:128], client_ip(request)
        await row.save()
    await rt.reload()
    await record(who, "settings.runtime.update", method=request.method, path=request.url.path,
                 detail={"key": spec.key, "old": _audit_value(spec, old), "new": _audit_value(spec, new)},
                 ip=client_ip(request))
    return _entry(spec)


@router.get("", response_model=RuntimeOut, summary="Integration settings: .env part, UI part, effective value")
async def get_runtime():
    await rt.reload()
    lock = None if settings.RUNTIME_SETTINGS_EDIT else "RUNTIME_SETTINGS_EDIT=false in central .env"
    return RuntimeOut(edit_enabled=settings.RUNTIME_SETTINGS_EDIT, lock_reason=lock, version=rt.version(),
                      status=_status(), entries=[_entry(s) for s in rt.SPECS])


@router.put("/{key}", response_model=RuntimeEntry, summary="Set the UI part of one setting (added on top of .env)")
async def put_runtime(key: str, body: RuntimeUpdate, request: Request):
    spec = _spec(key)
    try:
        clean = rt.check(spec, body.value)
    except rt.SettingRejected as exc:
        raise HTTPException(422, str(exc)) from None
    if spec.kind in ("list", "certs") and not clean:
        clean = None
    if spec.kind == "switch" and clean == "on":
        clean = None
    if spec.kind == "value" and clean == "":
        clean = None
    return await _save(request, spec, clean)


@router.delete("/{key}", response_model=RuntimeEntry, summary="Remove the UI part (the .env part stays)")
async def delete_runtime(key: str, request: Request):
    return await _save(request, _spec(key), None)


@router.post("/certificates/parse", response_model=CertParseOut, summary="Read a PEM certificate without saving it")
async def parse_certificate(body: CertParseIn):
    try:
        return CertParseOut(certs=[c.view() for c in rt.parse_certs(body.pem)])
    except rt.SettingRejected as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/test/{service}", response_model=TestOut, summary="Connection test: gis | va (effective addresses)")
async def test_service(service: str):
    if service == "gis":
        base = rt.value("GIS_BASE_URL")
        if not base:
            return TestOut(ok=False, message="No GIS address set")
        try:
            rt.check_resolved(str(base))
        except rt.SettingRejected as exc:
            return TestOut(ok=False, message=f"Address refused: {exc}")
        try:
            async with httpx.AsyncClient(timeout=float(rt.value("GIS_TIMEOUT_SECONDS")), follow_redirects=False) as h:
                r = await h.get(f"{str(base).rstrip('/')}/api/v1/cameras",
                                headers={"X-API-Key": settings.GIS_API_KEY} if settings.GIS_API_KEY else {})
        except httpx.HTTPError as exc:
            return TestOut(ok=False, message=f"Not reachable ({type(exc).__name__})")
        return TestOut(ok=r.status_code < 500, message=f"GIS answered HTTP {r.status_code}")
    if service == "va":
        from app.field import hooks

        base = rt.value("VA_BASE_URL")
        if not base:
            return TestOut(ok=False, message="No Video Analytics address set")
        try:
            rt.check_resolved(str(base))
        except rt.SettingRejected as exc:
            return TestOut(ok=False, message=f"Address refused: {exc}")
        try:
            async with httpx.AsyncClient(timeout=settings.VA_TIMEOUT_SECONDS, follow_redirects=False) as h:
                if rt.value("VA_AUTH_URL") and settings.VA_USERNAME:
                    await hooks._va_login(h, force=True)
                    return TestOut(ok=True, message="Login worked")
                r = await h.get(str(base))
        except hooks.HookError as exc:
            return TestOut(ok=False, message=str(exc))
        except httpx.HTTPError as exc:
            return TestOut(ok=False, message=f"Not reachable ({type(exc).__name__})")
        return TestOut(ok=r.status_code < 500, message=f"VA answered HTTP {r.status_code} (no login configured)")
    raise HTTPException(404, "Unknown service")
