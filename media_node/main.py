"""Shah-NVR Media Node (recorder + streamer).

Runs MediaMTX as a child process, pulls & records the cameras assigned by the central
manager, indexes finished chunks, reports them to central, and serves recorded video.

Run:  py main.py
Docs: http://localhost:7100/docs
"""

import asyncio
import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from tortoise.contrib.fastapi import RegisterTortoise

from app.mediamtx.services import reconcile_tick, supervisor
from app.mediamtx.utils import mtx
from app.mediaauth.router import router as mediaauth_router
from app.mediaauth.service import prune as _media_prune
from app.node.router import ping_router, router as node_router
from app.nodeauth import service as nodeauth
from fastapi.responses import JSONResponse
from utilities.common import OutsideRoot
from utilities.text_guard import refuse_bad_text
from app.node.services import check_public_host, heartbeat_tick, load_local_state, register, stream_status_tick
from app.node.utils import central
from app.onvif.event_watch import events_supervisor_tick, stop_all as stop_camera_events
from app.onvif.health import onvif_tick
from app.onvif.router import router as onvif_router
from app.onvif.ptz_router import router as ptz_router
from app.onvif_server.router import router as onvif_server_router
from app.onvif_server.service import onvif_server
from app.recordings.router import router as recordings_router
from app.recordings.services import deletion_tick, scan_tick, upload_tick
from app.recordings.backfill import backfill_tick
from app.events.router import router as events_router
from app.events.services import event_tick
from app.exports.router import router as exports_router
from app.exports.assemble import package_tick
from app.exports.service import export_cleanup_tick, export_tick
from app.extvideo.router import router as extvideo_router
from app.field.router import router as field_router
from app.extvideo.service import cleanup_tick as extvideo_cleanup_tick
from app.extvideo.service import download_tick as extvideo_download_tick
from app.storage.services import storage, storage_tick
from database.config import TORTOISE_ORM
from database.migrate import migrate
from settings.settings import settings
from utilities.common import run_periodic
from utilities.logbuffer import log_buffer
from utilities.version import BUILD, log_version

LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
logging.basicConfig(level=settings.LOG_LEVEL, format=LOG_FORMAT)
log_buffer.setFormatter(logging.Formatter(LOG_FORMAT))
logging.getLogger().addHandler(log_buffer)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("node")


async def media_sticky_prune() -> None:
    _media_prune()


@asynccontextmanager
async def lifespan(app: FastAPI):
    log_version(logger, "Media node")
    # Local SQLite state; tables are created automatically.
    async with RegisterTortoise(app, config=TORTOISE_ORM, generate_schemas=True):
        await migrate()  # bring an older local database up to date
        logger.info("Clients reach this node at %s (PUBLIC_HOST=%s)", settings.public_host, settings.PUBLIC_HOST)
        if settings.MEDIA_AUTH and len(settings.MEDIA_TOKEN_SECRET) < 32:
            raise RuntimeError("MEDIA_AUTH=true needs MEDIA_TOKEN_SECRET (at least 32 characters, the same as central's)")
        logger.info("Signed media links: %s", "REQUIRED (MEDIA_AUTH on)" if settings.MEDIA_AUTH else "not checked")
        nodeauth.check_settings()
        logger.info("Node authentication: NODE_AUTH=%s", nodeauth.mode())
        await load_local_state()
        await storage.load()
        await storage.refresh()  # pick the recording target before MediaMTX gets its first paths
        await supervisor.start()
        await register()
        await onvif_server.apply()

        tasks = [
            asyncio.create_task(run_periodic(name, interval, func))
            for name, interval, func in (
                ("heartbeat", settings.HEARTBEAT_INTERVAL_SECONDS, heartbeat_tick),
                ("reconcile", settings.RECONCILE_INTERVAL_SECONDS, reconcile_tick),
                ("scanner", settings.SCAN_INTERVAL_SECONDS, scan_tick),
                ("uploader", settings.UPLOAD_INTERVAL_SECONDS, upload_tick),
                ("stream-status", settings.STATUS_INTERVAL_SECONDS, stream_status_tick),
                ("events", settings.EVENT_INTERVAL_SECONDS, event_tick),
                ("deletion", settings.DELETION_INTERVAL_SECONDS, deletion_tick),
                ("storage", settings.STORAGE_CHECK_INTERVAL_SECONDS, storage_tick),
                ("address", settings.ADDRESS_CHECK_INTERVAL_SECONDS, check_public_host),
                ("onvif-health", settings.ONVIF_CHECK_INTERVAL_SECONDS, onvif_tick),
                ("onvif-events", settings.RECONCILE_INTERVAL_SECONDS, events_supervisor_tick),
                ("backfill", settings.BACKFILL_INTERVAL_SECONDS, backfill_tick),
                ("exports", settings.EXPORT_INTERVAL_SECONDS, export_tick),
                ("export-cleanup", 3600, export_cleanup_tick),
                ("export-packages", 10, package_tick),  # evidence packages: build the ZIP (E1)
                ("media-sticky", 10, media_sticky_prune),
                ("extvideo-download", settings.EXTVIDEO_INTERVAL_SECONDS, extvideo_download_tick),
                ("extvideo-cleanup", 600, extvideo_cleanup_tick),
            )
        ]
        logger.info("Media node '%s' started; API %s", settings.NODE_NAME, settings.api_url)
        try:
            yield
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await stop_camera_events()
            await onvif_server.stop()
            await supervisor.stop()
            await mtx.close()
            await central.close()


app = FastAPI(title=f"Shah-NVR Media Node ({settings.NODE_NAME})", version=BUILD.version, lifespan=lifespan,
              dependencies=[Depends(refuse_bad_text)],  # F-045: bad text refused before any route
              **({} if settings.DOCS_ENABLED else {"docs_url": None, "redoc_url": None, "openapi_url": None}))


@app.exception_handler(OutsideRoot)
async def _outside_root(request, exc):  # SECURITY_HARDENING_PLAN P8: a bad stored path is "not found", never served
    logger.error("Refused %s: %s", request.url.path, exc)
    return JSONResponse({"detail": "Not found"}, status_code=404)
class NodeCORSMiddleware(CORSMiddleware):
    """CORS_ORIGINS, decided per request (nodeauth.cors_allows): "*" counts only on an open (dev) node, and the node
    becomes secured when central hands it a key after start. Built without "*" so Starlette always asks."""

    def is_allowed_origin(self, origin: str) -> bool:
        return nodeauth.cors_allows(origin)


app.add_middleware(NodeCORSMiddleware, allow_origins=["runtime"], allow_methods=["GET"], allow_headers=["*"])
app.include_router(ping_router)
app.include_router(node_router)
app.include_router(mediaauth_router)
app.include_router(recordings_router)
app.include_router(onvif_router)
app.include_router(ptz_router)
app.include_router(onvif_server_router)
app.include_router(exports_router)
app.include_router(extvideo_router)
app.include_router(field_router)
app.include_router(events_router)


@app.get("/", tags=["System"])
async def root():
    return {"service": "Shah-NVR Media Node", "node": settings.NODE_NAME, "docs": "/docs"}


if __name__ == "__main__":
    uvicorn.run(app, host=settings.HOST, port=settings.PORT, log_level=settings.LOG_LEVEL.lower())
