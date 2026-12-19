import asyncio
import logging
import shutil
from datetime import timedelta

from app.node import metrics
from app.node.models import KeyValue
from app.nodeauth import service as nodeauth
from app.node.utils import CentralError, central, runtime
from app.schedules.services import format_change, mode_now, next_change, recording_on
from settings.settings import settings
from utilities.common import utcnow
from utilities.version import BUILD

logger = logging.getLogger("node.agent")

KV_NODE_ID = "node_id"
KV_ASSIGNMENTS = "assignments"
KV_SITE_TIMEZONE = "site_timezone"


def desired_webrtc_hosts(data: dict) -> list[str]:
    """Sanitize central's browser-facing ICE hosts and always retain this node's LAN address."""
    supplied = [str(h).strip() for h in data.get("webrtc_additional_hosts", []) if str(h).strip()]
    return list(dict.fromkeys([settings.public_host, *supplied]))


def apply_runtime(data: object) -> None:
    """Runtime settings from central's UI (60_RUNTIME_SETTINGS_PLAN.md §4): today the extra ENS certificates.
    Older centrals send nothing; then the node keeps only its .env (EXTVIDEO_CA_FILE)."""
    if not isinstance(data, dict):
        return
    version = int(data.get("version") or 0)
    if version == runtime.runtime_version:
        return
    pems = [p for p in (data.get("extvideo_ca_pems") or []) if isinstance(p, str) and "BEGIN CERTIFICATE" in p]
    runtime.extvideo_ca_pems = pems[:10]
    runtime.runtime_version = version
    logger.info("Runtime settings v%s from central: %d extra ENS certificate(s)", version, len(runtime.extvideo_ca_pems))


async def load_local_state() -> None:
    """Restore node id and last known assignments, so recording continues if central is down."""
    runtime.node_id = await KeyValue.get_value(KV_NODE_ID)
    await nodeauth.load_key()
    cached = await KeyValue.get_value(KV_ASSIGNMENTS, {}) or {}
    runtime.assignments = {int(k): v for k, v in cached.items()}
    # stored as {"name": ...}: the JSON field does not take a bare string (bug found 2026-11-17: it was never saved,
    # so after a restart with central down schedules ran on UTC)
    saved_tz = await KeyValue.get_value(KV_SITE_TIMEZONE)
    runtime.site_timezone = (saved_tz.get("name") if isinstance(saved_tz, dict) else saved_tz) or "UTC"
    logger.info("Local state: node_id=%s, cached cameras=%s", runtime.node_id, len(runtime.assignments))


async def register() -> bool:
    payload = {
        "name": settings.NODE_NAME,
        "api_url": settings.api_url,
        "media_host": settings.public_host,
        "rtsp_port": settings.RTSP_PORT,
        "hls_port": settings.HLS_PORT,
        "webrtc_port": settings.WEBRTC_PORT,
        "capacity_cameras": settings.CAPACITY_CAMERAS,
        "version": BUILD.full,
        "mediamtx_version": runtime.mediamtx_version,
    }
    try:
        data = await central.register(payload)
    except CentralError as exc:
        logger.warning("Registration failed: %s", exc)
        return False
    if runtime.node_id is not None and runtime.node_id != data["node_id"]:
        nodeauth.state.key = None  # another central / database: the old key is for another node id
    runtime.node_id = data["node_id"]
    await KeyValue.set_value(KV_NODE_ID, runtime.node_id)
    if data.get("node_key"):
        await nodeauth.save_key(data["node_key"], data.get("key_version"))
    else:
        await nodeauth.drop_key()
    nodeauth.state.need_register = False
    logger.info("Registered with central as node_id=%s (state=%s); clients reach this node at %s",
                runtime.node_id, data["state"], settings.public_host)
    return True


async def check_public_host() -> None:
    """The advertised LAN address can change (DHCP, another cable/Wi-Fi): re-detect, re-register so central
    rebuilds every client link, and tell MediaMTX's WebRTC which address to offer."""
    from app.mediamtx.utils import mtx
    from utilities.netaddr import refresh_public_host

    if await asyncio.to_thread(refresh_public_host, settings.PUBLIC_HOST):
        logger.warning("This node's address changed: clients now use %s", settings.public_host)
        await mtx.patch_global({"webrtcAdditionalHosts": [settings.public_host]})
        await register()


