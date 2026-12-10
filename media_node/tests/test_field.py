"""Field Streams on the node (docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md): the publish rule of the MediaMTX hook,
publisher path config, and the clip upload receiver (offsets, totals, complete -> finish -> central)."""

import asyncio
import shutil
import subprocess
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.field import router as field
from app.mediaauth import service, tokens
from app.mediamtx import services as mtx_services
from app.mediamtx.utils import render_config
from app.node.utils import central, runtime
from settings.settings import settings

SECRET = "n" * 40
FU = "fu_" + "c3" * 12
EV = "ev_" + "a1" * 12
HAVE_FFMPEG = bool(shutil.which(settings.FFMPEG_BIN))


def assignment(camera_id=12, source="publisher"):
    return {"camera_id": camera_id, "camera_name": "m", "generation": 1, "recording": {"mode": "always"},
            "streams": [{"profile": "main", "path_name": f"cam-{camera_id}/main", "source_url": source,
                         "record": True, "rtsp_transport": "tcp"}]}


@pytest.fixture
def auth_on(monkeypatch):
    monkeypatch.setattr(settings, "MEDIA_AUTH", True)
    monkeypatch.setattr(settings, "MEDIA_TOKEN_SECRET", SECRET)
    monkeypatch.setattr(settings, "MEDIA_TOKEN_SECRET_OLD", "")
    monkeypatch.setattr(settings, "FIELD_ENABLED", True)
    service.state.revoked = {}
    monkeypatch.setattr(runtime, "assignments", {12: assignment(12), 13: assignment(13, "rtsp://cam/x")})


def pub(camera=12, profile="main", ttl=60, kind="pub"):
    return tokens.make(SECRET, "a:3", kind, camera, ttl, profile, x="ms_" + "0" * 24)[0]


def hook(**body):
    base = {"user": "", "password": "", "token": "", "ip": "10.0.0.9", "action": "publish", "path": "cam-12/main",
            "protocol": "webrtc", "id": "x", "query": ""}
    return service.mtx_decision({**base, **body})


def test_publish_rule(auth_on, monkeypatch):
    assert hook(token=pub())[0]  # WHIP: Authorization: Bearer
    assert hook(query=f"t={pub()}", protocol="rtmp")[0]
    assert hook(user="t", password=pub(), protocol="srt")[0]
    assert not hook()[0]  # no token
    assert not hook(token=pub(camera=13), path="cam-13/main")[0]  # a pulled camera is never publishable
    assert not hook(token=pub(camera=99), path="cam-99/main")[0]  # not assigned here
    assert not hook(token=pub(), path="cam-12/sub")[0]
    assert not hook(token=tokens.make(SECRET, "a:3", "live", 12, 60, "main")[0])[0]  # a viewing token
    assert not hook(token=pub(ttl=-1))[0]  # expired start token
    service.state.revoked = {"a:3": 4102444800}
    assert not hook(token=pub())[0]  # client deleted
    service.state.revoked = {}
    monkeypatch.setattr(settings, "FIELD_ENABLED", False)
    assert not hook(token=pub())[0]


def test_publisher_path_config(monkeypatch, tmp_path):
    monkeypatch.setattr(runtime, "assignments", {12: assignment(12), 13: assignment(13, "rtsp://cam/x")})
    monkeypatch.setattr(mtx_services, "record_path", lambda root: "X")

    class Target:
        path = tmp_path
    monkeypatch.setattr(mtx_services.storage, "target", lambda: Target)
    paths = mtx_services.desired_paths()
    assert paths["cam-12/main"]["source"] == "publisher" and "sourceOnDemand" not in paths["cam-12/main"]
    assert paths["cam-12/main"]["overridePublisher"] is True and paths["cam-12/main"]["record"] is True
    assert "rtspTransport" not in paths["cam-12/main"]
    assert paths["cam-13/main"]["sourceOnDemand"] is False and paths["cam-13/main"]["rtspTransport"] == "tcp"


def test_config_listeners(monkeypatch):
    monkeypatch.setattr(settings, "FIELD_ENABLED", True)
    monkeypatch.setattr(settings, "FIELD_RTMP_ENABLED", False)
    monkeypatch.setattr(settings, "WEBRTC_TCP_PORT", 8189)
    text = render_config()
    assert "rtmp: false" in text and "srt: false" in text and "webrtcLocalTCPAddress: :8189" in text
    monkeypatch.setattr(settings, "FIELD_RTMP_ENABLED", True)
    monkeypatch.setattr(settings, "WEBRTC_TCP_PORT", 0)
    text = render_config()
    assert "rtmp: true" in text and "webrtcLocalTCPAddress: :" not in text


# ---------------------------------------------------------------- uploads

