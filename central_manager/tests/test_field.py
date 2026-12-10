"""Field Streams + Satark adapter (docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md): join-or-create, mobile cameras,
liveness from node reports, report -> GIS, relayed uploads, the analytics queue, and the reference VMS contract the
Satark app / relay use (VMS_INTEGRATION.md). Real app on in-memory SQLite; nodes, GIS and VA are respx mocks."""

import base64
import json
import os
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

NODE = "http://10.0.0.5:7100"
WEBRTC = "http://10.0.0.5:8889"
GIS = "https://gis.test"
VA = "https://va.test"
AUTH = "https://auth.test"
SATARK_PASSWORD = "relay-password-for-tests"


@pytest.fixture
def c(monkeypatch):
    import main
    from app.field import services
    from app.satark import auth
    from settings.settings import settings

    for k, v in {"FIELD_ENABLED": True, "EXTVIDEO_ENABLED": True, "SATARK_COMPAT_ENABLED": True,
                 "SATARK_AUTH_MODE": "login", "SATARK_USERNAME": "satark",
                 "SATARK_PASSWORD_HASH": auth.hash_password(SATARK_PASSWORD, iterations=1000),
                 "GIS_ENABLED": True, "GIS_BASE_URL": GIS, "GIS_API_KEY": "gis-key",
                 "VA_ENABLED": False, "VA_BASE_URL": VA, "VA_AUTH_URL": AUTH, "VA_USERNAME": "svc",
                 "VA_PASSWORD": "pw", "MEDIA_AUTH": False}.items():
        monkeypatch.setattr(settings, k, v)

    async def no_poke(node_id):
        return None
    monkeypatch.setattr(services, "_poke_node", no_poke)
    with TestClient(main.app) as client:
        yield client


def run(c, coro_fn, *args):
    return c.portal.call(coro_fn, *args)


def setup_world(c, gis=True, va=True, max_streams=None):
    """A healthy node + the satark API client (publish). Returns (node_id, client_id, api_key)."""
    async def make():
        from app.extapi import keys
        from app.extapi.models import ApiClient
        from app.nodes.models import MediaNode, NodeState
        from utilities.common import utcnow
        n = await MediaNode.create(name=f"n{uuid4().hex[:6]}", api_url=NODE, media_host="10.0.0.5",
                                   state=NodeState.ACTIVE, last_heartbeat_at=utcnow(),
                                   metrics={"extvideo": {"enabled": True, "free_bytes": 10 ** 12}})
        key, prefix, key_hash = keys.new_key()
        cl = await ApiClient.create(name="satark", key_prefix=prefix, key_hash=key_hash, capabilities=["publish"],
                                    max_streams=max_streams,
                                    field_options={"gis": gis, "va": va, "source_label": "Satark",
                                                   "va_modes": ["anpr"], "generated_by": "SATARK",
                                                   "retention_days": 30})
        return n.id, cl.id, key
    return run(c, make)


def h(key):
    return {"X-API-Key": key}


def report_body(**kw):
    body = {"purpose": "patrol", "require_analytics": True, "location_lat": 33.73, "location_lon": 75.15,
            "location_text": "Bridge road", "district": "AN", "district_name": "Anantnag", "landmark": "Old bridge",
            "analytics_types": ["anpr", "face"], "notes": "white car", "camera_name": "user_42_1733470000",
            "user_id": 42, "username": "Officer Rao", "start_time": 1733470000.5}
    body.update(kw)
    return body


def status_report(c, node_id, camera_id, status):
    r = c.post(f"/internal/v1/nodes/{node_id}/stream-status",
               json={"items": [{"camera_id": camera_id, "profile": "main", "status": status, "detail": None,
                                "bytes_received": 0}]})
    assert r.status_code == 204, r.text


def broadcast(c, public_id):
    r = c.get(f"/api/v1/field/broadcasts/{public_id}")
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- native API, mobile camera, publish token

def test_native_session_makes_mobile_camera_and_signed_publish_urls(c):
    node_id, _, key = setup_world(c)
    r = c.post("/api/field/v1/sessions", json={"label": "phone1", "deviceId": "TP1A.220624", "deviceName": "Pixel"},
               headers=h(key))
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["session_id"].startswith("ms_") and out["stream_name"] == out["session_id"]
    assert out["state"] == "waiting" and not out["joined"]
    cam = c.get(f"/api/v1/cameras/{out['camera_id']}").json()
    assert cam["kind"] == "mobile" and cam["field_state"] == "waiting" and cam["name"] == "Satark · phone1"
    assert cam["group_path"] == "Mobile · Satark"
    assert out["publish_urls"]["whip"].startswith(f"{WEBRTC}/cam-{out['camera_id']}/main/whip?t=v1.")
    from app.extapi import media
    payload = media.verify(out["publish_token"])
    assert (payload["k"], payload["c"], payload["p"], payload["x"]) == ("pub", out["camera_id"], "main",
                                                                         out["session_id"])

    async def assigned():
        from app.assignments.models import CameraAssignment
        return (await CameraAssignment.get(camera_id=out["camera_id"])).node_id
    assert run(c, assigned) == node_id
    a = c.get("/internal/v1/nodes/%d/assignments" % node_id).json()
    stream = a["cameras"][0]["streams"][0]
    assert stream["source_url"] == "publisher" and stream["record"] is True


