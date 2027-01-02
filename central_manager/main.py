"""Shah-NVR Central Manager (control plane).

Run:  py main.py
Docs: http://localhost:8000/docs
"""

import asyncio
import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from tortoise.contrib.fastapi import RegisterTortoise

from app.access.router import router as access_router
from app.assignments.router import router as assignments_router
from app.assignments.services import scheduler_tick
from app.backfill.router import internal_router as backfill_internal_router
from app.backfill.router import router as backfill_router
from app.backfill.services import backfill_scheduler_tick
from app.bookmarks.router import router as bookmarks_router
from app.events.router import internal_router as events_internal_router
from app.events.router import router as events_router
from app.events.services import event_upkeep_tick
from app.cameras.router import router as cameras_router
from app.cluster.router import router as cluster_router
from app.audit.router import router as audit_router
from app.audit.services import prune_audit
from app.auth import web as web_login
from app.auth.deps import AuditMiddleware, guard
from app.auth.provider import check_provider_setting, create_provider, set_provider
from app.auth.router import router as auth_router
from app.groups.router import router as groups_router
from app.hierarchy.router import router as hierarchy_router
from app.map.router import router as map_router
from app.license import service as license_service
from app.license.router import router as license_router
from app.extapi import media as media_links
from app.nodeauth import service as node_auth
from app.extapi.admin_router import media_router as media_token_router
from app.extapi.admin_router import names_router as camera_names_router
from app.extapi.admin_router import router as api_clients_router
from app.extapi.router import router as ext_router
from app.extvideo.ens_router import router as ens_router
from app.extvideo.router import internal_router as extvideo_internal_router
from app.extvideo.router import router as extvideo_router
from app.extvideo.services import retention_tick as extvideo_retention_tick
from app.field.hooks import hook_tick as field_hook_tick
from app.field.router import client_router as field_client_router
from app.field.router import internal_router as field_internal_router
from app.field.router import router as field_router
from app.field.services import sweep_tick as field_sweep_tick
from app.runtime import service as runtime_settings
from app.runtime.router import router as runtime_router
from app.satark.router import router as satark_router
from app.schedules.router import router as schedules_router
from app.version.router import router as version_router
from app.webapp.services import WebAppMiddleware
from app.webapp.services import describe as describe_web_app
from app.nodes.router import internal_router as nodes_internal_router
from app.nodes.router import router as nodes_router
from app.nodes.services import node_health_tick
from app.eventstream import bus as event_bus
from app.eventstream.router import router as eventstream_router
from app.onvif.router import router as onvif_router
from app.onvif.encoder_router import router as encoder_router
from app.onvif.ptz_router import router as ptz_router
from app.playback.router import router as playback_router
from app.exports.package_router import internal_router as export_packages_internal_router
from app.exports.package_router import router as export_packages_router
from app.exports.router import internal_router as exports_internal_router
from app.exports.router import router as exports_router
from app.recordings.router import internal_router as recordings_internal_router
from app.recordings.router import router as recordings_router
from app.recordings.services import retention_tick
from database.config import TORTOISE_ORM
from settings.settings import settings
from utilities.text_guard import refuse_bad_text
from utilities.common import run_periodic
from utilities.version import BUILD, log_version

logging.basicConfig(
    level=settings.LOG_LEVEL,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)
logger = logging.getLogger("central")


def _security_warnings() -> None:
    """Loud start-up lines for settings that weaken a secured site (docs/SECURITY_HARDENING_PLAN.md)."""
    if not settings.AUTH_ENABLED:
        return
    if "*" in [o.strip() for o in settings.CORS_ORIGINS.split(",")]:
        logger.error("SECURITY: CORS_ORIGINS=* is ignored while AUTH_ENABLED is on; list the web origins instead "
                     "(e.g. http://<server>:5180) or add them on Settings -> Integrations")
    if settings.AUTH_ADMIN_BY_ROLE_NAME:
        logger.warning("SECURITY: AUTH_ADMIN_BY_ROLE_NAME=true: any role named 'Admin' is a Shah-NVR admin")
    if settings.DOCS_ENABLED:
        logger.warning("SECURITY: /docs and /openapi.json are open (DOCS_ENABLED=true); switch off in production")
    try:
        empty = settings.SATARK_AUTH_MODE == "lan" and not runtime_settings.satark_allowed()
    except Exception:  # noqa: BLE001 - only a warning
        empty = False
    if empty:
        logger.warning("Satark LAN mode has no allowed IPs (SATARK_ALLOWED_IPS): Satark calls are refused")


