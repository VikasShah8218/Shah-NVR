"""F-024 (docs/TEST_REPORT_FIX_PLAN.md C): a camera's saved password is never sent to a new stream host unless it is
entered again; optional camera networks (CAMERA_ALLOWED_NETS). Real app on in-memory SQLite."""

import pytest
from fastapi.testclient import TestClient

from settings.settings import settings

CAM = "rtsp://192.168.1.241:554/axis-media/media.amp?resolution=1920x1080"


@pytest.fixture
def c(monkeypatch):
    import main

    monkeypatch.setattr(settings, "CAMERA_ALLOWED_NETS", "")
    with TestClient(main.app) as client:
        yield client


def _camera(c, password="S3cret", url=CAM):
    body = {"name": "Axis", "username": "root", "streams": [{"profile": "main", "source_url": url}]}
    if password:
        body["password"] = password
    r = c.post("/api/v1/cameras", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _saved_password(c, cid):
    from app.cameras.models import Camera

    return c.portal.call(lambda: Camera.get(id=cid)).password


def test_same_host_edits_need_no_password(c):
    cid = _camera(c)
    r = c.patch(f"/api/v1/cameras/{cid}/streams/main",
                json={"source_url": "rtsp://192.168.1.241:8554/axis-media/media.amp?resolution=1280x720"})
    assert r.status_code == 200, r.text
    r = c.post(f"/api/v1/cameras/{cid}/streams", json={"profile": "sub", "source_url": "rtsp://192.168.1.241/sub"})
    assert r.status_code == 201, r.text


def test_new_host_needs_the_password_again(c):
    cid = _camera(c)
    attacker = "rtsp://10.9.9.9:554/x"
    r = c.patch(f"/api/v1/cameras/{cid}/streams/main", json={"source_url": attacker})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "credentials_required"
    assert c.get(f"/api/v1/cameras/{cid}").json()["streams"][0]["source_url"] == CAM  # unchanged
    r = c.post(f"/api/v1/cameras/{cid}/streams", json={"profile": "sub", "source_url": attacker})
    assert r.status_code == 409

    r = c.patch(f"/api/v1/cameras/{cid}/streams/main", json={"source_url": attacker, "password": "N3w"})
    assert r.status_code == 200 and "password" not in r.json()
    assert _saved_password(c, cid) == "N3w"
    # a login written in the URL itself is the caller's own: allowed
    r = c.patch(f"/api/v1/cameras/{cid}/streams/main", json={"source_url": "rtsp://u:p@10.8.8.8/y"})
    assert r.status_code == 200


def test_camera_without_password_and_onvif_host_are_known(c):
    cid = _camera(c, password=None)
    assert c.patch(f"/api/v1/cameras/{cid}/streams/main", json={"source_url": "rtsp://10.1.1.1/x"}).status_code == 200

    from app.cameras.models import Camera

    cid2 = _camera(c)
    c.portal.call(lambda: Camera.filter(id=cid2).update(onvif_host="192.168.1.250"))
    r = c.patch(f"/api/v1/cameras/{cid2}/streams/main", json={"source_url": "rtsp://192.168.1.250/ch1"})
    assert r.status_code == 200  # the device's own ONVIF address


def test_audit_keeps_old_and_new_host(c):
    cid = _camera(c)
    c.patch(f"/api/v1/cameras/{cid}/streams/main", json={"source_url": "rtsp://10.9.9.9/x"})
    c.patch(f"/api/v1/cameras/{cid}/streams/main", json={"source_url": "rtsp://10.9.9.9/x", "password": "p"})
    from app.audit.models import AuditEvent

    rows = c.portal.call(lambda: AuditEvent.filter(path=f"/api/v1/cameras/{cid}/streams/main").order_by("id")
                         .values_list("status", "detail"))
    assert rows[-2] == ("failed", {"old_host": "192.168.1.241", "new_host": "10.9.9.9", "http_status": 409})
    assert rows[-1] == ("ok", {"old_host": "192.168.1.241", "new_host": "10.9.9.9"})
    assert "p" not in str(rows[-1][1].values())


def test_camera_networks(c, monkeypatch):
    monkeypatch.setattr(settings, "CAMERA_ALLOWED_NETS", "192.168.1.0/24")
    cid = _camera(c)
    r = c.patch(f"/api/v1/cameras/{cid}/streams/main", json={"source_url": "rtsp://10.0.0.5/x", "password": "p"})
    assert r.status_code == 422
    r = c.post("/api/v1/cameras", json={"name": "Out", "streams": [{"profile": "main", "source_url": "rtsp://10.0.0.5/x"}]})
    assert r.status_code == 422
    assert c.patch(f"/api/v1/cameras/{cid}/streams/main",
                   json={"source_url": "rtsp://192.168.1.99/x", "password": "p"}).status_code == 200
