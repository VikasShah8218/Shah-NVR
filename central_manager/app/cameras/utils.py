import asyncio
import ipaddress
import socket
from collections.abc import Iterable, Sequence
from urllib.parse import quote, urlsplit, urlunsplit

from fastapi import HTTPException

from app.cameras.models import Camera, CameraStream, StreamStatus
from app.cameras.schemas import AssignmentInfo, CameraOption, CameraOut, StreamOut
from app.groups.services import group_labels
from app.hierarchy.services import placements_out
from app.schedules.services import camera_state, schedules_by_id
from settings.settings import settings


DEVICE_FIELDS = ("onvif_host", "onvif_port", "manufacturer", "model", "firmware", "serial", "mac", "onvif_services",
                 "onvif_reachable", "clock_offset_seconds", "onvif_checked_at")


def build_source_url(stream: CameraStream, camera: Camera) -> str:
    """Inject camera credentials into the stream URL (unless the URL already has them)."""
    parts = urlsplit(stream.source_url)
    if not camera.username or parts.username:
        return stream.source_url
    userinfo = quote(camera.username, safe="")
    if camera.password:
        userinfo += ":" + quote(camera.password, safe="")
    netloc = f"{userinfo}@{parts.hostname}"
    if parts.port:
        netloc += f":{parts.port}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


# ---------------------------------------------------------------- stream hosts (docs/TEST_REPORT_FIX_PLAN.md C, F-024)


