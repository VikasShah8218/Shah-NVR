"""Signed media links on the node (docs/ESSI-Service-doc/40_EXTERNAL_STREAM_API_PLAN.md §6): the MediaMTX hook
decision, recorded media / export checks, sticky recorded viewing past expiry, the revoked list, the config block."""

import time

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.mediaauth import service, tokens
from app.mediamtx.utils import render_config
from settings.settings import settings

SECRET = "n" * 40


@pytest.fixture(autouse=True)
def media_auth_on(monkeypatch):
    monkeypatch.setattr(settings, "MEDIA_AUTH", True)
    monkeypatch.setattr(settings, "MEDIA_TOKEN_SECRET", SECRET)
    monkeypatch.setattr(settings, "MEDIA_TOKEN_SECRET_OLD", "")
    service.state.revoked = {}
    service.state.sticky.clear()
    service.state.sticky_payload.clear()
    yield


def tok(kind="live", camera=12, profile="main", ttl=60, subject="a:3", now=None, **extra):
    return tokens.make(SECRET, subject, kind, camera, ttl, profile, now=now, **extra)[0]


def hook(**body):
    base = {"user": "", "password": "", "token": "", "ip": "192.168.1.50", "action": "read", "path": "cam-12/main",
            "protocol": "hls", "id": "x", "query": ""}
    return service.mtx_decision({**base, **body})


def test_hook_decisions():
    t = tok()
    assert hook(query=f"t={t}")[0]
    assert hook(query=f"cookieCheck=1&t={t}")[0]  # MediaMTX 1.21 HLS redirect adds cookieCheck
    assert hook(token=t, protocol="webrtc")[0]  # Authorization: Bearer
    assert hook(user="t", password=t, protocol="rtsp")[0]  # rtsp://t:<token>@host/...
    assert not hook()[0]  # no token
    assert not hook(query=f"t={t}", path="cam-13/main")[0]  # another camera
    assert not hook(query=f"t={t}", path="cam-12/sub")[0]  # another stream
    assert hook(query=f"t={tok(profile='*')}", path="cam-12/sub")[0]
    assert not hook(query=f"t={tok(kind='rec')}")[0]  # recorded token cannot open live
    assert not hook(query=f"t={tok(ttl=-1)}")[0]  # expired
    assert not hook(query=f"t={t}", action="publish")[0]
    assert hook(ip="127.0.0.1")[0]  # this PC (ONVIF RTSP proxy, local tools)
    assert hook(action="api", ip="1.2.3.4")[0]
    assert not hook(query=f"t={t}", path="other")[0]
    service.state.revoked = {"a:3": int(time.time()) + 5}
    assert not hook(query=f"t={t}")[0]  # issued before the not-before
    service.state.revoked = {"a:3": 4102444800}
    assert not hook(query=f"t={t}")[0]  # client disabled / deleted


def test_old_secret_accepted_during_change(monkeypatch):
    t = tok()
    monkeypatch.setattr(settings, "MEDIA_TOKEN_SECRET", "z" * 40)
    assert not hook(query=f"t={t}")[0]
    monkeypatch.setattr(settings, "MEDIA_TOKEN_SECRET_OLD", SECRET)
    assert hook(query=f"t={t}")[0]


def _req(path="/api/v1/media/x/part/1.m4s", query="", host="192.168.1.50"):
    return Request({"type": "http", "method": "GET", "path": path, "query_string": query.encode(), "headers": [],
                    "client": (host, 5000)})


