"""F-045 / F-063 (docs/TEST_REPORT_FIX_PLAN.md A): a lone surrogate or NUL anywhere in a request is refused before any
route code runs, so nothing is saved and the camera API keeps working. Real app on in-memory SQLite."""

import json

import pytest
from fastapi.testclient import TestClient

from utilities.text_guard import bad_text

STREAM = [{"profile": "main", "source_url": "rtsp://1.2.3.4/x", "record": True}]
LONE = '{"description": "\\ud800"}'  # the JSON text the tester sent: Python's json keeps the lone surrogate


@pytest.fixture
def c(monkeypatch):
    import main
    from app.extapi import services
    from settings.settings import settings

    monkeypatch.setattr(settings, "MEDIA_TOKEN_SECRET", "s" * 40)
    services._buckets.clear()
    with TestClient(main.app) as client:
        yield client


def _camera(c, name="Cam"):
    r = c.post("/api/v1/cameras", json={"name": name, "streams": STREAM})
    assert r.status_code == 201, r.text
    return r.json()


def _patch_raw(c, path, raw):
    return c.patch(path, content=raw.encode(), headers={"content-type": "application/json"})


def test_bad_text_walker():
    assert bad_text({"a": [1, {"b": "ok"}, "x\ud800"]}) == ("a", 2)
    assert bad_text({"a\x00": 1}) == ("a\ufffd",)  # the bad key is in the location: made safe to send back
    assert bad_text(["fine", "नमस्ते", "😀"]) is None  # Hindi, emoji (a valid pair) pass
    assert bad_text("a\x00b") == ()


def test_lone_surrogate_patch_refused_and_api_keeps_working(c):
    cam = _camera(c)
    r = _patch_raw(c, f"/api/v1/cameras/{cam['id']}", LONE)
    assert r.status_code == 422, r.text
    err = r.json()["detail"][0]
    assert err["type"] == "string_bad_character" and err["loc"] == ["body", "description"]
    assert c.get(f"/api/v1/cameras/{cam['id']}").json()["description"] in (None, "")
    assert c.get("/api/v1/cameras").status_code == 200
    assert c.get("/api/v1/nodes").status_code == 200


def test_nul_in_body_nested_and_query_refused(c):
    r = c.post("/api/v1/cameras", content=json.dumps({"name": "N\u0000", "streams": STREAM}).encode(),
               headers={"content-type": "application/json"})
    assert r.status_code == 422 and r.json()["detail"][0]["loc"] == ["body", "name"]
    raw = '{"name": "ok", "streams": [{"profile": "main", "source_url": "rtsp://h/\\udc00", "record": true}]}'
    r = c.post("/api/v1/cameras", content=raw.encode(), headers={"content-type": "application/json"})
    assert r.status_code == 422 and r.json()["detail"][0]["loc"] == ["body", "streams", 0, "source_url"]
    assert c.get("/api/v1/cameras", params={"q": "a\x00b"}).status_code == 422
    assert c.get("/api/v1/cameras").json()["total"] == 0  # nothing was created


def test_normal_unicode_still_accepted(c):
    cam = _camera(c, "मुख्य द्वार 😀")
    r = c.patch(f"/api/v1/cameras/{cam['id']}", json={"description": "Gate — नमस्ते 😀"})
    assert r.status_code == 200 and r.json()["description"] == "Gate — नमस्ते 😀"


def test_external_api_answers_400(c):
    r = c.post("/api/v1/api-clients", json={"name": "Preksha", "all_cameras": True})
    key = r.json()["api_key"]
    r = c.get("/api/ext/v1/cameras", params={"q": "x\x00"}, headers={"X-API-Key": key})
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_request"


def test_camera_update_second_line(c):
    """Even if a bad value got past the request check (e.g. built in code), update_camera refuses it before saving."""
    from fastapi.exceptions import RequestValidationError

    from app.cameras import router as cam_router
    from app.cameras.schemas import CameraUpdate

    cam = _camera(c)
    body = CameraUpdate.model_construct(description="x\ud800")
    body.model_fields_set.add("description")
    with pytest.raises(RequestValidationError):
        c.portal.call(lambda: cam_router.update_camera(cam["id"], body))
    assert c.get(f"/api/v1/cameras/{cam['id']}").status_code == 200


def test_bad_key_gives_422_not_500(c):
    """Found live on shah-ho-1: a lone surrogate in a JSON *key* was echoed in `loc`, and the 422 itself failed to encode."""
    r = c.post("/api/v1/auth/refresh", content=b'{"\\udfff": "x", "ok\\u0000": 1}',
                    headers={"Content-Type": "application/json"})
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"] == ["body", "\ufffd"]