def disk_info() -> dict:
    """The disk of the node's default folder (RECORDINGS_DIR); per-volume figures are in `volumes`."""
    usage = shutil.disk_usage(settings.RECORDINGS_DIR)
    return {
        "path": str(settings.RECORDINGS_DIR),
        "total_bytes": usage.total,
        "free_bytes": usage.free,
        "used_percent": round(100 * usage.used / usage.total, 2),
    }


async def heartbeat_tick() -> None:
    from app.onvif.event_watch import ack_status, take_status
    from app.onvif.health import ack_reports, take_reports
    from app.recordings.models import LocalSegment
    from app.recordings.services import recordings_used_bytes
    from app.storage.services import local_drives, storage
    from utilities.netaddr import list_addresses

    if (runtime.node_id is None or nodeauth.state.need_register) and not await register():
        return
    from app.mediaauth.service import apply_central as apply_media_auth
    from app.mediaauth.service import report as media_report
    from app.extvideo.service import report as extvideo_report
    from app.onvif_server.service import onvif_server

    payload = {
        **metrics.cpu_memory(),
        **metrics.network_rates(),
        "gpus": await metrics.gpus(),
        "disk": disk_info(),
        "recordings_bytes": await recordings_used_bytes(),
        "mediamtx_running": runtime.mediamtx_running,
        "paths_configured": sum(len(c["streams"]) for c in runtime.assignments.values()),
        "paths_ready": len(runtime.ready_since),
        "pending_uploads": await LocalSegment.filter(uploaded=False, held=False).count(),
        "addresses": await asyncio.to_thread(list_addresses),
        "default_recordings_dir": str(settings.RECORDINGS_DIR),
        "drives": await asyncio.to_thread(local_drives),
        "volumes": storage.reports(),
        "onvif": (onvif_reports := take_reports()),
        "onvif_events": (event_reports := take_status()),
        "onvif_server": onvif_server.status(),
        "media_auth": media_report(),
        "node_auth": nodeauth.report(),
        "extvideo": await extvideo_report(),
        "field": {"enabled": settings.FIELD_ENABLED,
                  "rtmp_port": settings.RTMP_PORT if settings.FIELD_ENABLED and settings.FIELD_RTMP_ENABLED else None,
                  "srt_port": settings.SRT_PORT if settings.FIELD_ENABLED and settings.FIELD_SRT_ENABLED else None,
                  "webrtc_tcp_port": settings.WEBRTC_TCP_PORT or None},
    }
    try:
        data = await central.heartbeat(runtime.node_id, payload)
        runtime.last_central_contact = utcnow()
        ack_reports(onvif_reports)
        ack_status(event_reports)
        await storage.apply_config(data.get("volumes"), data.get("storage_quota_bytes"))
        apply_media_auth(data.get("media_auth"))
        hosts = desired_webrtc_hosts(data)
        if hosts != runtime.webrtc_additional_hosts:
            from app.mediamtx.utils import mtx

            await mtx.patch_global({"webrtcAdditionalHosts": hosts})
            runtime.webrtc_additional_hosts = hosts
            logger.info("MediaMTX WebRTC advertised hosts updated: %s", ", ".join(hosts))
        apply_runtime(data.get("runtime"))
        config = data.get("onvif_server") or {}
        if config != runtime.onvif_server_config:
            runtime.onvif_server_config = config
            await onvif_server.apply()
    except CentralError as exc:
        if exc.status_code == 404:  # central lost us (e.g. DB reset): register again
            logger.warning("Central does not know node_id=%s; re-registering", runtime.node_id)
            runtime.node_id = None
        else:
            logger.warning("Heartbeat failed: %s", exc)


