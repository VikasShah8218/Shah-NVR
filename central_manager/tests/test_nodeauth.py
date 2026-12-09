"""Node authentication (docs/NODE_AUTH_PLAN.md): enroll + node key, signed node -> central calls (off / log /
enforce), "only for itself", rotate / revoke / approval, signed central -> node calls, node token, and a generated
check that every /internal/v1 route refuses an unsigned call."""

import json
import time

import pytest
from fastapi.testclient import TestClient

AUTH_SECRET = "a" * 40
ENROLL_SECRET = "e" * 40


@pytest.fixture
def c(monkeypatch):
    import main
    from app.nodeauth import service as na
    from settings.settings import settings

    for k, v in {"NODE_AUTH": "enforce", "NODE_AUTH_SECRET": AUTH_SECRET, "NODE_ENROLL_SECRET": ENROLL_SECRET,
                 "NODE_ENROLL_APPROVAL": False, "AUTH_ENABLED": False}.items():
        monkeypatch.setattr(settings, k, v)
    na._keys.clear(), na._seen.clear(), na.stats.clear()
    with TestClient(main.app) as client:
        yield client
    na._keys.clear(), na._seen.clear(), na.stats.clear()


def _body(data) -> bytes:
    return json.dumps(data).encode()


def register(c, name="n-auth", signed=True, secret=ENROLL_SECRET):
    from app.nodeauth import service as na

    body = _body({"name": name, "api_url": "http://10.0.0.9:7100", "media_host": "10.0.0.9"})
    headers = {"content-type": "application/json"}
    if signed:
        import secrets as _s

        ts, nonce = str(int(time.time())), _s.token_hex(8)
        good = na.enroll_sig(ts, body, nonce)
        if secret != ENROLL_SECRET:
            import hashlib
            import hmac
            good = hmac.new(secret.encode(), f"enroll\n{ts}\n{nonce}\n{na.body_hash(body)}".encode(),
                            hashlib.sha256).hexdigest()
        headers.update({"X-Node-Ts": ts, "X-Node-Nonce": nonce, "X-Node-Enroll": good})
    return c.post("/internal/v1/nodes/register", content=body, headers=headers)


def signed(c, method, path, node_id, key, data=None, ts=None, direction="n2c", sign_id=None):
    from app.nodeauth import service as na

    import secrets as _s

    body = _body(data) if data is not None else b""
    ts, nonce = str(ts or int(time.time())), _s.token_hex(8)
    headers = {"X-Node-Id": str(sign_id or node_id), "X-Node-Ts": ts, "X-Node-Nonce": nonce,
               "X-Node-Sig": na.sign(key, direction, ts, method, path, body, nonce)}
    if data is not None:
        headers["content-type"] = "application/json"
    return c.request(method, path, content=body or None, headers=headers)


def test_enroll_gives_key_and_signed_heartbeat_works(c):
    r = register(c)
    assert r.status_code == 200, r.text
    node_id, key = r.json()["node_id"], r.json()["node_key"]
    assert key and r.json()["key_version"] == 1
    assert signed(c, "POST", f"/internal/v1/nodes/{node_id}/heartbeat", node_id, key, {}).status_code == 200
    # unsigned, wrong key, old timestamp, wrong direction: refused with a reason code
    r = c.post(f"/internal/v1/nodes/{node_id}/heartbeat", json={})
    assert r.status_code == 401 and r.headers["x-node-auth-error"] == "unsigned"
    assert signed(c, "POST", f"/internal/v1/nodes/{node_id}/heartbeat", node_id, "x" * 64, {}
                  ).headers["x-node-auth-error"] == "bad_signature"
    r = signed(c, "POST", f"/internal/v1/nodes/{node_id}/heartbeat", node_id, key, {}, ts=int(time.time()) - 900)
    assert r.headers["x-node-auth-error"] == "clock_skew" and "x-server-time" in r.headers
    assert signed(c, "POST", f"/internal/v1/nodes/{node_id}/heartbeat", node_id, key, {}, direction="c2n"
                  ).headers["x-node-auth-error"] == "bad_signature"


def test_replay_refused(c):
    from app.nodeauth import service as na

    r = register(c).json()
    path, body, ts = f"/internal/v1/nodes/{r['node_id']}/heartbeat", b"{}", str(int(time.time()))
    headers = {"X-Node-Id": str(r["node_id"]), "X-Node-Ts": ts, "content-type": "application/json",
               "X-Node-Sig": na.sign(r["node_key"], "n2c", ts, "POST", path, body)}
    assert c.post(path, content=body, headers=headers).status_code == 200
    again = c.post(path, content=body, headers=headers)
    assert again.status_code == 401 and again.headers["x-node-auth-error"] == "replayed"


def test_register_needs_enroll_signature(c):
    r = register(c, signed=False)
    assert r.status_code == 401 and r.headers["x-node-auth-error"] == "unsigned"
    assert register(c, secret="z" * 40).headers["x-node-auth-error"] == "bad_enroll"


def test_node_acts_only_for_itself(c):
    a, b = register(c, "n-a").json(), register(c, "n-b").json()
    # A signs correctly but speaks for B: in the path, the query and the body
    r = signed(c, "POST", f"/internal/v1/nodes/{b['node_id']}/heartbeat", a["node_id"], a["node_key"], {})
    assert r.status_code == 403 and r.headers["x-node-auth-error"] == "other_node"
    r = signed(c, "GET", f"/internal/v1/extvideo/deletions?node_id={b['node_id']}", a["node_id"], a["node_key"])
    assert r.headers["x-node-auth-error"] == "other_node"
    r = signed(c, "POST", "/internal/v1/exports/claim", a["node_id"], a["node_key"], {"node_id": b["node_id"]})
    assert r.headers["x-node-auth-error"] == "other_node"
    assert signed(c, "POST", "/internal/v1/exports/claim", a["node_id"], a["node_key"],
                  {"node_id": a["node_id"]}).status_code == 200


