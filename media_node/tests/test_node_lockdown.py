"""docs/TEST_REPORT_FIX_PLAN.md B (test report F-028 / F-064): no camera passwords on the node's pages, and no "*" CORS
on a secured node (API and MediaMTX HLS / WebRTC)."""

import pytest
from fastapi.testclient import TestClient

from app.node.utils import runtime
from app.nodeauth import service as na
from settings.settings import settings
from utilities.redact import mask_assignment, mask_url, redact_line

ASSIGNMENT = {
    "camera_id": 3, "camera_name": "Gate", "generation": 1,
    "streams": [{"profile": "main", "path_name": "cam-3/main", "record": True, "rtsp_transport": "tcp",
                 "source_url": "rtsp://admin:S3cret%40x@192.168.1.241:554/axis-media/media.amp?fps=30"}],
    "onvif_host": "192.168.1.241", "onvif_port": 80,
    "onvif_events": {"kinds": ["motion"], "username": "admin", "password": "S3cret@x"},
}


def test_mask_helpers():
    assert mask_url("rtsp://u:p@h:554/x?y=1") == "rtsp://***@h:554/x?y=1"
    assert mask_url("rtsp://h/x") == "rtsp://h/x"
    assert mask_url("rtsp://user@h/x") == "rtsp://***@h/x"
    line = 'ERR [path cam-3] [RTSP source] dial "rtsp://admin:pw@10.0.0.5:554/a": timeout, also http://x:y@h/z'
    assert redact_line(line) == 'ERR [path cam-3] [RTSP source] dial "rtsp://***@10.0.0.5:554/a": timeout, also http://***@h/z'
    out = mask_assignment(ASSIGNMENT)
    assert "S3cret" not in str(out) and out["streams"][0]["source_url"].startswith("rtsp://***@192.168.1.241:554/")
    assert out["onvif_events"]["password"] == "***" and out["onvif_events"]["kinds"] == ["motion"]
    assert ASSIGNMENT["streams"][0]["source_url"].startswith("rtsp://admin:")  # the node's own copy is untouched


@pytest.fixture
def node(monkeypatch):
    import main

    monkeypatch.setattr(settings, "MEDIA_AUTH", False)
    monkeypatch.setattr(settings, "NODE_AUTH", "off")
    monkeypatch.setattr(na.state, "key", None)
    monkeypatch.setattr(runtime, "assignments", {3: ASSIGNMENT})
    return TestClient(main.app, client=("127.0.0.1", 5000))  # a program on the node PC: no token needed


def test_assignments_and_logs_never_show_passwords(node, monkeypatch):
    r = node.get("/api/v1/assignments")
    assert r.status_code == 200 and "S3cret" not in r.text and "***@192.168.1.241" in r.text
    from utilities.logbuffer import log_buffer

    monkeypatch.setattr(log_buffer, "tail", lambda n: ["pull rtsp://admin:S3cret@192.168.1.241/x failed"])
    r = node.get("/api/v1/logs")
    assert r.status_code == 200 and "S3cret" not in r.text and "rtsp://***@192.168.1.241/x" in r.text


def test_cors_star_only_on_an_open_node(node, monkeypatch):
    evil, web = "http://evil.example", "http://192.168.1.3:5180"
    monkeypatch.setattr(settings, "CORS_ORIGINS", f"*,{web}")
    acao = lambda origin: node.get("/api/v1/ping", headers={"Origin": origin}).headers.get("access-control-allow-origin")  # noqa: E731
    assert acao(evil) == evil  # open dev node: "*" as before (echoed)
    for secure in ("media_auth", "key"):
        if secure == "media_auth":
            monkeypatch.setattr(settings, "MEDIA_AUTH", True)
        else:
            monkeypatch.setattr(settings, "MEDIA_AUTH", False)
            monkeypatch.setattr(na.state, "key", "k" * 64)
        assert acao(evil) is None
        assert acao(web) == web
        assert na.cors_origins() == [web]


def test_mediamtx_origins_follow_the_node(monkeypatch):
    from app.mediamtx.utils import render_config

    monkeypatch.setattr(na.state, "key", None)
    monkeypatch.setattr(settings, "MEDIA_AUTH", False)
    monkeypatch.setattr(settings, "CORS_ORIGINS", "*")
    cfg = render_config()
    assert 'hlsAllowOrigins: ["*"]' in cfg and 'webrtcAllowOrigins: ["*"]' in cfg
    monkeypatch.setattr(settings, "MEDIA_AUTH", True)
    monkeypatch.setattr(settings, "MEDIA_TOKEN_SECRET", "s" * 40)
    monkeypatch.setattr(settings, "CORS_ORIGINS", "*,http://192.168.1.3:5180")
    cfg = render_config()
    assert 'hlsAllowOrigins: ["http://192.168.1.3:5180"]' in cfg and 'webrtcAllowOrigins: ["http://192.168.1.3:5180"]' in cfg