def test_client_without_publish_capability_is_refused(c):
    setup_world(c)

    async def viewer():
        from app.extapi import keys
        from app.extapi.models import ApiClient
        key, prefix, key_hash = keys.new_key()
        await ApiClient.create(name="viewer", key_prefix=prefix, key_hash=key_hash)
        return key
    key = run(c, viewer)
    assert c.post("/api/field/v1/sessions", json={}, headers=h(key)).status_code == 403
    assert c.post("/api/field/v1/sessions", json={}).status_code == 401


def test_reconnect_joins_but_a_live_broadcast_is_never_joined(c):
    node_id, _, key = setup_world(c)
    dev = {"label": "phone1", "deviceId": "SAME.BUILD.ID", "deviceName": "Phone"}
    first = c.post("/api/field/v1/sessions", json=dev, headers=h(key)).json()
    second = c.post("/api/field/v1/sessions", json=dev, headers=h(key)).json()  # waiting: a reconnect
    assert second["joined"] and second["broadcast_id"] == first["broadcast_id"]
    assert second["camera_id"] == first["camera_id"] and second["session_id"] != first["session_id"]
    status_report(c, node_id, first["camera_id"], "RECORDING")
    assert broadcast(c, first["broadcast_id"])["state"] == "live"
    other = c.post("/api/field/v1/sessions", json=dev, headers=h(key)).json()  # another phone, same Build.ID
    assert not other["joined"] and other["broadcast_id"] != first["broadcast_id"]
    detail = broadcast(c, first["broadcast_id"])
    assert [s["release_reason"] for s in detail["sessions"]] == ["replaced", None]


def test_liveness_drop_reconnect_and_timeouts(c, monkeypatch):
    node_id, _, key = setup_world(c)
    s = c.post("/api/field/v1/sessions", json={"label": "p", "deviceId": "d"}, headers=h(key)).json()
    status_report(c, node_id, s["camera_id"], "RECORDING")
    status_report(c, node_id, s["camera_id"], "CONNECTING")
    b = broadcast(c, s["broadcast_id"])
    assert b["state"] == "reconnecting" and b["drops"] == 1
    assert c.get(f"/api/v1/cameras/{s['camera_id']}").json()["field_state"] == "reconnecting"
    again = c.post("/api/field/v1/sessions", json={"label": "p", "deviceId": "d"}, headers=h(key)).json()
    assert again["broadcast_id"] == s["broadcast_id"]  # the phone's new session continues the same broadcast
    status_report(c, node_id, s["camera_id"], "RECORDING")
    assert broadcast(c, s["broadcast_id"])["state"] == "live"
    status_report(c, node_id, s["camera_id"], "CONNECTING")

    async def age(public_id):
        from app.field.models import FieldBroadcast
        from app.field.services import sweep_tick
        from utilities.common import utcnow
        old = utcnow() - timedelta(seconds=400)
        await FieldBroadcast.filter(public_id=public_id).update(state_changed_at=old, updated_at=old)
        await sweep_tick()
    run(c, age, s["broadcast_id"])
    b = broadcast(c, s["broadcast_id"])
    assert b["state"] == "ended" and b["drops"] == 2


def test_max_streams_limit(c):
    _, _, key = setup_world(c, max_streams=1)
    assert c.post("/api/field/v1/sessions", json={"deviceId": "a"}, headers=h(key)).status_code == 201
    assert c.post("/api/field/v1/sessions", json={"deviceId": "b"}, headers=h(key)).status_code == 429


# ---------------------------------------------------------------- report -> GIS, release

