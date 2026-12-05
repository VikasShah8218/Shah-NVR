"""External Video Store (docs/ESSI-Service-doc/30_EXTERNAL_VIDEO_STORE_PLAN.md): the ENS handoff contract exactly as
ENS sends it (ENS_VMS_INTEGRATION.md §5), node download jobs, retention, the user API. Real app on in-memory SQLite."""

import base64
import hashlib
import hmac
import json
import time
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

SECRET = "ens-shared-key-for-tests-0123456789"
ORIGIN = "https://sentinel-bridge.samsara-smartworld.com"
ROOM = "bridge-1a2b3c4d"
PATH = f"/api/v1/integrations/ens/satark-alert-meetings/{ROOM}/recordings"


def ens_headers(body: bytes, secret: str = SECRET, ts: int | None = None, path: str = PATH) -> dict:
    """The ENS code, app/services/vms_bridge_delivery.py -> _auth_headers (signs the path it calls, /api/v1/...)."""
    timestamp = str(int(time.time()) if ts is None else ts)
    canonical = f"{timestamp}.POST.{path}.{hashlib.sha256(body).hexdigest()}"
    signature = hmac.new(secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()
    return {"Content-Type": "application/json", "X-ENS-Timestamp": timestamp, "X-ENS-Signature": signature}


def manifest(files=("composite.mp4",), expires: int | None = None, room: str = ROOM) -> bytes:
    exp = expires or int(time.time()) + 86400
    recs = [{"filename": f, "url": f"{ORIGIN}/recordings/folder/{f}?expires={exp}&for=vms&sig={'a' * 64}",
             "size_bytes": 1000 + i, "content_type": "video/mp4", "created_at": "2026-12-01T11:41:10+05:30",
             "duration_seconds": None, "scope": "room_composite" if i == 0 else "participant",
             "participant": None if i == 0 else {"identity": f"trinetra:{i}", "display_name": f"User {i}"},
             "metadata": {}} for i, f in enumerate(files)]
    body = {"source_system": "trinetra", "handoff_type": "external_integration_meeting_recording",
            "source_app": "trinetra", "reason": "external_meeting_ended", "room_name": room, "meet_id": room,
            "title": "Notify Meeting - Joint session", "description": "Follow-up for alert 12345", "status": "closed",
            "created_at": "2026-12-01T11:27:54+05:30", "started_at": "2026-12-01T11:28:10+05:30",
            "ended_at": "2026-12-01T11:41:02+05:30", "alert": {"message": "Fire", "event_type": "fire"},
            "created_by": {"display_name": "Control Room 1", "username": "control1"}, "target_satark_user_ids": [],
            "participants": [{"identity": "trinetra:1", "display_name": "ESSI ADMIN", "role": "participant",
                              "status": "left"}],
            "recordings": recs, "metadata": {}}
    return json.dumps(body, separators=(",", ":")).encode("utf-8")  # compact, like ENS


@pytest.fixture
def c(monkeypatch):
    import main
    from app.extvideo import ens_router
    from settings.settings import settings

    monkeypatch.setattr(settings, "EXTVIDEO_ENABLED", True)
    monkeypatch.setattr(settings, "ENS_HMAC_SECRET", SECRET)
    monkeypatch.setattr(settings, "ENS_DOWNLOAD_ORIGINS", ORIGIN)
    monkeypatch.setattr(settings, "EXTVIDEO_NODE_ID", None)
    ens_router._buckets.clear()
    with TestClient(main.app) as client:
        yield client


def post(c, body: bytes, headers: dict | None = None, path: str = PATH):
    return c.post(path, content=body, headers=headers if headers is not None else ens_headers(body))


def node(c) -> int:
    async def make():
        from app.nodes.models import MediaNode, NodeState
        from utilities.common import utcnow
        n = await MediaNode.create(name=f"n{uuid4().hex[:6]}", api_url="http://10.0.0.5:7100", media_host="10.0.0.5",
                                   state=NodeState.ACTIVE, last_heartbeat_at=utcnow(),
                                   metrics={"extvideo": {"enabled": True, "free_bytes": 10 ** 12}})
        return n.id
    return c.portal.call(make)


# ---------------------------------------------------------------- the ENS contract

def test_handoff_accepted_with_exact_answer(c):
    body = manifest(("composite.mp4", "participant-1.mp4"))
    r = post(c, body)
    assert r.status_code == 200, r.text
    out = r.json()
    assert set(out) == {"success", "room_name", "accepted", "updated", "skipped", "video_ids"}
    assert (out["success"], out["room_name"], out["accepted"], out["updated"], out["skipped"]) == (True, ROOM, 2, 0, 0)
    assert len(out["video_ids"]) == 2 and all(v.startswith("ev_") and len(v) == 27 for v in out["video_ids"])


def test_empty_manifest_signature_test_from_the_ens_doc(c):
    """ENS_VMS_INTEGRATION.md §11.6: the live connection test sends {"recordings":[]}."""
    room = "ens-signature-test"
    path = f"/api/v1/integrations/ens/satark-alert-meetings/{room}/recordings"
    body = b'{"recordings":[]}'
    r = c.post(path, content=body, headers=ens_headers(body, path=path))
    assert r.status_code == 200, r.text
    assert r.json() == {"success": True, "room_name": room, "accepted": 0, "updated": 0, "skipped": 0, "video_ids": []}
    assert c.get("/api/v1/extvideo/collections").json()["total"] == 0  # "VMS stores nothing"
    assert c.post(path, content=body, headers=ens_headers(body, path=path)).status_code == 200  # same request: a replay


def test_auth_failures_use_the_reference_texts(c, monkeypatch):
    body = manifest()
    assert post(c, body, ens_headers(body, secret="wrong")).json() == {"detail": "signature mismatch"}
    assert post(c, body, ens_headers(body, ts=int(time.time()) - 301)).json() == {"detail": "timestamp outside allowed skew"}
    assert post(c, body, {"Content-Type": "application/json"}).json() == \
        {"detail": "missing signature or timestamp header"}
    h = ens_headers(body)
    h["X-ENS-Timestamp"] = "soon"
    assert post(c, body, h).status_code == 401
    h = ens_headers(body)
    tampered = body.replace(b"Joint", b"Jointx")
    assert post(c, tampered, h).json() == {"detail": "signature mismatch"}
    from settings.settings import settings
    monkeypatch.setattr(settings, "ENS_HMAC_SECRET", "")
    r = post(c, body)
    assert r.status_code == 401 and r.json() == {"detail": "Authentication failed"}


def test_base64_key_sha256_prefix_and_old_key(c, monkeypatch):
    from settings.settings import settings
    raw = b"\x01\x02binary-key-material\xff"
    monkeypatch.setattr(settings, "ENS_HMAC_SECRET", base64.b64encode(raw).decode())
    body = manifest()
    ts = str(int(time.time()))
    canonical = f"{ts}.POST.{PATH}.{hashlib.sha256(body).hexdigest()}".encode()
    sig = hmac.new(raw, canonical, hashlib.sha256).hexdigest()  # ENS signing with the decoded bytes
    r = post(c, body, {"Content-Type": "application/json", "X-ENS-Timestamp": ts, "X-ENS-Signature": f"sha256={sig}"})
    assert r.status_code == 200, r.text
    monkeypatch.setattr(settings, "ENS_HMAC_SECRET", "new-key-" + "x" * 30)
    monkeypatch.setattr(settings, "ENS_HMAC_SECRET_OLD", SECRET)
    body2 = manifest(("other.mp4",))
    assert post(c, body2).status_code == 200  # still signed with the old key during the change


def test_replay_counts_skipped_and_resend_updates(c):
    body = manifest(("a.mp4", "b.mp4"))
    now = int(time.time())
    h = ens_headers(body, ts=now)
    first = post(c, body, h).json()
    again = post(c, body, h).json()  # the identical signed request
    assert (again["accepted"], again["updated"], again["skipped"]) == (0, 0, 2)
    assert again["video_ids"] == first["video_ids"]
    fresh = post(c, body, ens_headers(body, ts=now - 5)).json()  # ENS retry: signed afresh
    assert (fresh["accepted"], fresh["updated"], fresh["skipped"]) == (0, 2, 0)
    assert fresh["video_ids"] == first["video_ids"]


def test_url_policy_checks_every_link_before_saving(c):
    body = json.loads(manifest(("a.mp4", "b.mp4")))
    body["recordings"][1]["url"] = "https://evil.example.com/recordings/x.mp4?expires=1&for=vms&sig=a"
    raw = json.dumps(body, separators=(",", ":")).encode()
    r = post(c, raw)
    assert r.status_code == 400 and r.json() == {"detail": "recording URL is not permitted"}
    status = c.get("/api/v1/extvideo/status").json()
    assert sum(status["counts"].values()) == 0  # nothing half-saved
    for bad in ("http://sentinel-bridge.samsara-smartworld.com/x.mp4", f"{ORIGIN}/a b.mp4", f"{ORIGIN}/x#y",
                f"{ORIGIN}:8443/x.mp4"):
        body["recordings"][1]["url"] = bad
        raw = json.dumps(body, separators=(",", ":")).encode()
        assert post(c, raw).status_code == 400, bad


def test_bad_bodies(c):
    for raw, detail in ((b"[1,2]", "invalid JSON body"), (b"not json", "invalid JSON body"),
                        (b'{"recordings":{"a":1}}', "recordings must be a list")):
        r = post(c, raw)
        assert r.status_code == 400 and r.json() == {"detail": detail}, raw
    body = json.loads(manifest())
    body["recordings"][0]["size_bytes"] = "lots"
    raw = json.dumps(body, separators=(",", ":")).encode()
    assert post(c, raw).json() == {"detail": "invalid recording size"}
    body["recordings"] = [{"filename": "x.mp4"}, "junk"]  # no url / not an object -> skipped
    raw = json.dumps(body, separators=(",", ":")).encode()
    assert post(c, raw).json()["skipped"] == 2


def test_module_off_answers_404(c, monkeypatch):
    from settings.settings import settings
    monkeypatch.setattr(settings, "EXTVIDEO_ENABLED", False)
    assert post(c, manifest()).status_code == 404


def test_receipts_limit_answers_503(c, monkeypatch):
    from settings.settings import settings
    monkeypatch.setattr(settings, "ENS_MAX_RECEIPTS", 1)
    assert post(c, manifest(("a.mp4",))).status_code == 200
    assert post(c, manifest(("b.mp4",))).json() == {"detail": "ENS handoff intake is busy"}


# ---------------------------------------------------------------- node jobs

def test_claim_progress_complete_and_play_link(c, monkeypatch):
    from settings.settings import settings
    ids = post(c, manifest(("composite.mp4", "p1.mp4"))).json()["video_ids"]
    nid = node(c)
    job = c.post("/internal/v1/extvideo/claim", json={"node_id": nid, "free_bytes": 10 ** 9}).json()
    assert job["id"] == ids[0] and job["url"].startswith(ORIGIN) and job["collection_ref"] == ROOM
    assert job["attempt"] == 1 and job["max_attempts"] == 5 and job["link_expires_at"] > time.time()
    assert c.post(f"/internal/v1/extvideo/{job['id']}/progress", json={"node_id": nid, "received_bytes": 10}).status_code == 204
    assert c.post(f"/internal/v1/extvideo/{job['id']}/progress", json={"node_id": nid + 99}).status_code == 409
    r = c.post(f"/internal/v1/extvideo/{job['id']}/complete", json={
        "node_id": nid, "relpath": f"2026-12-05/{job['id']}/composite.mp4", "size_bytes": 1000, "sha256": "ab" * 32,
        "duration_seconds": 12.5})
    assert r.status_code == 204, r.text
    page = c.get("/api/v1/extvideo/collections").json()
    assert page["total"] == 1 and page["items"][0]["items_ready"] == 1 and page["items"][0]["items_total"] == 2
    detail = c.get(f"/api/v1/extvideo/collections/{page['items'][0]['id']}").json()
    assert [f["scope"] for f in detail["files"]] == ["room_composite", "participant"]
    assert detail["files"][0]["status"] == "completed" and detail["files"][0]["duration_seconds"] == 12.5
    assert detail["files"][1]["participant_name"] == "User 1"
    assert detail["alert"]["message"] == "Fire" and detail["participants"][0]["display_name"] == "ESSI ADMIN"
    link = c.get(f"/api/v1/extvideo/items/{ids[0]}/link").json()
    assert link["url"] == f"http://10.0.0.5:7100/api/v1/extvideo/{ids[0]}/file" and link["expires_at"] is None
    monkeypatch.setattr(settings, "MEDIA_AUTH", True)
    monkeypatch.setattr(settings, "MEDIA_TOKEN_SECRET", "m" * 40)
    link = c.get(f"/api/v1/extvideo/items/{ids[0]}/link", params={"download": True}).json()
    assert "download=1" in link["url"] and "t=v1." in link["url"] and link["expires_at"]
    from app.extapi import media, tokens
    tok = link["url"].split("t=")[1]
    payload = media.verify(tok)
    assert payload["k"] == "xv" and payload["x"] == ids[0]
    assert "xv" in tokens.KINDS
    assert c.get(f"/api/v1/extvideo/items/{ids[1]}/link").status_code == 409  # not stored yet
    # a completed file is skipped by a later ENS re-send
    body = manifest(("composite.mp4", "p1.mp4"))
    again = post(c, body, ens_headers(body, ts=int(time.time()) - 2)).json()
    assert (again["skipped"], again["updated"]) == (1, 1)
    # ENS admin reads keep the reference shape
    meetings = c.get("/api/v1/integrations/ens/satark-alert-meetings").json()
    assert meetings["success"] and meetings["total"] == 1
    m = meetings["meetings"][0]
    assert m["room_name"] == ROOM and m["participant_count"] == 1 and len(m["recordings"]) == 2
    assert c.get("/api/v1/integrations/ens/satark-alert-meetings/nope").status_code == 404


def test_fail_backoff_then_error_and_retry(c, monkeypatch):
    from settings.settings import settings
    monkeypatch.setattr(settings, "ENS_MAX_ATTEMPTS", 2)
    [vid] = post(c, manifest()).json()["video_ids"]
    nid = node(c)
    job = c.post("/internal/v1/extvideo/claim", json={"node_id": nid}).json()
    assert c.post(f"/internal/v1/extvideo/{job['id']}/fail", json={"node_id": nid, "message": "timeout"}).json() == \
        {"status": "pending"}
    assert c.post("/internal/v1/extvideo/claim", json={"node_id": nid}).json() is None  # waits 60 s

    async def due():
        from app.extvideo.models import ExtVideoItem
        await ExtVideoItem.filter(id=vid).update(next_try_at=None)
    c.portal.call(due)
    job = c.post("/internal/v1/extvideo/claim", json={"node_id": nid}).json()
    assert job["attempt"] == 2
    assert c.post(f"/internal/v1/extvideo/{vid}/fail", json={"node_id": nid, "message": "HTTP 403"}).json() == \
        {"status": "error"}
    detail = c.get("/api/v1/extvideo/collections").json()["items"][0]
    assert detail["items_failed"] == 1
    r = c.post(f"/api/v1/extvideo/items/{vid}/retry")
    assert r.status_code == 200 and r.json()["status"] == "pending" and r.json()["attempts"] == 0
    assert c.post(f"/api/v1/extvideo/items/{vid}/retry").status_code == 409  # not failed any more


def test_fixed_node_free_space_and_expired_link(c, monkeypatch):
    from settings.settings import settings
    post(c, manifest(("big.mp4",)))
    a, b = node(c), node(c)
    monkeypatch.setattr(settings, "EXTVIDEO_NODE_ID", b)
    assert c.post("/internal/v1/extvideo/claim", json={"node_id": a}).json() is None
    assert c.post("/internal/v1/extvideo/claim", json={"node_id": b, "free_bytes": 10}).json() is None  # no room
    assert c.post("/internal/v1/extvideo/claim", json={"node_id": b, "free_bytes": 10 ** 6}).json()["id"]
    # a pending file whose link expired becomes an error (only a new handoff brings a fresh link)
    post(c, manifest(("old.mp4",), expires=int(time.time()) + 2, room="bridge-00000002"),
         path="/api/v1/integrations/ens/satark-alert-meetings/bridge-00000002/recordings",
         headers=ens_headers(manifest(("old.mp4",), expires=int(time.time()) + 2, room="bridge-00000002"),
                             path="/api/v1/integrations/ens/satark-alert-meetings/bridge-00000002/recordings"))

    async def expire():
        from app.extvideo.models import ExtVideoItem
        from utilities.common import utcnow
        await ExtVideoItem.filter(original_filename="old.mp4").update(link_expires_at=utcnow() - timedelta(seconds=1))
    c.portal.call(expire)
    assert c.post("/internal/v1/extvideo/claim", json={"node_id": b}).json() is None
    page = c.get("/api/v1/extvideo/collections", params={"state": "failed"}).json()
    assert page["total"] == 1 and page["items"][0]["external_ref"] == "bridge-00000002"


def test_lease_expiry_requeues_and_retention_deletes(c, monkeypatch):
    from settings.settings import settings
    [vid] = post(c, manifest()).json()["video_ids"]
    nid = node(c)
    c.post("/internal/v1/extvideo/claim", json={"node_id": nid})

    async def stale():
        from app.extvideo.models import ExtVideoItem
        from utilities.common import utcnow
        await ExtVideoItem.filter(id=vid).update(lease_expires_at=utcnow() - timedelta(seconds=1))
    c.portal.call(stale)
    job = c.post("/internal/v1/extvideo/claim", json={"node_id": nid}).json()
    assert job["id"] == vid and job["attempt"] == 2
    c.post(f"/internal/v1/extvideo/{vid}/complete", json={"node_id": nid, "relpath": "x/y.mp4", "size_bytes": 5})

    async def old():
        from app.extvideo.models import ExtVideoItem
        from app.extvideo.services import retention_tick
        from utilities.common import utcnow
        await ExtVideoItem.filter(id=vid).update(expires_at=utcnow() - timedelta(seconds=1))
        await retention_tick()
    c.portal.call(old)
    assert c.get(f"/internal/v1/extvideo/deletions", params={"node_id": nid}).json() == [{"id": vid, "relpath": "x/y.mp4"}]
    assert c.post(f"/internal/v1/extvideo/{vid}/deleted", json={"node_id": nid}).status_code == 204
    assert c.get(f"/internal/v1/extvideo/deletions", params={"node_id": nid}).json() == []
    assert c.get(f"/api/v1/extvideo/items/{vid}/link").status_code == 404
    status = c.get("/api/v1/extvideo/status").json()
    assert status["counts"]["deleted"] == 1 and status["enabled"] and status["ens_key_set"]
    assert len(status["ens_key_fingerprint"]) == 8 and status["ens_origins"] == [ORIGIN]


def test_user_delete_and_filters(c):
    ids = post(c, manifest(("a.mp4", "b.mp4"))).json()["video_ids"]
    nid = node(c)
    job = c.post("/internal/v1/extvideo/claim", json={"node_id": nid}).json()
    c.post(f"/internal/v1/extvideo/{job['id']}/complete", json={"node_id": nid, "relpath": "r/a.mp4", "size_bytes": 7})
    assert c.get("/api/v1/extvideo/collections", params={"q": "joint"}).json()["total"] == 1
    assert c.get("/api/v1/extvideo/collections", params={"q": "nothing-like-it"}).json()["total"] == 0
    assert c.get("/api/v1/extvideo/collections", params={"source_system": "satark"}).json()["total"] == 0
    assert c.get("/api/v1/extvideo/collections", params={"start": "2020-01-01T00:00:00Z"}).json()["total"] == 1
    assert c.get("/api/v1/extvideo/collections", params={"start": "yesterday"}).status_code == 422
    for state, n in (("ready", 1), ("active", 1), ("failed", 0)):  # one file stored, one waiting
        assert c.get("/api/v1/extvideo/collections", params={"state": state}).json()["total"] == n, state
    assert c.delete(f"/api/v1/extvideo/items/{ids[0]}").status_code == 204  # stored -> its node removes it
    assert c.get("/internal/v1/extvideo/deletions", params={"node_id": nid}).json()[0]["id"] == ids[0]
    assert c.get("/api/v1/extvideo/collections").json()["total"] == 1  # one file left: still listed
    assert c.delete(f"/api/v1/extvideo/items/{ids[1]}").status_code == 204  # nothing stored -> gone at once
    assert c.get(f"/api/v1/extvideo/items/{ids[1]}/link").status_code == 404
    assert c.get("/api/v1/extvideo/collections").json()["total"] == 0  # no file left: off the list at once
    # ENS sending the meeting again does not bring back what a user deleted
    again = post(c, manifest(("a.mp4", "b.mp4")), ens_headers(manifest(("a.mp4", "b.mp4")), ts=int(time.time()) - 7)).json()
    assert again["skipped"] == 2 and c.get("/api/v1/extvideo/collections").json()["total"] == 0


def test_delete_whole_meeting(c):
    post(c, manifest(("a.mp4", "b.mp4")))
    cid = c.get("/api/v1/extvideo/collections").json()["items"][0]["id"]
    assert c.delete(f"/api/v1/extvideo/collections/{cid}").status_code == 204
    assert c.get("/api/v1/extvideo/collections").json()["total"] == 0
    assert c.get("/api/v1/extvideo/status").json()["counts"]["deleted"] == 2
    assert c.delete(f"/api/v1/extvideo/collections/{cid}").status_code == 204  # again: harmless


def test_ens_signing_helper_matches_the_ens_formula(monkeypatch):
    from settings.settings import settings
    monkeypatch.setattr(settings, "ENS_HMAC_SECRET", SECRET)
    from app.extvideo import ens_auth
    body = b'{"recordings":[]}'
    ts = 1796200000
    assert ens_auth.sign(SECRET, ROOM, body, ts) == ens_headers(body, ts=ts)["X-ENS-Signature"]
    rid, exp = ens_auth.verify_handoff(ROOM, str(ts), ens_auth.sign(SECRET, ROOM, body, ts), body, now=ts)
    assert len(rid) == 64 and exp == ts + 300
