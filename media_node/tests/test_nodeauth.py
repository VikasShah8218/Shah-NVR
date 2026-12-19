"""Node side of node authentication (docs/NODE_AUTH_PLAN.md): outgoing calls signed, register carries the enroll
signature, control routes need central's signature, node pages take a node token, off / log / enforce."""

import hashlib
import hmac
import secrets
import time

import httpx
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.node.utils import runtime
from app.nodeauth import service as na
from settings.settings import settings

KEY = "k" * 64


@pytest.fixture(autouse=True)
def node_auth_on(monkeypatch):
    monkeypatch.setattr(settings, "NODE_AUTH", "enforce")
    monkeypatch.setattr(settings, "NODE_ENROLL_SECRET", "e" * 40)
    monkeypatch.setattr(runtime, "node_id", 7)
    monkeypatch.setattr(na.state, "key", KEY)
    monkeypatch.setattr(na.state, "seen", {})
    monkeypatch.setattr(na.state, "need_register", False)
    yield


@pytest.fixture
def client():
    app = FastAPI()

    @app.post("/api/v1/onvif/probe", dependencies=[Depends(na.require_central)])
    async def control(body: dict):
        return {"ok": True, "body": body}

    @app.get("/api/v1/logs", dependencies=[Depends(na.require_reader)])
    async def logs():
        return {"lines": []}

    return TestClient(app)


def central_headers(path, body=b"", ts=None, node="7", key=KEY, method="POST"):
    ts, nonce = str(ts or int(time.time())), secrets.token_hex(8)
    return {"X-Node-Id": node, "X-Node-Ts": ts, "X-Node-Nonce": nonce, "content-type": "application/json",
            "X-Node-Sig": na.sign(key, "c2n", ts, method, path, body, nonce)}


def node_token(node="7", exp=None, key=KEY):
    exp = str(exp or int(time.time()) + 600)
    sub = "dTox"
    sig = hmac.new(key.encode(), f"node-token\n{node}\n{exp}\n{sub}".encode(), hashlib.sha256).hexdigest()
    return f"nt1.{node}.{exp}.{sub}.{sig}"


def test_control_route_needs_central_signature(client):
    body = b'{"host": "10.0.0.1"}'
    assert client.post("/api/v1/onvif/probe", content=body,
                       headers=central_headers("/api/v1/onvif/probe", body)).status_code == 200
    r = client.post("/api/v1/onvif/probe", json={"host": "10.0.0.1"})
    assert r.status_code == 401 and r.headers["x-node-auth-error"] == "unsigned"
    bad = [central_headers("/api/v1/onvif/probe", body, key="x" * 64),  # wrong key
           central_headers("/api/v1/onvif/probe", body, node="8"),  # for another node
           central_headers("/api/v1/onvif/probe", body, ts=int(time.time()) - 900),  # old
           central_headers("/api/v1/onvif/probe", b'{"host": "10.0.0.2"}')]  # body changed on the way
    codes = [client.post("/api/v1/onvif/probe", content=body, headers=h).headers["x-node-auth-error"] for h in bad]
    assert codes == ["bad_signature", "other_node", "clock_skew", "bad_signature"]


def test_replay_refused(client):
    body = b"{}"
    h = central_headers("/api/v1/onvif/probe", body)
    assert client.post("/api/v1/onvif/probe", content=body, headers=h).status_code == 200
    assert client.post("/api/v1/onvif/probe", content=body, headers=h).headers["x-node-auth-error"] == "replayed"


def test_node_pages_take_a_node_token(client):
    assert client.get("/api/v1/logs", headers={"X-Node-Token": node_token()}).status_code == 200
    assert client.get(f"/api/v1/logs?nt={node_token()}").status_code == 200
    assert client.get("/api/v1/logs").headers["x-node-auth-error"] == "no_token"
    for bad in (node_token(node="8"), node_token(exp=int(time.time()) - 5), node_token(key="x" * 64), "junk"):
        assert client.get("/api/v1/logs", headers={"X-Node-Token": bad}).status_code == 401
    # central's signature is also good for a node page
    assert client.get("/api/v1/logs", headers=central_headers("/api/v1/logs", method="GET")).status_code == 200