def test_report_names_broadcast_and_registers_gis_with_frigate_body(c):
    node_id, _, key = setup_world(c)
    s = c.post("/api/field/v1/sessions", json={"label": "phone1", "deviceId": "d"}, headers=h(key)).json()
    r = c.post(f"/api/field/v1/sessions/{s['session_id']}/report", json=report_body(), headers=h(key))
    assert r.status_code == 200 and r.json()["camera_name"] == "user_42_1733470000"
    assert c.get(f"/api/v1/cameras/{s['camera_id']}").json()["name"] == "Satark · Officer Rao"
    with respx.mock() as m:
        route = m.post(f"{GIS}/api/v1/cameras").mock(return_value=httpx.Response(201, json={"success": True, "id": 7}))
        from app.field.hooks import hook_tick
        run(c, hook_tick)
    sent = json.loads(route.calls[0].request.content)
    assert route.calls[0].request.headers["x-api-key"] == "gis-key"
    assert sent == {"process_id": "user_42_1733470000", "pole_location": "Officer Rao",
                    "component_type": "Mobile Camera", "source": "satark", "device_type": "SATARK",
                    "latitude": 33.73, "longitude": 75.15, "landmark": "Old bridge", "district": "AN",
                    "region": "AN", "captured_at": 1733470000}
    assert broadcast(c, s["broadcast_id"])["gis_status"] == "done"


def test_gis_failure_backs_off_and_retries(c):
    _, _, key = setup_world(c)
    s = c.post("/api/field/v1/sessions", json={"deviceId": "d"}, headers=h(key)).json()
    c.post(f"/api/field/v1/sessions/{s['session_id']}/report", json=report_body(camera_name=None), headers=h(key))
    with respx.mock() as m:
        m.post(f"{GIS}/api/v1/cameras").mock(return_value=httpx.Response(503))
        from app.field.hooks import hook_tick
        run(c, hook_tick)
    job = broadcast(c, s["broadcast_id"])["jobs"][0]
    assert job["kind"] == "gis" and job["status"] == "pending" and job["attempts"] == 1
    assert job["last_error"] == "GIS answered HTTP 503" and job["process_id"].startswith("user_42_")


def test_delete_before_report_is_a_reconnect_after_report_ends(c):
    _, _, key = setup_world(c)
    s = c.post("/api/field/v1/sessions", json={"deviceId": "d"}, headers=h(key)).json()
    assert c.delete(f"/api/field/v1/sessions/{s['session_id']}", headers=h(key)).status_code == 204
    assert broadcast(c, s["broadcast_id"])["state"] == "waiting"
    s2 = c.post("/api/field/v1/sessions", json={"deviceId": "d"}, headers=h(key)).json()
    assert s2["broadcast_id"] == s["broadcast_id"]
    c.post(f"/api/field/v1/sessions/{s2['session_id']}/report", json=report_body(), headers=h(key))
    assert c.delete(f"/api/field/v1/sessions/{s2['session_id']}", headers=h(key)).status_code == 204
    b = broadcast(c, s["broadcast_id"])
    assert b["state"] == "closed"  # released, no upload running
    assert c.get(f"/api/v1/cameras/{s['camera_id']}").json()["enabled"] is False


# ---------------------------------------------------------------- live stop (plan 55)

def _sweep_after(c, public_id, seconds, sessions_too=True):
    async def go():
        from app.field.models import FieldBroadcast, FieldSession
        from app.field.services import sweep_tick
        from utilities.common import utcnow
        old = utcnow() - timedelta(seconds=seconds)
        b = await FieldBroadcast.get(public_id=public_id)
        await FieldBroadcast.filter(id=b.id).update(state_changed_at=old)
        if sessions_too:
            await FieldSession.filter(broadcast_id=b.id).update(last_heartbeat_at=old, created_at=old)
            await FieldSession.filter(broadcast_id=b.id, released_at__isnull=False).update(released_at=old)
        await sweep_tick()
    run(c, go)


def test_report_stops_the_live_at_once_and_disables_the_camera(c):
    node_id, _, key = setup_world(c)
    s = c.post("/api/field/v1/sessions", json={"deviceId": "d"}, headers=h(key)).json()
    status_report(c, node_id, s["camera_id"], "RECORDING")
    assert broadcast(c, s["broadcast_id"])["state"] == "live"
    c.post(f"/api/field/v1/sessions/{s['session_id']}/report", json=report_body(), headers=h(key))
    b = broadcast(c, s["broadcast_id"])
    assert b["state"] == "ended" and b["end_reason"] == "report"
    cam = c.get(f"/api/v1/cameras/{s['camera_id']}").json()
    assert cam["enabled"] is False and cam["field_state"] == "ended"
    status_report(c, node_id, s["camera_id"], "RECORDING")  # a late node report never reopens it
    assert broadcast(c, s["broadcast_id"])["state"] == "ended"
    r = c.post(f"/api/field/v1/sessions/{s['session_id']}/whip", content=b"v=0", headers={
        **h(key), "Content-Type": "application/sdp"})
    assert r.status_code == 409  # an ended live takes no video
    again = c.post("/api/field/v1/sessions", json={"deviceId": "d"}, headers=h(key)).json()
    assert again["broadcast_id"] != s["broadcast_id"]  # the next live is a new broadcast (same camera: plan 56)
    assert again["camera_id"] == s["camera_id"]


