"""Real-time events for API clients over SSE (docs/ESSI-Service-doc/42_EXTERNAL_EVENTS_SSE_PLAN.md): permissions per
link, ticket for browsers, producers (camera events, status, assignment, camera changes), scope, motion debounce,
status collapse, replay with Last-Event-ID, history, slow-client overflow. Real app on in-memory SQLite."""

import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

STREAM = [{"profile": "main", "source_url": "rtsp://1.2.3.4/x", "record": True}]
X = "/api/ext/v1"
SECRET = "s" * 40


@pytest.fixture
def app(monkeypatch):
    import main
    from app.eventstream import bus
    from app.eventstream import router as sse
    from app.extapi import services
    from settings.settings import settings

    monkeypatch.setattr(settings, "MEDIA_TOKEN_SECRET", SECRET)
    monkeypatch.setattr(settings, "SSE_STATUS_MIN_GAP_SECONDS", 0)
    services._buckets.clear()
    bus.reset_state()
    sse._open.clear()
    sse._used_tickets.clear()
    with TestClient(main.app) as c:
        yield c


def _camera(c, name):
    r = c.post("/api/v1/cameras", json={"name": name, "streams": STREAM})
    assert r.status_code == 201, r.text
    return r.json()


def _client(c, name="Preksha", caps=("view", "events", "status"), **kw):
    body = {"name": name, "all_cameras": True, "capabilities": list(caps), **kw}
    r = c.post("/api/v1/api-clients", json=body)
    assert r.status_code == 201, r.text
    out = r.json()
    return out["client"], {"X-API-Key": out["api_key"]}


def _history(c, key, wait_for=None, **params):
    """History, waiting up to 3 s for the bus worker to save `wait_for` (a type)."""
    deadline = time.monotonic() + 3
    while True:
        r = c.get(f"{X}/events", headers=key, params=params)
        assert r.status_code == 200, r.text
        items = r.json()["items"]
        if wait_for is None or any(i["type"] == wait_for for i in items) or time.monotonic() > deadline:
            return items
        time.sleep(0.05)


def _node(c, name="n1"):
    return c.post("/internal/v1/nodes/register",
                  json={"name": name, "api_url": f"http://{name}:7100", "media_host": name}).json()["node_id"]


def _request(headers=None, query=b"", ip="10.0.0.5"):
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    return Request({"type": "http", "method": "GET", "path": "/api/ext/v1/sse/events", "headers": raw,
                    "query_string": query, "client": (ip, 1234)})


# ---------------------------------------------------------------- permissions

def test_link_permissions_and_refusals(app):
    c = app
    _, view_only = _client(c, "ViewOnly", caps=("view",))
    _, key = _client(c)
    assert c.get(f"{X}/sse/events").status_code == 401  # no key, no ticket
    r = c.get(f"{X}/sse/events", headers=view_only)
    assert r.status_code == 403 and r.json()["error"]["code"] == "permission_denied"
    assert c.get(f"{X}/sse/system", headers=key).status_code == 403  # system is an extra permission
    assert c.get(f"{X}/sse/all", headers=view_only).status_code == 403
    assert c.get(f"{X}/sse/all", params={"groups": "bogus"}, headers=key).status_code == 400
    assert c.get(f"{X}/sse/nope", headers=key).status_code == 400  # ext API: validation = 400
    assert c.get(f"{X}/sse/events", params={"ticket": "v1.bad.sig"}).json()["error"]["code"] == "invalid_ticket"
    assert c.get(f"{X}/sse/events", params={"cameras": "Nowhere"}, headers=key).status_code == 404
    assert c.get(f"{X}/sse/events", headers={"X-API-Key": "nvr_bad"}).status_code == 401
    assert c.get(f"{X}/events", headers=view_only).status_code == 403
    assert c.post(f"{X}/sse/ticket", headers=view_only).status_code == 403


def test_max_connections_and_switch_off(app, monkeypatch):
    from app.eventstream import router as sse
    from settings.settings import settings

    c = app
    client, key = _client(c, event_options={"max_connections": 2})
    assert client["event_options"]["max_connections"] == 2
    sse._open[client["id"]] = 2
    r = c.get(f"{X}/sse/events", headers=key)
    assert r.status_code == 429 and r.json()["error"]["code"] == "too_many_connections"
    monkeypatch.setattr(settings, "SSE_ENABLED", False)
    assert c.get(f"{X}/sse/events", headers=key).status_code == 404
    assert c.get(f"{X}/events", headers=key).status_code == 404