@asynccontextmanager
async def lifespan(app: FastAPI):
    log_version(logger, "Central manager")
    async with RegisterTortoise(app, config=TORTOISE_ORM, generate_schemas=settings.db_url.startswith("sqlite")):
        await license_service.startup()  # docs/LICENSING_PLAN.md: trial / key / legacy grace, before any job runs
        tasks = [
            asyncio.create_task(run_periodic("node-health", settings.HEALTH_INTERVAL_SECONDS, node_health_tick)),
            asyncio.create_task(run_periodic("scheduler", settings.SCHEDULER_INTERVAL_SECONDS, scheduler_tick)),
            asyncio.create_task(run_periodic("retention", settings.RETENTION_INTERVAL_SECONDS, retention_tick)),
            asyncio.create_task(run_periodic("backfill", settings.BACKFILL_SCHEDULER_INTERVAL_SECONDS,
                                             backfill_scheduler_tick)),
            asyncio.create_task(run_periodic("audit-retention", 86400, prune_audit)),
            asyncio.create_task(run_periodic("event-upkeep", 60, event_upkeep_tick)),
            asyncio.create_task(run_periodic("extvideo-retention", 600, extvideo_retention_tick)),
            asyncio.create_task(run_periodic("field-sweep", 5, field_sweep_tick)),
            asyncio.create_task(run_periodic("field-hooks", 5, field_hook_tick)),
            asyncio.create_task(run_periodic("runtime-settings", 30, runtime_settings.refresh_tick)),
            asyncio.create_task(run_periodic("event-log-prune", 600, event_bus.prune_tick)),
            asyncio.create_task(run_periodic("license-clock", 600, license_service.clock_tick)),
        ]
        await event_bus.start()  # real-time events for API clients (42_EXTERNAL_EVENTS_SSE_PLAN.md)
        await runtime_settings.refresh_tick()  # UI part of the integration settings (60_RUNTIME_SETTINGS_PLAN.md)
        check_provider_setting()
        web_login.check_settings()
        media_links.check_settings()
        node_auth.check_settings()
        logger.info("Node authentication: NODE_AUTH=%s", node_auth.mode())
        logger.info(describe_web_app())
        _security_warnings()
        auth_provider = None
        if settings.AUTH_ENABLED:  # docs/AUTH_V2_PLAN.md: legacy (old server) or oidc (new server, auth_sdk)
            auth_provider = create_provider()
            await auth_provider.start()
            set_provider(auth_provider)
        _mount_web_login(app, getattr(auth_provider, "web", None))
        logger.info("%s started (auth %s)", settings.APP_NAME,
                    f"ON, {settings.AUTH_PROVIDER} provider, app {settings.AUTH_APP_KEY}" if settings.AUTH_ENABLED
                    else "OFF: open API")
        try:
            yield
        finally:
            for t in tasks:
                t.cancel()
            await event_bus.stop()
            await asyncio.gather(*tasks, return_exceptions=True)
            if auth_provider is not None:
                set_provider(None)
                await auth_provider.stop()


def _mount_web_login(app: FastAPI, login) -> None:
    """Server-side web sign-in (AUTH_WEB_LOGIN=server): auth_sdk's /login /callback /logout /me for this run,
    served under /api/v1/auth/web by the mount below (the SDK checks its own cookie and CSRF header)."""
    web_login.set_sdk_app(login)
    if login is not None:
        logger.info("Web sign-in: server-side (cookie), callback %s", settings.AUTH_WEB_REDIRECT_URI)


# Every API route goes through the guard (app/auth/deps.py): permission rule, caller, camera scope, audit mark.
app = FastAPI(title=settings.APP_NAME, version=BUILD.version, lifespan=lifespan,
              dependencies=[Depends(guard), Depends(refuse_bad_text)],  # F-045: bad text refused before any route
              swagger_ui_parameters={"persistAuthorization": True},  # /docs keeps the pasted token across reloads
              **({} if settings.DOCS_ENABLED else {"docs_url": None, "redoc_url": None, "openapi_url": None}))
app.add_middleware(AuditMiddleware)