def test_recorded_media_require_and_sticky(monkeypatch):
    now = time.time()
    t = tok(kind="rec", camera=7, profile="*", ttl=30, now=now - 10)  # valid for 20 more seconds
    service.require("rec", 7, sticky=True, request=_req(query=f"t={t}"))
    with pytest.raises(HTTPException) as e:
        service.require("rec", 8, sticky=True, request=_req(query=f"t={t}"))
    assert e.value.status_code == 401
    with pytest.raises(HTTPException):
        service.require("rec", 7, sticky=True, request=_req())
    service.require("rec", 7, sticky=True, request=_req(host="127.0.0.1"))  # this PC

    # the token expires while the viewing continues: still allowed (same token, camera, IP)
    real = time.time
    monkeypatch.setattr(tokens.time, "time", lambda: real() + 60)
    service.require("rec", 7, sticky=True, request=_req(query=f"t={t}"))
    with pytest.raises(HTTPException):  # another IP with the copied link
        service.require("rec", 7, sticky=True, request=_req(query=f"t={t}", host="10.0.0.9"))
    # a new viewing with the expired link (never seen) is refused
    t2 = tok(kind="rec", camera=7, ttl=30, now=now - 10, subject="a:4")
    with pytest.raises(HTTPException):
        service.require("rec", 7, sticky=True, request=_req(query=f"t={t2}"))
    # a long pause ends the viewing
    key = service._key(t, 7, "192.168.1.50")
    first, _ = service.state.sticky[key]
    service.state.sticky[key] = (first, time.monotonic() - settings.HLS_STICKY_IDLE_SECONDS - 1)
    with pytest.raises(HTTPException):
        service.require("rec", 7, sticky=True, request=_req(query=f"t={t}"))


def test_sticky_viewing_ends_on_revoke(monkeypatch):
    t = tok(kind="rec", camera=7, ttl=30)
    service.require("rec", 7, sticky=True, request=_req(query=f"t={t}"))
    real = time.time
    monkeypatch.setattr(tokens.time, "time", lambda: real() + 60)
    service.require("rec", 7, sticky=True, request=_req(query=f"t={t}"))
    service.apply_central({"revoked": {"a:3": 4102444800}, "secret_fp": tokens.fingerprint(SECRET)})
    with pytest.raises(HTTPException):
        service.require("rec", 7, sticky=True, request=_req(query=f"t={t}"))


def test_off_means_open(monkeypatch):
    monkeypatch.setattr(settings, "MEDIA_AUTH", False)
    service.require("rec", 7, sticky=True, request=_req())
    assert "authMethod" not in render_config()


def test_config_block_and_heartbeat_report():
    config = render_config()
    assert "authMethod: http" in config
    assert f"authHTTPAddress: http://127.0.0.1:{settings.PORT}/internal/mtx/auth" in config
    assert config.index("authMethod") < config.index("pathDefaults")
    r = service.report()
    assert r["enabled"] is True and r["secret_fp"] == tokens.fingerprint(SECRET)


def test_export_file_and_hook_routes(tmp_path, monkeypatch):
    from app.exports import router as export_router
    from app.mediaauth.router import router as hook_router

    job = "0b0f3d58-6c1a-4b5e-9f1e-1a2b3c4d5e6f"
    (tmp_path / job).mkdir()
    (tmp_path / job / "output.mp4").write_bytes(b"mp4")
    monkeypatch.setattr(export_router, "EXPORT_DIR", tmp_path)
    app = FastAPI()
    app.include_router(export_router.router)
    app.include_router(hook_router)
    with TestClient(app) as c:
        assert c.get(f"/api/v1/exports/{job}/file").status_code == 401
        good = tok(kind="clip", camera=1, x=job)
        assert c.get(f"/api/v1/exports/{job}/file", params={"t": good}).content == b"mp4"
        other = tok(kind="clip", camera=1, x="another")
        assert c.get(f"/api/v1/exports/{job}/file", params={"t": other}).status_code == 401
        # the hook answers only MediaMTX on this PC ("testclient" is not loopback)
        assert c.post("/internal/mtx/auth", json={"action": "read"}).status_code == 404
        monkeypatch.setattr("app.mediaauth.router.is_loopback", lambda ip: True)
        body = {"ip": "192.168.1.50", "action": "read", "path": "cam-12/main", "query": f"t={tok()}"}
        assert c.post("/internal/mtx/auth", json=body).status_code == 200
        assert c.post("/internal/mtx/auth", json={**body, "query": ""}).status_code == 401


def test_token_file_matches_central():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    assert (root / "media_node/app/mediaauth/tokens.py").read_text(encoding="utf-8") == \
        (root / "central_manager/app/extapi/tokens.py").read_text(encoding="utf-8")