def test_report_does_not_stop_when_switched_off(c, monkeypatch):
    node_id, _, key = setup_world(c)
    from settings.settings import settings
    monkeypatch.setattr(settings, "FIELD_STOP_ON_REPORT", False)
    s = c.post("/api/field/v1/sessions", json={"deviceId": "d"}, headers=h(key)).json()
    status_report(c, node_id, s["camera_id"], "RECORDING")
    c.post(f"/api/field/v1/sessions/{s['session_id']}/report", json=report_body(), headers=h(key))
    assert broadcast(c, s["broadcast_id"])["state"] == "live"


def test_phone_silent_ends_but_heartbeats_keep_a_reconnect(c):
    node_id, _, key = setup_world(c)
    s = c.post("/api/field/v1/sessions", json={"deviceId": "d"}, headers=h(key)).json()
    status_report(c, node_id, s["camera_id"], "RECORDING")
    status_report(c, node_id, s["camera_id"], "CONNECTING")
    _sweep_after(c, s["broadcast_id"], 50, sessions_too=False)  # video gone 50 s, heartbeats still coming
    assert broadcast(c, s["broadcast_id"])["state"] == "reconnecting"
    _sweep_after(c, s["broadcast_id"], 190)  # no heartbeat for 190 s either: Close without the form
    b = broadcast(c, s["broadcast_id"])
    assert b["state"] == "ended" and b["end_reason"] == "heartbeat_lost"
    assert c.get(f"/api/v1/cameras/{s['camera_id']}").json()["enabled"] is False


def test_session_deleted_without_rejoin_ends(c):
    node_id, _, key = setup_world(c)
    s = c.post("/api/field/v1/sessions", json={"deviceId": "d"}, headers=h(key)).json()
    status_report(c, node_id, s["camera_id"], "RECORDING")
    c.delete(f"/api/field/v1/sessions/{s['session_id']}", headers=h(key))
    _sweep_after(c, s["broadcast_id"], 5)  # within the rejoin window: maybe a reconnect
    assert broadcast(c, s["broadcast_id"])["state"] == "live"
    _sweep_after(c, s["broadcast_id"], 40)
    b = broadcast(c, s["broadcast_id"])
    assert b["state"] == "ended" and b["end_reason"] == "released"


def test_operator_end_disables_and_records_reason(c):
    node_id, _, key = setup_world(c)
    s = c.post("/api/field/v1/sessions", json={"deviceId": "d"}, headers=h(key)).json()
    status_report(c, node_id, s["camera_id"], "RECORDING")
    assert c.post(f"/api/v1/field/broadcasts/{s['broadcast_id']}/end").status_code == 200
    b = broadcast(c, s["broadcast_id"])
    assert b["end_reason"] == "operator" and b["state"] in ("ended", "closed")
    assert c.get(f"/api/v1/cameras/{s['camera_id']}").json()["enabled"] is False


# ---------------------------------------------------------------- camera reuse (plan 56)

def test_next_live_of_a_phone_reuses_its_camera(c):
    node_id, _, key = setup_world(c)
    dev = {"label": "phone1", "deviceId": "B1", "deviceName": "Pixel"}
    s = c.post("/api/field/v1/sessions", json=dev, headers=h(key)).json()
    status_report(c, node_id, s["camera_id"], "RECORDING")
    c.post(f"/api/field/v1/sessions/{s['session_id']}/report", json=report_body(), headers=h(key))  # Stop + form
    assert c.get(f"/api/v1/cameras/{s['camera_id']}").json()["enabled"] is False
    s2 = c.post("/api/field/v1/sessions", json=dev, headers=h(key)).json()
    assert s2["broadcast_id"] != s["broadcast_id"] and s2["camera_id"] == s["camera_id"]
    cam = c.get(f"/api/v1/cameras/{s['camera_id']}").json()
    assert cam["enabled"] is True and cam["field_state"] == "waiting" and cam["name"] == "Satark · phone1"
    a = c.get("/internal/v1/nodes/%d/assignments" % node_id).json()
    assert [x["camera_id"] for x in a["cameras"]] == [s["camera_id"]]
    # the first live finishing later (upload done, DELETE) must not disable the camera of the new live
    c.delete(f"/api/field/v1/sessions/{s['session_id']}", headers=h(key))
    assert broadcast(c, s["broadcast_id"])["state"] == "closed"
    cam = c.get(f"/api/v1/cameras/{s['camera_id']}").json()
    assert cam["enabled"] is True and cam["field_state"] == "waiting"
    status_report(c, node_id, s["camera_id"], "RECORDING")
    assert broadcast(c, s2["broadcast_id"])["state"] == "live"
    assert broadcast(c, s["broadcast_id"])["state"] == "closed"


