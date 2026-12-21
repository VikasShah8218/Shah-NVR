"""docs/SECURITY_HARDENING_PLAN.md on the node: P1 fail closed, P2 ONVIF targets + snapshot (assessment C4)."""

import asyncio
import os
from datetime import date, timedelta

import httpx
import pytest

from app.nodeauth import service as na
from app.onvif import services
from app.onvif.targets import BadTarget, check_target, check_url
from settings.settings import settings


# ---------------------------------------------------------------- P1


@pytest.mark.parametrize("configured,media_auth,until,expected", [
    ("off", False, "", "off"),                        # dev: unchanged
    ("off", True, "", "enforce"),                     # secured site: never open
    ("log", True, "", "enforce"),                     # log without a window
    ("log", True, "+3", "log"),                       # inside the rollout window
    ("log", True, "+30", "enforce"),                  # window too long
    ("log", True, "-1", "enforce"),                   # window over
    ("enforce", True, "", "enforce"),
])
def test_effective_mode(monkeypatch, configured, media_auth, until, expected):
    monkeypatch.setattr(settings, "NODE_AUTH", configured)
    monkeypatch.setattr(settings, "MEDIA_AUTH", media_auth)
    monkeypatch.setattr(settings, "NODE_AUTH_LOG_UNTIL",
                        (date.today() + timedelta(days=int(until))).isoformat() if until else "")
    assert na.mode() == expected


# ---------------------------------------------------------------- P2 targets


@pytest.fixture
def secured(monkeypatch):
    monkeypatch.setattr(settings, "MEDIA_AUTH", True)
    monkeypatch.setattr(settings, "ONVIF_ALLOW_LOOPBACK", False)
    monkeypatch.setattr(settings, "ONVIF_ALLOWED_NETS", "")


@pytest.mark.parametrize("host,port", [
    ("127.0.0.1", 9997),       # the assessment's proof: MediaMTX API through the node
    ("127.0.0.1", 80),         # loopback at all on a secured node
    ("169.254.169.254", 80),   # link-local / metadata
    ("0.0.0.0", 80),
    ("239.255.255.250", 3702),
])
def test_bad_targets_refused(secured, host, port):
    with pytest.raises(BadTarget):
        check_target(host, port)


def test_camera_target_allowed(secured):
    check_target("192.168.1.241", 80)


def test_loopback_allowed_for_dev_but_never_node_ports(monkeypatch):
    monkeypatch.setattr(settings, "MEDIA_AUTH", False)
    check_target("127.0.0.2", 8655)  # tools/onvif_simulator.py
    with pytest.raises(BadTarget):
        check_target("127.0.0.1", settings.MEDIAMTX_API_PORT)
    with pytest.raises(BadTarget):
        check_target("127.0.0.1", settings.PORT)


def test_allowed_nets(secured, monkeypatch):
    monkeypatch.setattr(settings, "ONVIF_ALLOWED_NETS", "192.168.1.0/24, 10.20.0.0/16")
    check_target("192.168.1.241", 80)
    with pytest.raises(BadTarget):
        check_target("192.168.2.5", 80)


def test_xaddr_must_stay_on_the_device(secured):
    check_url("http://192.168.1.241/onvif/device_service", "192.168.1.241")
    for bad in ("http://127.0.0.1:9997/v3/paths/list", "http://192.168.1.9/onvif/device_service",
                "file:///etc/passwd", "http://u:p@192.168.1.241/x"):
        with pytest.raises(BadTarget):
            check_url(bad, "192.168.1.241")


def test_snapshot_route_refuses_assessment_payload(secured):
    from fastapi.testclient import TestClient
    from main import app

    body = {"host": "127.0.0.1", "port": 9997, "username": "", "password": "",
            "uri": "http://127.0.0.1:9997/v3/paths/list"}
    from app.nodeauth.service import require_central
    app.dependency_overrides[require_central] = lambda: None
    try:
        r = TestClient(app).post("/api/v1/onvif/snapshot", json=body)
    finally:
        app.dependency_overrides.clear()
    assert r.status_code == 400 and r.json()["detail"]["code"] == "bad_target"


# ---------------------------------------------------------------- P2 snapshot


def _device(handler, monkeypatch, snap="http://192.168.1.241/jpg/image.jpg"):
    dev = services.OnvifDevice("192.168.1.241", 80)
    dev._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def profiles():
        return [{"token": "p0", "snapshot": snap}]

    monkeypatch.setattr(dev, "profiles", profiles)
    return dev


def test_snapshot_only_advertised_uri(secured, monkeypatch):
    dev = _device(lambda r: httpx.Response(200, content=b"x", headers={"content-type": "image/jpeg"}), monkeypatch)
    with pytest.raises(BadTarget):
        asyncio.run(dev.snapshot("http://192.168.1.241:9997/v3/paths/list"))  # same host, not advertised
    data, ctype = asyncio.run(dev.snapshot("http://192.168.1.241/jpg/image.jpg"))
    assert data == b"x" and ctype == "image/jpeg"


def test_snapshot_must_be_a_picture(secured, monkeypatch):
    dev = _device(lambda r: httpx.Response(200, json={"items": []}), monkeypatch)
    with pytest.raises(services.Fault):
        asyncio.run(dev.snapshot("http://192.168.1.241/jpg/image.jpg"))


def test_snapshot_does_not_follow_redirects(secured, monkeypatch):
    dev = _device(lambda r: httpx.Response(302, headers={"location": "http://127.0.0.1:9997/"}), monkeypatch)
    with pytest.raises(services.Fault):
        asyncio.run(dev.snapshot("http://192.168.1.241/jpg/image.jpg"))


# ---------------------------------------------------------------- P8


def test_inside_refuses_escapes(tmp_path):
    from utilities.common import OutsideRoot, inside

    assert inside(tmp_path, "cam-1/main/2026/a.mp4") == tmp_path / "cam-1/main/2026/a.mp4"
    bad_paths = ["../x.mp4", "cam/../../x", "/etc/passwd", ""]
    if os.name == "nt":  # drive letters and UNC shares are only absolute on Windows; on Linux they are plain names
        bad_paths += ["C:/Windows/win.ini", "\\\\server\\share\\x"]
    for bad in bad_paths:
        with pytest.raises(OutsideRoot):
            inside(tmp_path, bad)


def test_read_helpers_refuse_escapes(tmp_path):
    from app.recordings.services import file_exists, read_slice
    from utilities.common import OutsideRoot

    (tmp_path.parent / "secret.txt").write_text("x")
    assert file_exists(tmp_path, "../secret.txt") is False
    with pytest.raises(OutsideRoot):
        read_slice(tmp_path, "../secret.txt", 0, 1)
