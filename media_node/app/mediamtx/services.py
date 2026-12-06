import asyncio
import logging
from pathlib import Path

import psutil

from app.mediamtx.utils import MANAGED_PREFIX, mtx, write_config
from app.node.services import refresh_assignments
from app.node.utils import runtime
from app.schedules.services import log_transitions, recording_on
from app.schedules.utils import may_use_events
from app.storage.services import storage
from utilities.common import utcnow
from settings.settings import settings

logger = logging.getLogger("node.mediamtx")


MAX_LOG_BYTES = 20 * 1024 * 1024


def _rotate(log_path) -> None:
    """Keep one previous MediaMTX log; rotate when the current one exceeds MAX_LOG_BYTES."""
    try:
        if log_path.exists() and log_path.stat().st_size > MAX_LOG_BYTES:
            log_path.replace(log_path.with_suffix(".log.1"))
    except OSError as exc:
        logger.warning("Could not rotate %s: %s", log_path, exc)


def kill_orphan_mediamtx() -> None:
    """If the agent was killed hard, its MediaMTX child may still hold our ports. Stop it."""
    for conn in psutil.net_connections(kind="tcp"):
        if conn.status != psutil.CONN_LISTEN or not conn.pid:
            continue
        if conn.laddr.port not in (settings.MEDIAMTX_API_PORT, settings.RTSP_PORT):
            continue
        try:
            proc = psutil.Process(conn.pid)
            if "mediamtx" in proc.name().lower():
                logger.warning("Stopping leftover MediaMTX (pid %s) holding port %s", conn.pid, conn.laddr.port)
                proc.kill()
                proc.wait(timeout=5)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.TimeoutExpired):
            pass


class MediaMTXSupervisor:
    """Starts MediaMTX as a child process and restarts it if it exits."""

    def __init__(self) -> None:
        self._proc: asyncio.subprocess.Process | None = None
        self._task: asyncio.Task | None = None
        self._stopping = False

    async def start(self) -> None:
        if not settings.MEDIAMTX_BIN.exists():
            raise FileNotFoundError(f"MediaMTX binary not found: {settings.MEDIAMTX_BIN} (set MEDIAMTX_BIN in .env)")
        settings.RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
        kill_orphan_mediamtx()
        self._task = asyncio.create_task(self._run_forever())
        for _ in range(50):  # wait up to ~10 s for the API
            if await mtx.ping():
                runtime.mediamtx_running = True
                runtime.mediamtx_version = await mtx.version()
                logger.info("MediaMTX is up (version %s)", runtime.mediamtx_version)
                return
            await asyncio.sleep(0.2)
        logger.error("MediaMTX API did not come up; check %s", settings.DATA_DIR / "logs" / "mediamtx.log")

    async def _run_forever(self) -> None:
        log_dir = settings.DATA_DIR / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        backoff = 1.0
        while not self._stopping:
            _rotate(log_dir / "mediamtx.log")
            config_path = write_config()
            with open(log_dir / "mediamtx.log", "ab") as log:
                self._proc = await asyncio.create_subprocess_exec(
                    str(settings.MEDIAMTX_BIN), str(config_path),
                    cwd=str(settings.DATA_DIR), stdout=log, stderr=log,
                )
                logger.info("MediaMTX started (pid %s)", self._proc.pid)
                code = await self._proc.wait()
            runtime.mediamtx_running = False
            if self._stopping:
                break
            logger.error("MediaMTX exited with code %s; restarting in %.0fs", code, backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)
            # When it comes back, the reconcile loop re-adds every camera path.

    async def stop(self) -> None:
        self._stopping = True
        if self._proc and self._proc.returncode is None:
            self._proc.terminate()
            try:
                await asyncio.wait_for(self._proc.wait(), timeout=10)
            except TimeoutError:
                self._proc.kill()
        if self._task:
            self._task.cancel()
        logger.info("MediaMTX stopped")


supervisor = MediaMTXSupervisor()
path_update_lock = asyncio.Lock()


def record_path(root) -> str:
    """MediaMTX recordPath under a storage folder (same layout on every volume)."""
    return (Path(root) / "%path" / "%Y-%m-%d" / "%H-%M-%S-%f").as_posix()


