from tortoise.transactions import in_transaction

from app.cameras.models import Camera, CameraStream
from app.cameras.utils import check_allowed_host, host_of
from app.eventstream import producers as live


async def create_camera_with_streams(fields: dict, streams: list[dict]) -> Camera:
    """One camera + its streams in one transaction (manual form and ONVIF add share this)."""
    for host in {host_of(s.get("source_url")) for s in streams} | {(fields.get("onvif_host") or "").lower()}:
        await check_allowed_host(host)  # CAMERA_ALLOWED_NETS (empty = any)
    async with in_transaction():
        camera = await Camera.create(**fields)
        for s in streams:
            await CameraStream.create(camera=camera, **s)
    live.camera_changed(camera, "added")
    return camera