def test_log_and_off_modes(client, monkeypatch):
    # No key from central (its node auth is off): log / off behave as configured.
    monkeypatch.setattr(na.state, "key", None)
    monkeypatch.setattr(settings, "NODE_AUTH", "log")
    before = na.state.refused
    assert client.post("/api/v1/onvif/probe", json={}).status_code == 200
    assert client.get("/api/v1/logs").status_code == 200
    assert na.state.refused == before + 2
    monkeypatch.setattr(settings, "NODE_AUTH", "off")
    assert client.post("/api/v1/onvif/probe", json={}).status_code == 200
    assert na.state.refused == before + 2


def test_a_key_from_central_means_enforce(client, monkeypatch):
    """docs/TEST_REPORT_FIX_PLAN.md B (F-028): central gave this node a key, so MEDIA_AUTH forgotten here doesn't leave
    the node open; log stays possible only inside its NODE_AUTH_LOG_UNTIL window."""
    monkeypatch.setattr(settings, "MEDIA_AUTH", False)
    monkeypatch.setattr(settings, "NODE_AUTH_LOG_UNTIL", "")
    for configured in ("off", "log"):
        monkeypatch.setattr(settings, "NODE_AUTH", configured)
        assert na.mode() == "enforce"
        assert client.post("/api/v1/onvif/probe", json={}).status_code == 401
        assert client.get("/api/v1/logs").status_code == 401
    from datetime import date

    monkeypatch.setattr(settings, "NODE_AUTH_LOG_UNTIL", date.today().isoformat())
    assert na.mode() == "log"
    monkeypatch.setattr(na.state, "key", None)
    monkeypatch.setattr(settings, "NODE_AUTH", "off")
    assert na.mode() == "off"


def test_outgoing_calls_signed():
    req = httpx.Request("POST", "http://central:8000/internal/v1/nodes/7/heartbeat?x=1", json={"cpu": 3})
    na.sign_request(req, 7)
    h = req.headers
    assert h["x-node-id"] == "7"
    assert h["x-node-sig"] == na.sign(KEY, "n2c", h["x-node-ts"], "POST", "/internal/v1/nodes/7/heartbeat?x=1",
                                      req.content, h["x-node-nonce"])
    reg = httpx.Request("POST", "http://central:8000/internal/v1/nodes/register", json={"name": "n"})
    na.sign_request(reg, None)
    assert "x-node-sig" not in reg.headers
    assert reg.headers["x-node-enroll"] == na.enroll_sig(reg.headers["x-node-ts"], reg.content,
                                                         reg.headers["x-node-nonce"])


def test_off_sends_nothing(monkeypatch):
    monkeypatch.setattr(settings, "NODE_AUTH", "off")
    monkeypatch.setattr(na.state, "key", None)  # with a key from central the node signs (TEST_REPORT_FIX_PLAN B)
    req = httpx.Request("POST", "http://central:8000/internal/v1/nodes/7/heartbeat", json={})
    na.sign_request(req, 7)
    assert "x-node-sig" not in req.headers
    # register still carries the enroll signature, so a central that checks nodes can give this node a key
    req = httpx.Request("POST", "http://central:8000/internal/v1/nodes/register", json={})
    na.sign_request(req, None)
    assert "x-node-enroll" in req.headers and "x-node-sig" not in req.headers
    monkeypatch.setattr(settings, "NODE_ENROLL_SECRET", "")
    req = httpx.Request("POST", "http://central:8000/internal/v1/nodes/register", json={})
    na.sign_request(req, None)
    assert "x-node-enroll" not in req.headers


def test_central_refusal_triggers_re_register():
    na.on_central_refused("bad_signature", "bad node signature")
    assert na.state.need_register and na.state.central_error == "bad_signature"
    na.state.need_register = False
    na.on_central_refused("clock_skew", "clock")
    assert not na.state.need_register


def test_settings_check(monkeypatch):
    monkeypatch.setattr(settings, "NODE_ENROLL_SECRET", "short")
    with pytest.raises(RuntimeError):
        na.check_settings()
    monkeypatch.setattr(settings, "NODE_AUTH", "maybe")
    with pytest.raises(RuntimeError):
        na.check_settings()