def test_a_live_camera_is_never_reused_and_switch_off_makes_new_ones(c, monkeypatch):
    node_id, _, key = setup_world(c)
    dev = {"label": "p", "deviceId": "SAME"}
    s = c.post("/api/field/v1/sessions", json=dev, headers=h(key)).json()
    status_report(c, node_id, s["camera_id"], "RECORDING")
    other = c.post("/api/field/v1/sessions", json=dev, headers=h(key)).json()  # another phone, same Build.ID
    assert other["camera_id"] != s["camera_id"]
    c.post(f"/api/field/v1/sessions/{s['session_id']}/report", json=report_body(), headers=h(key))
    from settings.settings import settings
    monkeypatch.setattr(settings, "FIELD_REUSE_CAMERAS", False)
    again = c.post("/api/field/v1/sessions", json={"label": "p", "deviceId": "SAME", "deviceName": "x"},
                   headers=h(key)).json()
    assert again["camera_id"] not in (s["camera_id"], other["camera_id"])


def test_retention_keeps_a_reused_camera_until_its_newest_live_is_old(c):
    node_id, _, key = setup_world(c)
    dev = {"deviceId": "R1"}
    s = c.post("/api/field/v1/sessions", json=dev, headers=h(key)).json()
    c.post(f"/api/field/v1/sessions/{s['session_id']}/report", json=report_body(), headers=h(key))
    c.delete(f"/api/field/v1/sessions/{s['session_id']}", headers=h(key))
    s2 = c.post("/api/field/v1/sessions", json=dev, headers=h(key)).json()
    c.post(f"/api/field/v1/sessions/{s2['session_id']}/report", json=report_body(camera_name="user_42_2"),
           headers=h(key))
    c.delete(f"/api/field/v1/sessions/{s2['session_id']}", headers=h(key))
    assert s2["camera_id"] == s["camera_id"]

    async def age(first_days, second_days):
        from app.field import services
        from app.field.models import FieldBroadcast
        from app.cameras.models import Camera
        from utilities.common import utcnow
        now = utcnow()
        await FieldBroadcast.filter(public_id=s["broadcast_id"]).update(closed_at=now - timedelta(days=first_days))
        await FieldBroadcast.filter(public_id=s2["broadcast_id"]).update(closed_at=now - timedelta(days=second_days))
        services._retention_at = None
        await services._retention(now)
        return await Camera.exists(id=s["camera_id"])
    assert run(c, age, 60, 2) is True  # the newest live is recent: keep
    assert run(c, age, 60, 40) is False  # all older than 30 days + 1: gone
    assert broadcast(c, s2["broadcast_id"])["camera_id"] is None


# ---------------------------------------------------------------- Satark adapter: login + sessions