async def refresh_assignments() -> None:
    """Fetch desired cameras from central. On failure keep the cached set (keep recording)."""
    if runtime.node_id is None:
        return
    try:
        data = await central.assignments(runtime.node_id)
    except CentralError as exc:
        logger.debug("Assignments fetch failed, using cached set: %s", exc)
        return
    new = {c["camera_id"]: c for c in data["cameras"]}
    site_tz = data.get("site_timezone") or "UTC"
    if site_tz != runtime.site_timezone:
        logger.info("Site timezone for recording schedules: %s", site_tz)
        runtime.site_timezone = site_tz
        await KeyValue.set_value(KV_SITE_TIMEZONE, {"name": site_tz})
    if new != runtime.assignments:
        added = new.keys() - runtime.assignments.keys()
        removed = runtime.assignments.keys() - new.keys()
        logger.info("Assignments changed: +%s -%s (total %s)", sorted(added), sorted(removed), len(new))
        if removed:
            from app.events.services import close_losses

            await close_losses(removed, utcnow())
        runtime.assignments = new
        await KeyValue.set_value(KV_ASSIGNMENTS, {str(k): v for k, v in new.items()})


async def stream_status_tick() -> None:
    """Report per-stream state: CONNECTING / STREAMING / RECORDING / NOT_RECORDING."""
    from app.mediamtx.utils import mtx
    from app.node.audio import observed_audio

    if runtime.node_id is None or not runtime.assignments:
        return
    now = utcnow()
    try:
        live = await mtx.list_runtime_paths()
    except Exception:
        live = {}

    from app.events.services import active_camera_ids, watch_video_loss

    seg = timedelta(seconds=settings.SEGMENT_SECONDS)
    slack = timedelta(seconds=30)
    items = []
    in_event = (await active_camera_ids(now)
                if any(mode_now(c, now) == "event" for c in runtime.assignments.values()) else set())
    for cam in runtime.assignments.values():
        recorded = [s for s in cam["streams"] if s["record"]]
        # field (phone) cameras: a drop is normal and the live state tells it; no video loss (plan 56 §3)
        pushed = all(s.get("source_url") == "publisher" for s in recorded)
        if recorded and runtime.mediamtx_running and not pushed:
            up = any((live.get(s["path_name"]) or {}).get("ready") for s in recorded)
            await watch_video_loss(cam["camera_id"], up, now)
        for s in cam["streams"]:
            name = s["path_name"]
            info = live.get(name) or {}
            ready = bool(info.get("ready"))
            if ready:
                runtime.ready_since.setdefault(name, now)
            else:
                runtime.ready_since.pop(name, None)

            tracks = info.get("tracks") or []
            detail = ", ".join(t if isinstance(t, str) else str(t.get("codec", t)) for t in tracks) or None
            if not runtime.mediamtx_running:
                status, detail = "CONNECTING", "media engine down"
            elif not ready and not s["record"]:
                status, detail = "IDLE", "on-demand: connects when a viewer opens it"
            elif not ready:
                status, detail = "CONNECTING", "waiting for camera"
            elif not s["record"]:
                status = "STREAMING"
            elif not recording_on(cam, now):
                status = "SCHEDULED_OFF"
                nxt = next_change(cam, now)
                mode = (cam.get("recording") or {}).get("mode")
                detail = ("recording mode: never" if mode == "never"
                          else f"off by schedule until {format_change(nxt, now)}" if nxt else "off by schedule")
                runtime.last_segment_end.pop((cam["camera_id"], s["profile"]), None)
                runtime.schedule_off_at[name] = now
            else:
                last_end = runtime.last_segment_end.get((cam["camera_id"], s["profile"]))
                # grace for the first chunk: from when the stream came up, or when its schedule switched on
                ready_for = now - max(runtime.ready_since[name], runtime.schedule_off_at.get(name, runtime.ready_since[name]))
                if (last_end and now - last_end < 2 * seg + slack) or ready_for < seg * 1.5 + slack:
                    status = "RECORDING"
                    if mode_now(cam, now) == "event" and cam["camera_id"] not in in_event:
                        status, detail = "EVENT_STANDBY", "event mode: video is kept only around events"
                else:
                    status = "NOT_RECORDING"
                    detail = "stream is up but no chunks are being finalized (disk?)"
            items.append({
                "camera_id": cam["camera_id"],
                "profile": s["profile"],
                "status": status,
                "detail": detail,
                "bytes_received": int(info.get("bytesReceived") or 0),
                "audio": observed_audio(info),
            })
    try:
        await central.stream_status(runtime.node_id, items)
    except CentralError as exc:
        logger.debug("Stream status report failed: %s", exc)