def test_ticket_is_one_use_and_checks_the_client(app):
    from app.eventstream import router as sse

    c = app
    client, key = _client(c)
    r = c.post(f"{X}/sse/ticket", headers=key)
    assert r.status_code == 200, r.text
    ticket = r.json()["ticket"]
    got = c.portal.call(sse._caller, _request(), ticket)
    assert got.id == client["id"]
    with pytest.raises(Exception) as e:
        c.portal.call(sse._caller, _request(), ticket)
    assert e.value.detail["code"] == "invalid_ticket"  # used once already
    ticket2 = c.post(f"{X}/sse/ticket", headers=key).json()["ticket"]
    c.patch(f"/api/v1/api-clients/{client['id']}", json={"enabled": False})
    with pytest.raises(Exception) as e:
        c.portal.call(sse._caller, _request(), ticket2)
    assert e.value.detail["code"] == "client_disabled"


# ---------------------------------------------------------------- producers + history + scope

def test_camera_events_status_and_scope(app):
    c = app
    a, b = _camera(c, "Gate-A"), _camera(c, "Gate-B")
    _, key = _client(c)
    _, scoped = _client(c, "OnlyA", all_cameras=False, scopes=[{"kind": "camera", "ref_id": a["id"]}])
    r = c.post(f"/api/v1/cameras/{a['id']}/events", json={"type": "manual", "label": "door", "ongoing": True})
    ev_id = r.json()["id"]
    c.post(f"/api/v1/cameras/{b['id']}/events", json={"type": "manual", "label": "other"})
    c.post(f"/api/v1/events/{ev_id}/end")
    items = _history(c, key, wait_for="manual", group="events")
    mine = [i for i in items if i["camera"]["id"] == a["id"]]
    assert [i["state"] for i in mine] == ["start", "end"]
    assert mine[0]["camera"]["name"] == "Gate-A" and mine[0]["event_id"] == ev_id
    assert mine[0]["data"]["origin"] == "user" and "username" not in json.dumps(mine[0])
    assert mine[0]["severity"] == "medium"
    added = _history(c, key, wait_for="camera.added", group="status")
    assert {i["camera"]["name"] for i in added if i["type"] == "camera.added"} == {"Gate-A", "Gate-B"}
    only = _history(c, scoped, group="events")
    assert only and {i["camera"]["id"] for i in only} == {a["id"]}  # never another camera
    typed = _history(c, key, group="status", types="camera.added", cameras="Gate-B")
    assert [i["camera"]["name"] for i in typed] == ["Gate-B"]


def test_stream_status_assignment_and_camera_changes(app):
    c = app
    cam = _camera(c, "Yard")
    _, key = _client(c)
    node = _node(c)
    assert c.put(f"/api/v1/assignments/{cam['id']}", json={"node_id": node}).status_code == 200

    def report(status):
        r = c.post(f"/internal/v1/nodes/{node}/stream-status",
                   json={"items": [{"camera_id": cam["id"], "profile": "main", "status": status, "detail": "x"}]})
        assert r.status_code == 204, r.text

    report("RECORDING")
    report("RECORDING")  # no change: nothing new
    report("CONNECTING")
    c.patch(f"/api/v1/cameras/{cam['id']}", json={"enabled": False, "description": "moved"})
    items = _history(c, key, wait_for="camera.updated", group="status", cameras=str(cam["id"]))
    types = [i["type"] for i in items]
    assert types == ["camera.added", "camera.assigned", "camera.online", "recording.started", "camera.offline",
                     "recording.stopped", "camera.disabled", "camera.updated"], types
    stopped = items[types.index("recording.stopped")]
    assert stopped["data"]["reason"] == "off" and stopped["severity"] == "high"
    assert items[types.index("camera.updated")]["data"]["fields"] == ["description"]
    assert "rtsp" not in json.dumps(items)  # never camera addresses


def test_node_events_and_motion_debounce(app):
    from datetime import datetime, timezone

    c = app
    cam = _camera(c, "Lobby")
    _, key = _client(c)
    node = _node(c)
    c.put(f"/api/v1/assignments/{cam['id']}", json={"node_id": node})
    t0 = datetime.now(timezone.utc).isoformat()
    items = [{"key": f"m{i}", "camera_id": cam["id"], "type": "motion", "start_time": t0} for i in range(3)]
    items.append({"key": "t1", "camera_id": cam["id"], "type": "tamper", "start_time": t0})
    assert c.post(f"/internal/v1/nodes/{node}/events", json={"items": items}).status_code == 200
    end = [{"key": "m1", "camera_id": cam["id"], "type": "motion", "start_time": t0, "end_time": t0}]
    c.post(f"/internal/v1/nodes/{node}/events", json={"items": end})  # end of a debounced start: dropped too
    got = _history(c, key, wait_for="tamper", group="events")
    assert [(i["type"], i["state"]) for i in got] == [("motion", "start"), ("tamper", "start")]
    assert got[1]["severity"] == "high" and got[1]["data"]["origin"] == "node"


