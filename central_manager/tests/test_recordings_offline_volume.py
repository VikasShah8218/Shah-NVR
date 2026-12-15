"""F-032 (docs/TEST_REPORT_FIX_PLAN.md D): footage on an unavailable storage volume is not shown as playable (timeline,
playlist), backfill still sees it, and the node reports how many days its storage really holds. Real app on SQLite."""

from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

GB = 10**9


@pytest.fixture
def c():
    import main
    from app.nodes import outlook

    outlook.forget()
    with TestClient(main.app) as client:
        yield client
    outlook.forget()


def _setup(c, d_state="UNAVAILABLE", e_quota=100 * GB, day_bytes=95 * GB, retention=7):
    """Node with volume D (older hour 1) and volume E (hour 2); camera recording on it."""
    r = c.post("/api/v1/cameras", json={"name": "Gate", "retention_days": retention,
                                        "streams": [{"profile": "main", "source_url": "rtsp://10.0.0.9/x"}]})
    cid = r.json()["id"]

    async def make():
        from app.assignments.models import CameraAssignment
        from app.nodes.models import MediaNode, NodeState, StorageVolume, VolumeState
        from app.recordings.models import RecordingSegment
        from utilities.common import utcnow

        now = utcnow().replace(microsecond=0)
        node = await MediaNode.create(name=f"n{uuid4().hex[:6]}", api_url="http://10.0.0.5:7100", media_host="10.0.0.5",
                                      state=NodeState.ACTIVE, last_heartbeat_at=now)
        d = await StorageVolume.create(node=node, path=r"D:\rec", position=0, state=VolumeState(d_state),
                                       quota_bytes=None, free_bytes=None)
        e = await StorageVolume.create(node=node, path=r"E:\rec", position=1, state=VolumeState.OK, quota_bytes=e_quota,
                                       free_bytes=10 * GB, recordings_bytes=e_quota)
        await CameraAssignment.create(camera_id=cid, node=node, generation=1, lease_expires_at=now + timedelta(minutes=5))
        start = now - timedelta(hours=3)
        for i in range(120):  # 2 h of 1-minute segments: first hour on D, second on E
            s = start + timedelta(minutes=i)
            await RecordingSegment.create(
                id=uuid4(), camera_id=cid, node=node, volume=d if i < 60 else e, profile="main", start_time=s,
                end_time=s + timedelta(minutes=1), duration_ms=60000, size_bytes=day_bytes // 120, codec="H264",
                config_signature="one", file_path=f"{i}.mp4", parts=[60000])
        return start, node.id, d.id
    start, node_id, d_id = c.portal.call(make)
    return cid, start, node_id, d_id


def test_offline_volume_is_not_playable(c):
    cid, start, node_id, d_id = _setup(c)
    end = start + timedelta(hours=2)
    t = c.get(f"/api/v1/cameras/{cid}/recordings", params={"start": start.isoformat(), "end": end.isoformat()}).json()
    assert t["coverage_percent"] == 50.0 and t["recorded_seconds"] == 3600
    assert t["offline_seconds"] == 3600 and len(t["offline"]) == 1 and t["gaps"] == []
    assert len(t["segments"]) == 60

    # playlist of the offline hour: nothing playable (no 503 links handed out)
    r = c.get(f"/api/v1/playback/{cid}/index.m3u8",
              params={"start": start.isoformat(), "end": (start + timedelta(minutes=59)).isoformat()})
    assert r.status_code == 404
    r = c.get(f"/api/v1/playback/{cid}/index.m3u8", params={"start": start.isoformat(), "end": end.isoformat()})
    assert r.status_code == 200 and r.text.count("#EXTINF") == 60

    # backfill still sees the offline footage (it exists; don't fetch it again from the camera)
    from app.recordings.utils import find_segments

    assert len(c.portal.call(lambda: find_segments(cid, "main", start, end, playable_only=False))) == 120

    # the disk comes back: everything playable again, nothing else changed
    from app.nodes.models import StorageVolume, VolumeState

    c.portal.call(lambda: StorageVolume.filter(id=d_id).update(state=VolumeState.OK))
    t = c.get(f"/api/v1/cameras/{cid}/recordings", params={"start": start.isoformat(), "end": end.isoformat()}).json()
    assert t["coverage_percent"] == 100.0 and t["offline"] == []


def test_node_storage_outlook(c):
    cid, start, node_id, d_id = _setup(c)
    n = c.get(f"/api/v1/nodes/{node_id}").json()
    assert n["storage_write_bytes_per_day"] == 95 * GB // 120 * 120
    assert n["storage_days_estimate"] == pytest.approx(0.9, abs=0.05)  # 100 GB cap, 90 % kept, ~95 GB a day
    assert n["storage_retention_days"] == 7
    assert n["offline_recordings_bytes"] == 95 * GB // 120 * 60


def test_outlook_helpers():
    from app.nodes import outlook
    from app.nodes.models import StorageVolume, VolumeState

    vols = [StorageVolume(path="a", accepting=True, state=VolumeState.OK, quota_bytes=100, free_bytes=None),
            StorageVolume(path="b", accepting=True, state=VolumeState.UNAVAILABLE, quota_bytes=900),
            StorageVolume(path="c", accepting=False, state=VolumeState.OK, quota_bytes=900),
            StorageVolume(path="d", accepting=True, state=VolumeState.FULL, quota_bytes=None, free_bytes=10,
                          recordings_bytes=90)]
    assert outlook.usable_bytes(vols) == 180
    assert outlook.days_estimate(180, 18) == 10.0 and outlook.days_estimate(None, 5) is None
    assert outlook.days_estimate(100, 0) is None