def test_log_mode_lets_through_and_counts(c, monkeypatch):
    from settings.settings import settings

    node = register(c).json()
    monkeypatch.setattr(settings, "NODE_AUTH", "log")
    assert c.post(f"/internal/v1/nodes/{node['node_id']}/heartbeat", json={}).status_code == 200
    auth = c.get(f"/api/v1/nodes/{node['node_id']}").json()["auth"]
    assert auth["mode"] == "log" and auth["refused_calls"] == 1 and auth["last_error"] == "unsigned"


def test_off_is_as_before(c, monkeypatch):
    from settings.settings import settings

    monkeypatch.setattr(settings, "NODE_AUTH", "off")
    r = register(c, signed=False)
    assert r.status_code == 200 and r.json()["node_key"] is None
    assert c.post(f"/internal/v1/nodes/{r.json()['node_id']}/heartbeat", json={}).status_code == 200
    assert c.get(f"/api/v1/nodes/{r.json()['node_id']}").json()["node_token"] is None


def test_rotate_and_revoke(c):
    r = register(c).json()
    nid, key = r["node_id"], r["node_key"]
    out = c.post(f"/api/v1/nodes/{nid}/rotate-key").json()
    assert out["auth"]["key_version"] == 2
    assert signed(c, "POST", f"/internal/v1/nodes/{nid}/heartbeat", nid, key, {}
                  ).headers["x-node-auth-error"] == "bad_signature"  # old key stops at once
    new = register(c).json()  # the node re-registers by itself and gets the new key
    assert new["key_version"] == 2 and new["node_key"] != key
    assert signed(c, "POST", f"/internal/v1/nodes/{nid}/heartbeat", nid, new["node_key"], {}).status_code == 200
    # revoke: calls and re-enroll refused, node offline, until activated again
    out = c.post(f"/api/v1/nodes/{nid}/revoke-key").json()
    assert out["state"] == "OFFLINE" and out["auth"]["key_revoked"] is True and out["node_token"] is None
    assert register(c).status_code == 403
    assert c.post(f"/api/v1/nodes/{nid}/activate").json()["auth"]["key_revoked"] is False
    again = register(c).json()
    assert again["node_key"] and signed(c, "POST", f"/internal/v1/nodes/{nid}/heartbeat", nid, again["node_key"],
                                        {}).status_code == 200

    async def actions():
        from app.audit.models import AuditEvent
        return [e.action for e in await AuditEvent.filter(action__startswith="node.").order_by("id")]

    assert c.portal.call(actions) == ["node.key.rotate", "node.key.revoke", "node.unrevoke"]


def test_new_node_waits_for_approval(c, monkeypatch):
    from settings.settings import settings

    monkeypatch.setattr(settings, "NODE_ENROLL_APPROVAL", True)
    r = register(c, "n-new").json()
    assert r["state"] == "OFFLINE"
    nid = r["node_id"]
    resp = signed(c, "POST", f"/internal/v1/nodes/{nid}/heartbeat", nid, r["node_key"], {})
    assert resp.status_code == 403 and resp.headers["x-node-auth-error"] == "not_approved"
    assert c.post(f"/api/v1/nodes/{nid}/activate").json()["auth"]["approved"] is True
    assert signed(c, "POST", f"/internal/v1/nodes/{nid}/heartbeat", nid, r["node_key"], {}).status_code == 200


def test_node_token_and_call_node_signature(c, monkeypatch):
    import hashlib
    import hmac

    import httpx

    from app.nodeauth import service as na

    r = register(c).json()
    nid, key = r["node_id"], r["node_key"]
    token = c.get(f"/api/v1/nodes/{nid}").json()["node_token"]
    _, node, exp, sub, sig = token.split(".")
    assert node == str(nid) and int(exp) > time.time()
    assert hmac.compare_digest(sig, hmac.new(key.encode(), f"node-token\n{node}\n{exp}\n{sub}".encode(),
                                             hashlib.sha256).hexdigest())
    # call_node signs with the same key, direction c2n, over the exact path and body
    seen = {}

    async def fake_send(self, request, **kw):
        seen["req"] = request
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(httpx.AsyncClient, "send", fake_send)

    async def go():
        from app.nodes.client import call_node
        from app.nodes.models import MediaNode
        return await call_node(await MediaNode.get(id=nid), "/api/v1/onvif/probe", {"host": "10.0.0.1"})

    assert c.portal.call(go) == {"ok": True}
    req = seen["req"]
    h = req.headers
    assert h["x-node-id"] == str(nid)
    assert h["x-node-sig"] == na.sign(key, "c2n", h["x-node-ts"], "POST", "/api/v1/onvif/probe", req.content,
                                      h["x-node-nonce"])


def test_every_internal_route_refuses_unsigned(c):
    """Generated: a new /internal/v1 route cannot skip the node signature."""
    import main

    checked = 0
    for path, ops in main.app.openapi()["paths"].items():
        if not path.startswith("/internal/v1/") or path == "/internal/v1/nodes/register":
            continue
        url = path.replace("{node_id}", "1").replace("{job_id}", "00000000-0000-0000-0000-000000000000")
        url = url.replace("{item_id}", "x").replace("{upload_id}", "x")
        for method in (m.upper() for m in ops):
            r = c.request(method, url, json={} if method == "POST" else None)
            assert r.status_code == 401 and r.headers.get("x-node-auth-error") == "unsigned", (method, path)
            checked += 1
    assert checked >= 25