def test_status_collapse_sends_only_the_latest_state(monkeypatch):
    from app.eventstream import bus
    from settings.settings import settings

    monkeypatch.setattr(settings, "SSE_STATUS_MIN_GAP_SECONDS", 5)
    bus.reset_state()
    sent = []
    monkeypatch.setattr(bus, "_queue", type("Q", (), {"put_nowait": lambda self, ev: sent.append(ev["type"])})())
    cam = {"id": 1, "name": "c"}
    bus.publish("status", "camera.offline", cam)
    bus.publish("status", "camera.online", cam)  # within 5 s: held
    bus.publish("status", "camera.offline", cam)  # replaces the held one
    assert sent == ["camera.offline"]
    bus.flush_pending(time.monotonic() + 6)
    assert sent == ["camera.offline"]  # flapped back to what clients have: nothing more
    bus.publish("status", "camera.online", cam)
    bus.flush_pending(time.monotonic() + 12)
    assert sent == ["camera.offline", "camera.online"]
    bus.reset_state()


# ---------------------------------------------------------------- the stream itself

def _read(c, gen, n, timeout=5.0):
    async def go():
        out = []
        while len(out) < n:
            chunk = await asyncio.wait_for(gen.__anext__(), timeout)
            if chunk.startswith("id: ") or chunk.startswith("event: "):
                out.append(chunk)
        return out
    return c.portal.call(go)


def _frames(chunks):
    return [(ln.split(": ", 1)[1]) for ch in chunks for ln in ch.splitlines() if ln.startswith("event: ")]


def test_stream_live_replay_and_reset(app):
    from app.eventstream import bus
    from app.eventstream import router as sse
    from app.extapi.models import ApiClient

    c = app
    cam = _camera(c, "Dock")
    client, key = _client(c)
    first = c.post(f"/api/v1/cameras/{cam['id']}/events", json={"type": "manual"}).json()["id"]
    _history(c, key, wait_for="manual", group="events")
    row = c.portal.call(lambda: ApiClient.get(id=client["id"]))

    def open_stream(after):
        sub = bus.Subscriber(client_id=row.id, groups=frozenset({"events"}), scope=None)
        bus.subscribe(sub)
        return sub, sse._stream(sub, row, after, time.monotonic(), _request(), {"link": "events", "groups": ["events"]})

    # replay from 0: the manual event made before connecting
    sub, gen = open_stream(0)
    got = _read(c, gen, 1)
    assert "manual" in _frames(got)[0] and f'"event_id":{first}' in got[0]
    # live: a new event arrives on the open stream
    c.post(f"/api/v1/cameras/{cam['id']}/events", json={"type": "api", "label": "x"})
    live = _read(c, gen, 1)
    assert _frames(live) == ["api"]
    last_id = int(live[0].split("\n", 1)[0][4:])
    c.portal.call(gen.aclose)
    assert sub not in bus.connections()
    # reconnect with the last id: nothing old again, only newer events
    c.post(f"/api/v1/cameras/{cam['id']}/events", json={"type": "manual", "label": "later"})
    _history(c, key, wait_for=None)
    sub2, gen2 = open_stream(last_id)
    again = _read(c, gen2, 1)
    assert '"label":"later"' in again[0]
    c.portal.call(gen2.aclose)
    # an id from another database (ahead of ours): reset event, then live
    _, gen3 = open_stream(10 ** 9)
    assert _frames(_read(c, gen3, 1)) == ["reset"]
    c.portal.call(gen3.aclose)


def test_slow_client_overflow_and_revoke_close(app, monkeypatch):
    from app.eventstream import bus
    from app.eventstream import router as sse
    from app.extapi.models import ApiClient

    c = app
    client, _ = _client(c)
    row = c.portal.call(lambda: ApiClient.get(id=client["id"]))
    sub = bus.Subscriber(client_id=row.id, groups=frozenset({"events"}), scope=None)
    sub.overflow = True
    gen = sse._stream(sub, row, None, time.monotonic(), _request(), {"link": "events", "groups": ["events"]})

    out = c.portal.call(_collect, gen)
    assert any("too slow" in ch for ch in out)
    # permission removed while open: closed with a reason
    monkeypatch.setattr(sse, "CHECK_SECONDS", 0)
    c.patch(f"/api/v1/api-clients/{client['id']}", json={"capabilities": ["view"]})
    sub2 = bus.Subscriber(client_id=row.id, groups=frozenset({"events"}), scope=None)
    gen2 = sse._stream(sub2, row, None, time.monotonic(), _request(), {"link": "events", "groups": ["events"]})
    out2 = c.portal.call(_collect, gen2)
    assert any("permission_removed" in ch for ch in out2)


async def _collect(gen):
    return [chunk async for chunk in gen]
