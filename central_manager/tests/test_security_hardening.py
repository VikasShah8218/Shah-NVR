"""docs/SECURITY_HARDENING_PLAN.md on central (assessment 2026-12-10): P1 fail closed, P3 node address,
P4 camera scope on create, P6 admin only from "*", P7 docs / CORS."""

import json
import time
from datetime import date, timedelta

import pytest

from settings.settings import settings
from tests.test_auth import STREAM, auth, auth_on, token  # noqa: F401 (fixture)
from tests.test_nodeauth import AUTH_SECRET, ENROLL_SECRET, c, register  # noqa: F401 (fixture)


# ---------------------------------------------------------------- P1


@pytest.mark.parametrize("configured,auth_enabled,until,expected", [
    ("off", False, "", "off"),
    ("off", True, "", "enforce"),
    ("log", True, "", "enforce"),
    ("log", True, "+3", "log"),
    ("log", True, "+30", "enforce"),
    ("log", True, "-1", "enforce"),
    ("enforce", False, "", "enforce"),
])
def test_effective_mode(monkeypatch, configured, auth_enabled, until, expected):
    from app.nodeauth import service as na

    monkeypatch.setattr(settings, "NODE_AUTH", configured)
    monkeypatch.setattr(settings, "AUTH_ENABLED", auth_enabled)
    monkeypatch.setattr(settings, "NODE_AUTH_LOG_UNTIL",
                        (date.today() + timedelta(days=int(until))).isoformat() if until else "")
    assert na.mode() == expected


def test_secured_site_without_node_secrets_refuses_internal_api(c, monkeypatch):
    """The assessment's C1 call, on a site with sign-in on but node auth never set up."""
    for k, v in {"NODE_AUTH": "off", "AUTH_ENABLED": True, "NODE_AUTH_SECRET": "", "NODE_ENROLL_SECRET": ""}.items():
        monkeypatch.setattr(settings, k, v)
    r = c.get("/internal/v1/nodes/2/assignments")
    assert r.status_code == 503 and r.headers["x-node-auth-error"] == "not_configured"
    r = c.post("/internal/v1/nodes/register", json={"name": "evil", "api_url": "http://10.0.0.66:7100",
                                                    "media_host": "10.0.0.66"})
    assert r.status_code == 503


def test_secured_site_in_log_mode_without_window_refuses_unsigned(c, monkeypatch):
    monkeypatch.setattr(settings, "NODE_AUTH", "log")
    monkeypatch.setattr(settings, "AUTH_ENABLED", True)
    monkeypatch.setattr(settings, "NODE_AUTH_LOG_UNTIL", "")
    assert c.get("/internal/v1/nodes/2/assignments").status_code == 401


# ---------------------------------------------------------------- P3


def _register(c, name, api_url, media_host, sign_with=None):
    import secrets as _s

    from app.nodeauth import service as na

    body = json.dumps({"name": name, "api_url": api_url, "media_host": media_host}).encode()
    ts, nonce = str(int(time.time())), _s.token_hex(8)
    headers = {"content-type": "application/json", "X-Node-Ts": ts, "X-Node-Nonce": nonce,
               "X-Node-Enroll": na.enroll_sig(ts, body, nonce)}
    if sign_with:
        node_id, key = sign_with
        headers.update({"X-Node-Id": str(node_id),
                        "X-Node-Sig": na.sign(key, "n2c", ts, "POST", "/internal/v1/nodes/register", body, nonce)})
    return c.post("/internal/v1/nodes/register", content=body, headers=headers)


@pytest.mark.parametrize("api_url,media_host", [
    ("http://127.0.0.1:9997", "127.0.0.1"),          # loopback from another machine
    ("http://169.254.169.254/latest", "10.0.0.9"),    # cloud metadata
    ("file:///etc/passwd", "10.0.0.9"),
    ("http://user:pw@10.0.0.9:7100", "10.0.0.9"),
    ("http://10.0.0.9:7100?x=1", "10.0.0.9"),
    ("http://10.0.0.9:7100", "0.0.0.0"),
])
def test_bad_node_addresses_refused(c, api_url, media_host):
    assert _register(c, "n-bad", api_url, media_host).status_code == 422


def test_name_takeover_needs_that_nodes_key(c):
    first = register(c, name="n-auth").json()
    assert first["node_key"]
    # a newcomer with only the shared enroll secret, same name, new address: refused, old address kept
    r = _register(c, "n-auth", "http://10.0.0.66:7100", "10.0.0.66")
    assert r.status_code == 409 and r.headers["x-node-auth-error"] == "address_takeover"
    # the real node (signed with its own key) may move to a new address
    r = _register(c, "n-auth", "http://10.0.0.10:7100", "10.0.0.10", sign_with=(first["node_id"], first["node_key"]))
    assert r.status_code == 200
    # same address, no node key (e.g. reinstalled node that lost its key): fine
    assert _register(c, "n-auth", "http://10.0.0.10:7100", "10.0.0.10").status_code == 200


# ---------------------------------------------------------------- P4 / P6 / P7


def test_create_export_and_bookmark_need_camera_scope(auth_on):
    c, _, _ = auth_on
    admin = auth(token())
    viewer = auth(token(user_id=2, perms=("1", "2", "3", "4", "40"), roles=("Viewer",)))
    cam = c.post("/api/v1/cameras", json={"name": "Hidden", "streams": STREAM}, headers=admin).json()
    r = c.post("/api/v1/exports", headers=viewer, json={
        "camera_id": cam["id"], "profile": "main", "start_time": "2026-01-01T00:00:00Z",
        "end_time": "2026-01-01T00:05:00Z"})
    assert r.status_code == 404
    r = c.post("/api/v1/bookmarks", headers=viewer, json={
        "camera_id": cam["id"], "start_time": "2026-01-01T00:00:00Z", "note": "x"})
    assert r.status_code == 404
    rows = c.get("/api/v1/bookmarks", headers=admin).json()
    assert rows["total"] == 0  # nothing was written (assessment L2)


def test_role_name_admin_is_not_admin(auth_on, monkeypatch):
    c, _, _ = auth_on
    named = auth(token(user_id=2, perms=("1",), roles=("Admin",)))
    assert c.get("/api/v1/auth/me", headers=named).json()["is_admin"] is False
    assert c.get("/api/v1/audit", headers=named).status_code == 403
    monkeypatch.setattr(settings, "AUTH_ADMIN_BY_ROLE_NAME", True)  # the bridge switch
    assert c.get("/api/v1/auth/me", headers=named).json()["is_admin"] is True


def test_cors_star_ignored_when_auth_on(monkeypatch):
    from app.runtime import service as rt

    monkeypatch.setattr(settings, "CORS_ORIGINS", "*")
    monkeypatch.setattr(settings, "AUTH_ENABLED", False)
    assert rt.cors_allows("http://evil.example")
    monkeypatch.setattr(settings, "AUTH_ENABLED", True)
    assert not rt.cors_allows("http://evil.example")


def test_test_connection_refuses_rebound_names(monkeypatch):
    import socket

    from app.runtime import service as rt

    monkeypatch.setattr(settings, "RUNTIME_ALLOW_LOOPBACK", False)
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port: [(2, 1, 6, "", ("169.254.169.254", 0))])
    with pytest.raises(rt.SettingRejected):
        rt.check_resolved("http://gis.example/api")
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port: [(2, 1, 6, "", ("192.168.1.50", 0))])
    rt.check_resolved("http://gis.example/api")  # LAN GIS is fine