def host_of(url: str | None) -> str:
    """The host part of a stream URL, lower-case ("" when there is none, e.g. a field publisher)."""
    try:
        return (urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return ""


def has_login(url: str | None) -> bool:
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return False
    return parts.username is not None


def known_hosts(camera: Camera, streams: Iterable[CameraStream]) -> set[str]:
    """Where this camera's saved password may go: its current stream hosts and its ONVIF address."""
    hosts = {host_of(s.source_url) for s in streams}
    if camera.onvif_host:
        hosts.add(camera.onvif_host.lower())
    hosts.discard("")
    return hosts


def check_password_follows(camera: Camera, streams: Iterable[CameraStream], new_url: str, password_given: bool) -> None:
    """The saved password is only ever sent to a host it was already used with. A stream moved to a new host needs the
    password again in the same request (or a login in the URL itself), so nobody can redirect a camera to a machine
    they control and collect its password (test report F-024)."""
    host = host_of(new_url)
    if not host or not camera.password or password_given or has_login(new_url):
        return
    if host in known_hosts(camera, streams):
        return
    raise HTTPException(409, {"code": "credentials_required",
                              "message": f"This stream now points to a new address ({host}). Enter the camera password "
                                         "again to use it there."})


def allowed_nets() -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    nets = []
    for part in (settings.CAMERA_ALLOWED_NETS or "").split(","):
        if part.strip():
            nets.append(ipaddress.ip_network(part.strip(), strict=False))
    return nets


async def check_allowed_host(host: str) -> None:
    """CAMERA_ALLOWED_NETS (empty = any): a stream / ONVIF host must resolve into one of the camera networks."""
    nets = allowed_nets()
    if not nets or not host:
        return
    try:
        addrs = {ipaddress.ip_address(host)}
    except ValueError:
        try:
            infos = await asyncio.to_thread(socket.getaddrinfo, host, None)
        except OSError:
            raise HTTPException(422, f"Camera address {host} does not resolve") from None
        addrs = {ipaddress.ip_address(i[4][0].split("%", 1)[0]) for i in infos}
    if not addrs or not all(any(a in n for n in nets) for a in addrs):
        raise HTTPException(422, f"Camera address {host} is outside the camera networks (CAMERA_ALLOWED_NETS)")


async def camera_to_out(camera: Camera) -> CameraOut:
    return (await cameras_to_out([camera]))[0]


async def cameras_to_out(cameras: Sequence[Camera]) -> list[CameraOut]:
    """Convert a page of cameras with 2 queries in total (streams + assignments/nodes), not ~3 per camera."""
    from app.assignments.models import CameraAssignment

    if not cameras:
        return []
    ids = [c.id for c in cameras]
    streams: dict[int, list[CameraStream]] = {i: [] for i in ids}
    for s in await CameraStream.filter(camera_id__in=ids).order_by("id"):
        streams[s.camera_id].append(s)
    assignments = {a.camera_id: a for a in await CameraAssignment.filter(camera_id__in=ids).prefetch_related("node")}
    labels = await group_labels(c.group_id for c in cameras)
    schedules = await schedules_by_id(c.recording_schedule_id for c in cameras)
    places = await placements_out(ids)
    return [_camera_out(c, streams[c.id], assignments.get(c.id), labels, schedules, places.get(c.id))
            for c in cameras]


async def camera_options_out(cameras: Sequence[Camera]) -> list[CameraOption]:
    """Picker rows for a page of cameras: 2 small queries (profiles + node ids)."""
    from app.assignments.models import CameraAssignment

    if not cameras:
        return []
    ids = [c.id for c in cameras]
    profiles: dict[int, list[str]] = {i: [] for i in ids}
    status: dict[int, StreamStatus] = {}
    recording: set[int] = set()  # cameras whose status already comes from a recording stream
    for camera_id, profile, record, stream_status in await CameraStream.filter(camera_id__in=ids).order_by(
            "id").values_list("camera_id", "profile", "record", "status"):
        profiles[camera_id].append(profile)
        if camera_id not in status or (record and camera_id not in recording):
            status[camera_id] = stream_status
        if record:
            recording.add(camera_id)
    nodes = dict(await CameraAssignment.filter(camera_id__in=ids).values_list("camera_id", "node_id"))
    labels = await group_labels(c.group_id for c in cameras)
    places = await placements_out(ids)
    return [CameraOption(id=c.id, name=c.name, enabled=c.enabled, has_ptz=c.has_ptz, profiles=profiles[c.id],
                         kind=c.kind, field_state=c.field_state,
                         status=status.get(c.id, StreamStatus.UNKNOWN) if c.enabled else StreamStatus.DISABLED,
                         node_id=nodes.get(c.id), group_id=c.group_id, group_path=labels.get(c.group_id),
                         location_node_id=places[c.id].node_id if c.id in places else None,
                         location_path=places[c.id].path_label if c.id in places else None)
            for c in cameras]


def _camera_out(camera: Camera, streams: list[CameraStream], a, labels: dict[int, str], schedules: dict,
                location=None) -> CameraOut:
    schedule = schedules.get(camera.recording_schedule_id)
    state, next_change = camera_state(camera, schedule)
    assignment = None
    if a is not None:
        node = a.node
        assignment = AssignmentInfo(
            node_id=node.id if node else None,
            node_name=node.name if node else None,
            generation=a.generation,
            lease_expires_at=a.lease_expires_at,
        )
    return CameraOut(
        id=camera.id,
        name=camera.name,
        description=camera.description,
        username=camera.username,
        has_password=bool(camera.password),
        enabled=camera.enabled,
        expose_via_onvif=camera.expose_via_onvif,
        has_ptz=camera.has_ptz,
        retention_days=camera.retention_days,
        recording_mode=camera.recording_mode,
        recording_schedule_id=camera.recording_schedule_id,
        recording_schedule_name=schedule.name if schedule else None,
        recording_now=state == "continuous",
        recording_state=state,
        recording_next_change=next_change,
        event_pre_seconds=camera.event_pre_seconds,
        event_post_seconds=camera.event_post_seconds,
        event_marking=camera.event_marking,
        onvif_events_enabled=camera.onvif_events_enabled,
        onvif_event_kinds=camera.onvif_event_kinds,
        onvif_events_store_other=camera.onvif_events_store_other,
        onvif_events_status=camera.onvif_events_status,
        **{f: getattr(camera, f) for f in DEVICE_FIELDS},
        group_id=camera.group_id,
        group_path=labels.get(camera.group_id),
        location=location,
        kind=camera.kind,
        field_state=camera.field_state,
        created_at=camera.created_at,
        updated_at=camera.updated_at,
        streams=[
            StreamOut(
                id=s.id,
                profile=s.profile,
                source_url=s.source_url,
                record=s.record,
                rtsp_transport=s.rtsp_transport,
                status=s.status,
                status_detail=s.status_detail,
                bytes_received=s.bytes_received,
                last_status_at=s.last_status_at,
                last_segment_at=s.last_segment_at,
                onvif_profile_token=s.onvif_profile_token,
                audio_state=s.audio_state,
                audio_advertised=s.audio_advertised,
                audio_observed=s.audio_observed,
                audio_codec=s.audio_codec,
                audio_codec_raw=s.audio_codec_raw,
                audio_sample_rate=s.audio_sample_rate,
                audio_channels=s.audio_channels,
                audio_bitrate_kbps=s.audio_bitrate_kbps,
                audio_last_observed_at=s.audio_last_observed_at,
            )
            for s in streams
        ],
        assignment=assignment,
    )