def seal(key_b64: str, fields: dict) -> dict:
    """Satark's vms_auth.py: AES-256-GCM of the JSON, key wrapped with RSA-OAEP-SHA256, all base64."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    pub = serialization.load_der_public_key(base64.b64decode(key_b64))
    aes, iv = AESGCM.generate_key(256), os.urandom(12)
    data = AESGCM(aes).encrypt(iv, json.dumps(fields).encode(), None)
    wrapped = pub.encrypt(aes, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
    return {"key": base64.b64encode(wrapped).decode(), "iv": base64.b64encode(iv).decode(),
            "data": base64.b64encode(data).decode()}


def satark_login(c, password=SATARK_PASSWORD) -> httpx.Response:
    k = c.get("/api/login/key").json()
    return c.post("/api/login", json={"user": "satark", "sealed": seal(k["key"], {"password": password,
                                                                                  "nonce": k["nonce"]})},
                  headers={"X-CSRF-TOKEN": "1"})


CSRF = {"X-CSRF-TOKEN": "1"}


def test_satark_sealed_login_cookie_and_csrf(c):
    setup_world(c)
    assert c.get("/api/version").status_code == 200
    assert c.get("/api/mobile_streams/sessions").status_code == 401
    assert satark_login(c, "wrong").status_code == 401
    r = satark_login(c)
    assert r.status_code == 200 and "frigate_token" in r.cookies
    k = c.get("/api/login/key").json()
    fields = {"password": SATARK_PASSWORD, "nonce": k["nonce"]}
    body = {"user": "satark", "sealed": seal(k["key"], fields)}
    assert c.post("/api/login", json=body).status_code == 200
    assert c.post("/api/login", json={"user": "satark", "sealed": seal(k["key"], fields)}).status_code == 401  # reuse
    assert c.get("/api/mobile_streams/sessions").json() == {"success": True, "sessions": []}
    assert c.post("/api/mobile_streams/sessions", json={"label": "x"}).status_code == 403  # no CSRF header


def test_satark_off_answers_404(c, monkeypatch):
    from settings.settings import settings
    monkeypatch.setattr(settings, "SATARK_COMPAT_ENABLED", False)
    assert c.get("/api/version").status_code == 404
    assert c.get("/api/mobile_streams/sessions").status_code == 404


def test_satark_lan_mode_allow_list(c, monkeypatch):
    setup_world(c)
    from settings.settings import settings
    monkeypatch.setattr(settings, "SATARK_AUTH_MODE", "lan")
    monkeypatch.setattr(settings, "SATARK_ALLOWED_IPS", "10.9.9.9")
    assert c.get("/api/mobile_streams/sessions").status_code == 403  # testclient is not 10.9.9.9
    monkeypatch.setattr(settings, "SATARK_ALLOWED_IPS", "testclient,127.0.0.1")
    monkeypatch.setattr(settings, "SATARK_ALLOWED_IPS", "")
    assert c.get("/api/mobile_streams/sessions").status_code == 200


def test_satark_create_echoes_exactly_and_whip_url_is_null(c):
    setup_world(c)
    satark_login(c)
    sent = {"label": "phone1", "deviceId": "TP1A.220624.014", "deviceName": "SM-A515F"}
    r = c.post("/api/mobile_streams/sessions", json=sent, headers=CSRF)
    assert r.status_code == 201, r.text
    out = r.json()
    assert {k: out[k] for k in sent} == sent
    assert out["whip_url"] is None and out["whep_url"] is None
    assert out["stream_name"] == out["session_id"] and "/" not in out["stream_name"]
    hb = c.post(f"/api/mobile_streams/sessions/{out['session_id']}/heartbeat", headers=CSRF).json()
    assert hb["success"] and hb["session_id"] == out["session_id"]
    listed = c.get("/api/mobile_streams/sessions").json()["sessions"]
    assert [s["session_id"] for s in listed] == [out["session_id"]]


def test_satark_whip_fallback_path_forwards_sdp_to_node(c):
    setup_world(c)
    satark_login(c)
    s = c.post("/api/mobile_streams/sessions", json={"label": "p", "deviceId": "d"}, headers=CSRF).json()
    with respx.mock() as m:
        route = m.post(url__regex=rf"{WEBRTC}/cam-\d+/main/whip").mock(side_effect=[
            httpx.Response(404),  # the node has not added the path yet
            httpx.Response(201, content=b"v=0 answer", headers={"Content-Type": "application/sdp",
                                                               "Location": "/cam-1/main/whip/abc"})])
        r = c.post(f"/api/go2rtc/webrtc?dst={s['stream_name']}", content=b"v=0 offer",
                   headers={"Content-Type": "application/sdp", **CSRF})
    assert r.status_code == 201 and r.content == b"v=0 answer"
    assert r.headers["content-type"].startswith("application/sdp")
    sent = route.calls[-1].request
    assert sent.content == b"v=0 offer" and sent.headers["authorization"].startswith("Bearer v1.")
    assert c.post("/api/go2rtc/webrtc?dst=ms_unknown", content=b"x", headers=CSRF).status_code == 404


# ---------------------------------------------------------------- uploads through the relay + analytics

def _node_upload_mock(m, received):
    """A node that appends what it gets; complete answers processing."""
    state = {"n": 0}

    def put(request):
        offset = int(request.url.params.get("offset"))
        if offset != state["n"]:
            return httpx.Response(409, json={"detail": {"message": "Invalid range", "received_bytes": state["n"]}})
        state["n"] += len(request.content)
        received.append((offset, len(request.content)))
        return httpx.Response(200, json={"success": True, "received_bytes": state["n"]})
    m.put(url__regex=rf"{NODE}/api/v1/field/uploads/fu_[0-9a-f]+").mock(side_effect=put)
    m.post(url__regex=rf"{NODE}/api/v1/field/uploads/fu_[0-9a-f]+/complete").mock(
        side_effect=lambda r: httpx.Response(200, json={"success": True, "status": "processing",
                                                        "received_bytes": state["n"]}))
    return state


def node_finishes(c, node_id, upload_id, size):
    r = c.post(f"/internal/v1/field/uploads/{upload_id}/complete",
               json={"node_id": node_id, "relpath": f"2026-12-06/x/{upload_id}.mp4", "size_bytes": size,
                     "sha256": "a" * 64, "duration_seconds": 12.5, "content_type": "video/mp4"})
    assert r.status_code == 204, r.text


def test_satark_full_loop_relay_upload_without_content_range_then_finalize(c, monkeypatch):
    from app.satark import router as satark_router
    monkeypatch.setattr(satark_router, "ANALYTICS_WAIT_SECONDS", 0)
    node_id, _, _ = setup_world(c)
    satark_login(c)
    s = c.post("/api/mobile_streams/sessions", json={"label": "p", "deviceId": "d"}, headers=CSRF).json()
    sid = s["session_id"]
    assert c.post(f"/api/mobile_streams/sessions/{sid}/report", json=report_body(), headers=CSRF).json() == \
        {"success": True, "message": "Report saved"}
    rep = c.get(f"/api/mobile_streams/sessions/{sid}/report").json()
    assert rep["report"]["camera_name"] == "user_42_1733470000" and rep["report"]["purpose"] == "patrol"
    init = c.post(f"/api/mobile_streams/sessions/{sid}/upload/init", json={"filename": "VID_1.mp4",
                                                                          "total_bytes": 12}, headers=CSRF).json()
    assert init["success"] and init["upload_id"].startswith("fu_") and init["offset"] == 0
    uid = init["upload_id"]
    received = []
    with respx.mock() as m:
        _node_upload_mock(m, received)
        for i, chunk in enumerate((b"abcde", b"fghij", b"kl")):  # the relay strips Content-Range
            r = c.put(f"/api/mobile_streams/uploads/{uid}/chunk", content=chunk,
                      headers={"Content-Type": "application/octet-stream", "Idempotency-Key": f"k{i}", **CSRF})
            assert r.status_code == 200, r.text
        r = c.put(f"/api/mobile_streams/uploads/{uid}/chunk", content=b"kl",  # a retried chunk, same key
                  headers={"Idempotency-Key": "k2", **CSRF})
        assert r.json()["received_bytes"] == 12
        assert c.get(f"/api/mobile_streams/uploads/{uid}").json()["received_bytes"] == 12
        r = c.post(f"/api/mobile_streams/uploads/{uid}/complete", headers=CSRF)
        assert r.status_code == 200 and r.json()["success"]
    assert received == [(0, 5), (5, 5), (10, 2)]
    node_finishes(c, node_id, uid, 12)
    b = broadcast(c, s["stream_name"] and broadcast_id_of(c, sid))
    assert b["clip_status"] == "completed"
    assert b["va_status"] == "failed"  # report flag queued it; VA is off on this server
    # finalize (VA off): 502 like the reference VMS; the Satark server then reads the job for the clip address
    r = c.post(f"/api/mobile_streams/sessions/{sid}/finalize_submission", headers=CSRF)
    assert r.status_code == 502
    job = c.get("/api/external_video_analytics/user_42_1733470000?refresh=false").json()
    assert job["process_id"] == "user_42_1733470000" and job["status"] == "failed"
    assert job["rtsp_url"].startswith(f"{NODE}/api/v1/extvideo/ev_") and job["source"]["video_id"].startswith("ev_")
    vid = job["video_id"]
    ev = c.get(f"/api/external_videos/{vid}").json()  # the app's upload recovery check
    assert (ev["status"], ev["received_bytes"], ev["total_bytes"]) == ("completed", 12, 12)
    assert c.delete(f"/api/mobile_streams/sessions/{sid}", headers=CSRF).json()["success"]
    assert broadcast_id_state(c, sid) == "closed"


def broadcast_id_of(c, session_id):
    async def find():
        from app.field.models import FieldSession
        s = await FieldSession.get(id=session_id).prefetch_related("broadcast")
        return s.broadcast.public_id
    return run(c, find)


def broadcast_id_state(c, session_id):
    return broadcast(c, broadcast_id_of(c, session_id))["state"]


def test_out_of_order_chunk_with_content_range_gets_409(c):
    setup_world(c)
    satark_login(c)
    s = c.post("/api/mobile_streams/sessions", json={"deviceId": "d"}, headers=CSRF).json()
    uid = c.post(f"/api/mobile_streams/sessions/{s['session_id']}/upload/init",
                 json={"filename": "a.mp4", "total_bytes": 10}, headers=CSRF).json()["upload_id"]
    with respx.mock(assert_all_called=False) as m:
        _node_upload_mock(m, [])
        r = c.put(f"/api/mobile_streams/uploads/{uid}/chunk", content=b"xxxxx",
                  headers={"Content-Range": "bytes 5-9/10", **CSRF})
    assert r.status_code == 409 and r.json()["detail"]["received_bytes"] == 0


def test_va_queue_login_submit_poll_and_dedupe(c, monkeypatch):
    from settings.settings import settings
    monkeypatch.setattr(settings, "VA_ENABLED", True)
    node_id, _, key = setup_world(c, gis=False)
    s = c.post("/api/field/v1/sessions", json={"deviceId": "d"}, headers=h(key)).json()
    c.post(f"/api/field/v1/sessions/{s['session_id']}/report", json=report_body(require_analytics=False),
           headers=h(key))

    async def stored():
        from app.field import uploads
        from app.field.models import FieldBroadcast
        b = await FieldBroadcast.get(public_id=s["broadcast_id"])
        up = await uploads.init_upload(b, None, "clip.mp4", 100, "node")
        return up.id
    uid = run(c, stored)
    node_finishes(c, node_id, uid, 100)
    vid = broadcast(c, s["broadcast_id"])["clips"][0]["id"]
    r = c.post(f"/api/field/v1/clips/{vid}/analytics", json={"modes": ["anpr", "face", "bogus"]}, headers=h(key))
    assert r.status_code == 200 and r.json()["status"] == "pending" and r.json()["modes"] == ["anpr", "frs"]
    again = c.post(f"/api/field/v1/clips/{vid}/analytics", json={}, headers=h(key)).json()
    assert again["process_id"] == "user_42_1733470000"  # same job, no second analysis
    with respx.mock() as m:
        login = m.post(f"{AUTH}/login/").mock(return_value=httpx.Response(200, json={"access_token": "tok",
                                                                                     "expires_in": 3600}))
        submit = m.post(f"{VA}/api/anpr/external-backfill").mock(return_value=httpx.Response(200, json={"job_id": 9}))
        from app.field.hooks import _va_token, hook_tick
        _va_token.value = None
        run(c, hook_tick)
        sent = json.loads(submit.calls[0].request.content)
        assert submit.calls[0].request.headers["authorization"] == "Bearer tok"
        assert json.loads(login.calls[0].request.content) == {"username": "svc", "password": "pw", "app_key": "VA"}
        assert sent["process_id"] == "user_42_1733470000" and sent["modes"] == ["anpr", "frs"]
        assert sent["rtsp_url"].startswith(f"{NODE}/api/v1/extvideo/{vid}/file?t=v1.")
        # text district never goes in VA's numeric district (VA 422); the name carries it
        assert (sent["latitude"], sent["district_name"], sent["generated_by"]) == (33.73, "Anantnag", "SATARK")
        assert "district" not in sent

        async def due_now():
            from app.field.models import FieldHookJob
            await FieldHookJob.filter(kind="va").update(next_try_at=None)
        run(c, due_now)
        m.get(f"{VA}/api/anpr/external-backfill/user_42_1733470000").mock(
            return_value=httpx.Response(200, json={"status": "done", "detections": 4}))
        run(c, hook_tick)
    st = c.get("/api/field/v1/analytics/user_42_1733470000", headers=h(key)).json()
    assert (st["status"], st["detections"], st["va_job_id"]) == ("done", 4, "9")
    rerun = c.post(f"/api/v1/field/clips/{vid}/analytics", json={"rerun": True}).json()
    assert rerun["process_id"] == "user_42_1733470000-r2" and rerun["trigger"] == "operator"


def test_status_and_list_for_the_web_page(c):
    node_id, _, key = setup_world(c)
    s = c.post("/api/field/v1/sessions", json={"label": "phone1", "deviceId": "d"}, headers=h(key)).json()
    status_report(c, node_id, s["camera_id"], "RECORDING")
    st = c.get("/api/v1/field/status").json()
    assert st["enabled"] and st["live"] == 1 and st["satark_client"] == "satark" and st["publish_clients"] == 1
    page = c.get("/api/v1/field/broadcasts?state=open").json()
    assert page["total"] == 1 and page["items"][0]["source"] == "Satark" and page["items"][0]["state"] == "live"
    assert c.get("/api/v1/field/broadcasts?q=phone1").json()["total"] == 1
    assert c.post(f"/api/v1/field/broadcasts/{s['broadcast_id']}/end").json()["state"] in ("ended", "closed")
    assert c.delete(f"/api/v1/field/broadcasts/{s['broadcast_id']}").status_code == 204
    assert c.get(f"/api/v1/cameras/{s['camera_id']}").status_code == 404


def test_api_client_admin_capabilities_and_field_options(c):
    r = c.post("/api/v1/api-clients", json={"name": "drone-app", "capabilities": ["publish"],
                                            "field_options": {"va": True, "va_modes": ["anpr", "crowd"],
                                                              "source_label": "Drone"}})
    assert r.status_code == 201, r.text
    out = r.json()["client"]
    assert out["capabilities"] == ["publish"] and out["field_options"]["source_label"] == "Drone"
    assert c.post("/api/v1/api-clients", json={"name": "x", "capabilities": ["fly"]}).status_code == 422
    r = c.patch(f"/api/v1/api-clients/{out['id']}", json={"field_options": {"gis": True}})
    assert r.json()["field_options"]["gis"] is True and r.json()["field_options"]["va"] is False


def test_district_fields_for_va():
    from app.field.hooks import district_fields

    assert district_fields("delhi", None) == {"district_name": "delhi"}
    assert district_fields("7", None) == {"district": 7}
    assert district_fields(7, "Delhi") == {"district": 7, "district_name": "Delhi"}
    assert district_fields("AN", "Anantnag") == {"district_name": "Anantnag"}
    assert district_fields(None, "") == {} and district_fields("  ", None) == {}