@pytest.fixture
def up(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "EXTVIDEO_DIR", tmp_path / "ext")
    monkeypatch.setattr(settings, "EXTVIDEO_MIN_FREE_GB", 0)
    monkeypatch.setattr(settings, "FIELD_ENABLED", True)
    monkeypatch.setattr(settings, "MEDIA_AUTH", False)
    monkeypatch.setattr(runtime, "node_id", 7)
    log = {"received": [], "complete": [], "fail": []}

    async def received(upload_id, node_id, n):
        log["received"].append(n)

    async def complete(upload_id, node_id, **fields):
        log["complete"].append((upload_id, fields))

    async def fail(upload_id, node_id, message):
        log["fail"].append(message)
    monkeypatch.setattr(central, "field_received", received)
    monkeypatch.setattr(central, "field_complete", complete)
    monkeypatch.setattr(central, "field_fail", fail)
    field._finishing.clear()
    app = FastAPI()
    app.include_router(field.router)
    with TestClient(app) as client:  # one event loop: the background finish task must outlive the request
        yield client, log


def link_token(n=10, secret="run-secret", fu=FU, name="VID 1.mp4"):
    return tokens.make(secret, "field", "fu", "*", 60, x=fu, v=EV, n=n, f=name, d="2026-12-06")[0]


def wait_for(cond, seconds=20):
    end = time.time() + seconds
    while time.time() < end and not cond():
        time.sleep(0.05)
    return cond()


def test_upload_offsets_resume_and_size_checks(up):
    c, log = up
    url = f"/api/v1/field/uploads/{FU}"
    t = link_token(10)
    assert c.put(url, content=b"abc").status_code == 401  # no link
    assert c.put(url, params={"t": t}, content=b"abcd").json()["received_bytes"] == 4
    r = c.put(url, params={"t": t}, content=b"zz", headers={"Content-Range": "bytes 8-9/10"})
    assert r.status_code == 409 and r.json()["detail"]["received_bytes"] == 4  # out of order -> resume point
    assert c.put(url, params={"t": t, "offset": 4}, content=b"efg").json()["received_bytes"] == 7
    assert c.get(url, params={"t": t}).json()["received_bytes"] == 7
    assert c.put(url, params={"t": t}, content=b"hijkl").status_code == 413  # past the declared total
    assert c.put(url, params={"t": t}, content=b"hij").json()["received_bytes"] == 10
    other = link_token(10, fu="fu_" + "d4" * 12)
    assert c.put(url, params={"t": other}, content=b"x").status_code == 401  # a link for another upload
    assert c.post(f"{url}/complete", params={"t": link_token(11)}).status_code == 400  # size mismatch


@pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg not available")
def test_complete_stores_finishes_and_reports(up, tmp_path):
    c, log = up
    clip = tmp_path / "clip.mp4"
    subprocess.run([settings.FFMPEG_BIN, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc=size=160x120:rate=10:duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip)],
                   check=True)
    data = clip.read_bytes()
    t = link_token(len(data))
    url = f"/api/v1/field/uploads/{FU}"
    half = len(data) // 2
    c.put(url, params={"t": t}, content=data[:half], headers={"Content-Range": f"bytes 0-{half - 1}/{len(data)}"})
    c.put(url, params={"t": t}, content=data[half:])
    r = c.post(f"{url}/complete", params={"t": t})
    assert r.status_code == 200 and r.json()["status"] == "processing"
    assert wait_for(lambda: log["complete"])
    upload_id, fields = log["complete"][0]
    assert upload_id == FU and fields["relpath"] == f"2026-12-06/{EV}/VID 1.mp4"
    assert fields["duration_seconds"] and abs(fields["duration_seconds"] - 2) < 0.5
    assert log["received"] == [len(data)]
    assert (settings.EXTVIDEO_DIR / fields["relpath"]).exists()
    assert not (settings.EXTVIDEO_DIR / "_tmp" / f"{FU}.part").exists()
    assert c.post(f"{url}/complete", params={"t": t}).json()["status"] == "processing"  # repeat is harmless


def test_not_a_video_is_refused_and_reported(up):
    c, log = up
    t = link_token(8)
    url = f"/api/v1/field/uploads/{FU}"
    c.put(url, params={"t": t}, content=b"notvideo")
    assert c.post(f"{url}/complete", params={"t": t}).status_code == 200
    assert wait_for(lambda: log["fail"])
    assert "readable video" in log["fail"][0] or "no video" in log["fail"][0]
    assert not (settings.EXTVIDEO_DIR / "2026-12-06" / EV).exists()


def test_signed_links_when_media_auth_on(up, monkeypatch):
    c, _ = up
    monkeypatch.setattr(settings, "MEDIA_AUTH", True)
    monkeypatch.setattr(settings, "MEDIA_TOKEN_SECRET", SECRET)
    url = f"/api/v1/field/uploads/{FU}"
    assert c.put(url, params={"t": link_token(4, secret="wrong")}, content=b"ab").status_code == 401
    assert c.put(url, params={"t": link_token(4, secret=SECRET)}, content=b"ab").status_code == 200