def _openapi_with_auth() -> dict:
    """Swagger /docs "Authorize" button: paste a user token (Bearer) or an API client key (X-API-Key); Swagger then
    sends it on every "Try it out". The guard still decides per route (app/auth/policy.py); nothing is opened."""
    if app.openapi_schema:
        return app.openapi_schema
    from fastapi.openapi.utils import get_openapi

    schema = get_openapi(title=app.title, version=app.version, routes=app.routes)
    schema.setdefault("components", {})["securitySchemes"] = {
        "BearerAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT",
                       "description": "Access token of a signed-in user (AUTH_ENABLED=true)."},
        "ApiKey": {"type": "apiKey", "in": "header", "name": "X-API-Key",
                   "description": "Key of an API client (external API, /api/ext/v1/...)."},
    }
    schema["security"] = [{"BearerAuth": []}, {"ApiKey": []}]  # either one
    app.openapi_schema = schema
    return schema


app.openapi = _openapi_with_auth  # type: ignore[method-assign]


class RuntimeCORSMiddleware(CORSMiddleware):
    """CORS_ORIGINS from .env plus the origins added on Settings → Integrations, read per request (no restart).
    Built without "*" so Starlette always asks is_allowed_origin; .env "*" still allows every origin (echoed)."""

    def is_allowed_origin(self, origin: str) -> bool:
        return runtime_settings.cors_allows(origin)


app.add_middleware(
    RuntimeCORSMiddleware,
    allow_origins=["runtime"],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Auth-Error"],
    # server-side web sign-in: the web app (another port) sends the session cookie (fetch credentials: include)
    allow_credentials=web_login.enabled(),
)
# Added last = outermost: the web app's page files (GET/HEAD outside /api, /docs ...) are answered before CORS, audit
# and the guard; every other request passes through untouched (app/webapp/services.py)
app.add_middleware(WebAppMiddleware, routes_of=app)

for r in (
    auth_router,
    license_router,
    version_router,
    access_router,
    audit_router,
    cameras_router,
    groups_router,
    hierarchy_router,
    map_router,
    api_clients_router,
    camera_names_router,
    media_token_router,
    ext_router,
    eventstream_router,
    extvideo_router,
    ens_router,
    field_router,
    field_client_router,
    field_internal_router,
    satark_router,
    runtime_router,
    schedules_router,
    recordings_router,
    playback_router,
    bookmarks_router,
    events_router,
    nodes_router,
    assignments_router,
    cluster_router,
    onvif_router,
    encoder_router,
    ptz_router,
    backfill_router,
    exports_router,
    export_packages_router,
    nodes_internal_router,
    recordings_internal_router,
    backfill_internal_router,
    exports_internal_router,
    export_packages_internal_router,
    extvideo_internal_router,
    events_internal_router,
):
    app.include_router(r)
# /api/v1/auth/web/{login,callback,logout,me}: auth_sdk WebLogin of the running provider (/start and /done are
# ordinary routes in app/auth/router.py, matched first)
app.mount(web_login.PREFIX, web_login.SdkMount())


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    """External API errors use {"error": {code, message, details}} (40_EXTERNAL_STREAM_API_PLAN.md §4.0);
    everything else keeps FastAPI's {"detail": ...}."""
    if request.url.path.startswith("/api/ext/"):
        detail = exc.detail
        if not (isinstance(detail, dict) and "code" in detail):
            code = {401: "unauthorized", 403: "forbidden", 404: "not_found", 409: "conflict", 422: "bad_request",
                    429: "rate_limited"}.get(exc.status_code, "error")
            if isinstance(detail, dict):
                detail = {"code": detail.get("code", code), "message": str(detail.get("message", "")), "details": {}}
            else:
                detail = {"code": code, "message": str(detail), "details": {}}
        return JSONResponse({"error": detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))
    return await http_exception_handler(request, exc)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    if request.url.path.startswith("/api/ext/"):
        return JSONResponse({"error": {"code": "bad_request", "message": "Invalid request",
                                       "details": {"errors": jsonable_encoder(exc.errors())}}}, status_code=400)
    return await request_validation_exception_handler(request, exc)


@app.get("/", tags=["System"])
async def root():
    return {"service": settings.APP_NAME, "docs": "/docs"}


if __name__ == "__main__":
    uvicorn.run(app, host=settings.HOST, port=settings.PORT, log_level=settings.LOG_LEVEL.lower())