def desired_paths() -> dict[str, dict]:
    """MediaMTX path config for every stream this node must pull.

    Recorded streams write to the current storage target (fill in order, app/storage). When the target
    changes (a volume filled up or went offline) the changed recordPath is PATCHed by reconcile_tick;
    MediaMTX reloads the path, which costs a gap of a second or two."""
    target = record_path(storage.target().path)
    desired = {}
    now = utcnow()
    for cam in runtime.assignments.values():
        on = recording_on(cam, now)  # the camera's recording mode / schedule (app/schedules)
        for s in cam["streams"]:
            publisher = s["source_url"] == "publisher"  # Field Streams: a phone / app pushes to this path
            conf = {
                "source": s["source_url"],
                "record": bool(s["record"]) and on,
                # Recorded streams are always pulled, also while their schedule is off (live view stays instant,
                # MediaMTX toggles `record` without dropping the source); live-only streams connect on demand.
                "sourceOnDemand": not s["record"],
            }
            if publisher:
                conf.pop("sourceOnDemand")  # MediaMTX refuses on-demand for publisher paths
                conf["overridePublisher"] = True  # a reconnecting phone replaces its own dead session
            if s["record"]:
                conf["recordPath"] = target
                # Event-capable cameras record short chunks: whole chunks are kept or deleted around events.
                seconds = settings.EVENT_SEGMENT_SECONDS if may_use_events(cam.get("recording")) else settings.SEGMENT_SECONDS
                conf["recordSegmentDuration"] = f"{seconds}s"
            if s["source_url"].lower().startswith(("rtsp://", "rtsps://")):
                conf["rtspTransport"] = s["rtsp_transport"]
            desired[s["path_name"]] = conf
    return desired


_DURATION_UNITS_MS = {"h": 3_600_000, "m": 60_000, "s": 1000, "ms": 1, "us": 0.001, "µs": 0.001, "ns": 0.000001}


def duration_ms(value) -> float | None:
    """MediaMTX durations: we send "10s", the API answers in Go style ("10s", "1m0s", "1h0m0s"), the file has "60000ms"."""
    import re

    if isinstance(value, (int, float)):
        return float(value) * 1000
    parts = re.findall(r"([0-9.]+)(ms|us|µs|ns|h|m|s)", str(value or ""))
    if not parts or "".join(n + u for n, u in parts) != str(value):
        return None
    return sum(float(n) * _DURATION_UNITS_MS[u] for n, u in parts)


def same_value(key: str, actual, desired) -> bool:
    if key == "recordSegmentDuration":
        a = duration_ms(actual)
        return a is not None and abs(a - duration_ms(desired)) < 1
    return actual == desired


async def reconcile_tick() -> None:
    async with path_update_lock:
        await _reconcile_tick()


async def restart_camera_paths(camera_ids: list[int]) -> dict:
    """Reload only affected assigned paths; periodic reconcile repairs a failed add."""
    async with path_update_lock:
        await refresh_assignments()
        desired = desired_paths()
        prefixes = tuple(f"cam-{cid}/" for cid in camera_ids)
        results = {}
        for name, conf in desired.items():
            if not name.startswith(prefixes):
                continue
            try:
                await mtx.delete_path(name)
                runtime.ready_since.pop(name, None)
                await mtx.add_path(name, conf)
                results[name] = "on_demand" if conf.get("sourceOnDemand", not conf.get("record")) else "pending"
            except Exception:
                # Do not expose authenticated RTSP URLs from HTTP exception messages.
                results[name] = "restart_failed"
        return results


async def _reconcile_tick() -> None:
    """Make MediaMTX run exactly the camera paths assigned to this node (level-triggered)."""
    await refresh_assignments()
    if not await mtx.ping():
        runtime.mediamtx_running = False
        return
    runtime.mediamtx_running = True

    desired = desired_paths()
    log_transitions()
    actual = {n: c for n, c in (await mtx.list_config_paths()).items() if n.startswith(MANAGED_PREFIX)}

    for name in actual.keys() - desired.keys():
        await mtx.delete_path(name)
        runtime.ready_since.pop(name, None)
        logger.info("Stopped path %s (no longer assigned)", name)

    for name, conf in desired.items():
        try:
            if name not in actual:
                await mtx.add_path(name, conf)
                logger.info("Started path %s (record=%s)", name, conf["record"])
            else:
                changed = {k: v for k, v in conf.items() if not same_value(k, actual[name].get(k), v)}
                if changed:
                    await mtx.patch_path(name, changed)
                    logger.info("Updated path %s: %s", name, sorted(changed))
        except Exception as exc:  # one bad camera must not block the others
            logger.error("Failed to apply path %s: %r", name, exc)
