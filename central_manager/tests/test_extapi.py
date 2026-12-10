"""External on-demand stream API (docs/ESSI-Service-doc/40_EXTERNAL_STREAM_API_PLAN.md): signed media tokens,
API clients (key shown once, scope, IP allowlist, protocols, rate limit), camera lookup by ESSI name, live / recorded
links, the signed VOD playlist, clips, fleet status, revocation for the nodes. Real app on in-memory SQLite."""

import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.extapi import tokens

STREAM = [{"profile": "main", "source_url": "rtsp://1.2.3.4/x", "record": True}]
X = "/api/ext/v1"
SECRET = "s" * 40


# ---------------------------------------------------------------- tokens (shared file with the node)

def test_token_sign_verify_and_failures():
    tok, exp = tokens.make(SECRET, "a:1", "live", 12, 60, "main", now=1000)
    assert exp == 1060
    p = tokens.verify(tok, [SECRET], now=1001)
    assert p["s"] == "a:1" and p["k"] == "live" and p["c"] == 12 and p["p"] == "main"
    assert tokens.allows_camera(p, 12) and not tokens.allows_camera(p, 13)
    assert tokens.allows_profile(p, "main") and not tokens.allows_profile(p, "sub")
    with pytest.raises(tokens.TokenError) as e:
        tokens.verify(tok, [SECRET], now=1060)
    assert e.value.code == "expired"
    with pytest.raises(tokens.TokenError) as e:
        tokens.verify(tok, ["other" * 10], now=1001)
    assert e.value.code == "bad_signature"
    head, body, mac = tok.split(".")
    forged = tokens._b64e(tokens._b64d(body).replace(b'"c":12', b'"c":13'))
    with pytest.raises(tokens.TokenError) as e:
        tokens.verify(f"{head}.{forged}.{mac}", [SECRET], now=1001)
    assert e.value.code == "bad_signature"
    for bad in ("", "v1.x", "v2.a.b", "garbage"):
        with pytest.raises(tokens.TokenError):
            tokens.verify(bad, [SECRET])
    assert tokens.verify(tok, ["old" * 20, SECRET], now=1001)  # the old secret during a change
    assert tokens.allows_camera({"c": [1, 2]}, 2) and tokens.allows_camera({"c": "*"}, 99)
    assert tokens.fingerprint(SECRET) == tokens.fingerprint(SECRET) != tokens.fingerprint("x" * 40)


def test_node_copy_of_token_file_is_identical():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    a = (root / "central_manager/app/extapi/tokens.py").read_text(encoding="utf-8")
    b = (root / "media_node/app/mediaauth/tokens.py").read_text(encoding="utf-8")
    assert a == b


# ---------------------------------------------------------------- helpers

def _app(monkeypatch):
    import main
    from app.extapi import services
    from settings.settings import settings

    monkeypatch.setattr(settings, "MEDIA_TOKEN_SECRET", SECRET)
    services._buckets.clear()
    return TestClient(main.app)


def _camera(c, name, streams=STREAM):
    r = c.post("/api/v1/cameras", json={"name": name, "streams": streams})
    assert r.status_code == 201, r.text
    return r.json()


def _client(c, name="Preksha", **kw):
    body = {"name": name, "all_cameras": True, **kw}
    r = c.post("/api/v1/api-clients", json=body)
    assert r.status_code == 201, r.text
    out = r.json()
    return out["client"], {"X-API-Key": out["api_key"]}


def _node_with(c, camera_ids, record_minutes=10):
    """A healthy node running these cameras, each with one 5-minute recording ending 1 minute ago."""
    async def make():
        from app.assignments.models import CameraAssignment
        from app.nodes.models import MediaNode, NodeState
        from app.recordings.models import RecordingSegment
        from utilities.common import utcnow

        node = await MediaNode.create(name=f"n{uuid4().hex[:6]}", api_url="http://10.0.0.5:7100", media_host="10.0.0.5",
                                      state=NodeState.ACTIVE, last_heartbeat_at=utcnow())
        now = utcnow()
        for cid in camera_ids:
            await CameraAssignment.filter(camera_id=cid).delete()
            await CameraAssignment.create(camera_id=cid, node=node, generation=1,
                                          lease_expires_at=now + timedelta(minutes=5))
            await RecordingSegment.create(
                id=uuid4(), camera_id=cid, node=node, profile="main", start_time=now - timedelta(minutes=6),
                end_time=now - timedelta(minutes=1), duration_ms=300000, size_bytes=100, codec="H264",
                config_signature="one", file_path=f"{cid}.mp4", parts=[150000, 150000])
        return node
    return c.portal.call(make)


def _err(r, status, code):
    assert r.status_code == status, r.text
    assert r.json()["error"]["code"] == code, r.text


# ---------------------------------------------------------------- clients + authentication

def test_key_shown_once_hash_only_and_auth_errors(monkeypatch):
    with _app(monkeypatch) as c:
        client, h = _client(c)
        key = h["X-API-Key"]
        assert key.startswith("snx_") and client["key_prefix"] in key
        assert "api_key" not in c.get(f"/api/v1/api-clients/{client['id']}").json()

        async def stored():
            from app.extapi.models import ApiClient
            return (await ApiClient.get(id=client["id"])).key_hash
        assert key not in c.portal.call(stored)

        assert c.get(f"{X}/me", headers=h).json()["name"] == "Preksha"
        _err(c.get(f"{X}/me"), 401, "invalid_key")
        _err(c.get(f"{X}/me", headers={"X-API-Key": key + "x"}), 401, "invalid_key")
        _err(c.get(f"{X}/me", params={"api_key": key}), 401, "invalid_key")  # never from the URL

        rotated = c.post(f"/api/v1/api-clients/{client['id']}/rotate").json()["api_key"]
        _err(c.get(f"{X}/me", headers=h), 401, "invalid_key")
        h = {"X-API-Key": rotated}
        assert c.get(f"{X}/me", headers=h).status_code == 200

        c.patch(f"/api/v1/api-clients/{client['id']}", json={"enabled": False})
        _err(c.get(f"{X}/me", headers=h), 401, "client_disabled")
        c.patch(f"/api/v1/api-clients/{client['id']}", json={"enabled": True,
                "expires_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()})
        _err(c.get(f"{X}/me", headers=h), 401, "client_disabled")
        c.patch(f"/api/v1/api-clients/{client['id']}", json={"expires_at": None, "allowed_ips": ["10.9.0.0/16"]})
        _err(c.get(f"{X}/me", headers=h), 403, "ip_not_allowed")  # TestClient comes from "testclient"
        bad = c.patch(f"/api/v1/api-clients/{client['id']}", json={"allowed_ips": ["not-an-ip"]})
        assert bad.status_code == 422
        usage = c.get(f"/api/v1/api-clients/{client['id']}/usage").json()
        assert any(u["action"] == "ext.denied" for u in usage)
        assert c.post("/api/v1/api-clients", json={"name": "preksha"}).status_code == 409  # names unique, any case

        c.delete(f"/api/v1/api-clients/{client['id']}")
        assert c.get("/api/v1/api-clients").json() == []
        _err(c.get(f"{X}/me", headers=h), 401, "invalid_key")


def test_rate_limit(monkeypatch):
    from settings.settings import settings

    with _app(monkeypatch) as c:
        monkeypatch.setattr(settings, "EXT_RATE_BURST", 3)
        monkeypatch.setattr(settings, "EXT_RATE_PER_SEC", 0.01)
        _, h = _client(c)
        codes = [c.get(f"{X}/me", headers=h).status_code for _ in range(5)]
        assert codes[:3] == [200, 200, 200] and codes[3] == 429
        assert c.get(f"{X}/me", headers=h).headers.get("retry-after") == "1"


# ---------------------------------------------------------------- cameras: names, scope, status

def test_lookup_by_name_scope_and_ambiguous(monkeypatch):
    with _app(monkeypatch) as c:
        a = _camera(c, "ja_ka_c9_p0375_a_1")
        b = _camera(c, "ja_ka_c9_p0375_f_1")
        d1 = _camera(c, "dup_cam")
        d2 = _camera(c, "DUP_CAM")
        _, h = _client(c)
        assert c.get(f"{X}/cameras/JA_KA_C9_P0375_A_1", headers=h).json()["id"] == a["id"]
        assert c.get(f"{X}/cameras/{a['id']}", headers=h).json()["name"] == "ja_ka_c9_p0375_a_1"
        assert c.get(f"{X}/cameras/id:{b['id']}", headers=h).json()["id"] == b["id"]
        r = c.get(f"{X}/cameras/dup_cam", headers=h)
        _err(r, 409, "ambiguous_name")
        assert sorted(x["id"] for x in r.json()["error"]["details"]["candidates"]) == [d1["id"], d2["id"]]
        _err(c.get(f"{X}/cameras/nope", headers=h), 404, "camera_not_found")

        page = c.get(f"{X}/cameras", params={"name": "ja_ka_c9_p0375_a_1,JA_KA_C9_P0375_F_1"}, headers=h).json()
        assert sorted(i["name"] for i in page["items"]) == ["ja_ka_c9_p0375_a_1", "ja_ka_c9_p0375_f_1"]
        assert c.get(f"{X}/cameras", params={"q": "p0375"}, headers=h).json()["total"] == 2

        dups = c.get("/api/v1/camera-names/duplicates").json()
        assert dups == [{"name": "dup_cam", "camera_ids": [d1["id"], d2["id"]]}]
        assert c.get("/api/v1/camera-names/check", params={"name": "Dup_Cam", "exclude_id": d1["id"]}).json() == [d2["id"]]

        # scope: one camera + a location subtree; everything else does not exist for this client
        c.put("/api/v1/hierarchy/schema", json={"levels": [{"key": "region", "name": "Region"},
                                                           {"key": "pole", "name": "Pole"}]})
        reg = c.post("/api/v1/hierarchy/nodes", json={"name": "Jammu", "code": "JA"}).json()
        pole = c.post("/api/v1/hierarchy/nodes", json={"name": "P0375", "parent_id": reg["id"]}).json()
        c.post("/api/v1/hierarchy/placements/assign", json={"camera_ids": [b["id"]], "node_id": pole["id"]})
        _, hs = _client(c, "VA", all_cameras=False, scopes=[{"kind": "camera", "ref_id": a["id"]},
                                                             {"kind": "location", "ref_id": reg["id"]}])
        names = sorted(i["name"] for i in c.get(f"{X}/cameras", headers=hs).json()["items"])
        assert names == ["ja_ka_c9_p0375_a_1", "ja_ka_c9_p0375_f_1"]
        _err(c.get(f"{X}/cameras/{d1['id']}", headers=hs), 404, "camera_not_found")
        assert c.get(f"{X}/cameras", params={"location": "JA"}, headers=hs).json()["total"] == 1
        located = c.get(f"{X}/cameras/ja_ka_c9_p0375_f_1", headers=hs).json()["location"]
        assert located["path"].endswith("P0375")
        assert c.get(f"{X}/me", headers=hs).json()["scope"]["cameras"] == 2
        st = c.get(f"{X}/cameras/status", headers=hs).json()
        assert st["count"] == 2 and {r["camera"] for r in st["cameras"]} == {"ja_ka_c9_p0375_a_1", "ja_ka_c9_p0375_f_1"}


def test_fleet_status_shape(monkeypatch):
    with _app(monkeypatch) as c:
        a = _camera(c, "cam_a")
        _camera(c, "cam_b")
        c.patch(f"/api/v1/cameras/{a['id']}", json={"enabled": False})
        _, h = _client(c)
        st = c.get(f"{X}/cameras/status", headers=h).json()
        assert set(st) == {"checked_at", "count", "active_count", "cameras", "unknown_cameras"}
        assert st["count"] == 2 and abs(st["checked_at"] - time.time()) < 60
        row = next(r for r in st["cameras"] if r["camera"] == "cam_a")
        assert row["status"] == "down" and row["reason"] == "disabled"
        one = c.get(f"{X}/cameras/status", params={"names": "CAM_B,ghost"}, headers=h).json()
        assert [r["camera"] for r in one["cameras"]] == ["cam_b"] and one["unknown_cameras"] == ["ghost"]
        posted = c.post(f"{X}/cameras/status", json={"names": ["cam_a"]}, headers=h).json()
        assert posted["count"] == 1


# ---------------------------------------------------------------- live, recordings, playback, clips

def test_live_links_are_signed_and_scoped(monkeypatch):
    with _app(monkeypatch) as c:
        a = _camera(c, "ja_live_1")
        _, h = _client(c, protocols=["rtsp", "hls", "vod"], link_ttl_seconds=600)
        _err(c.get(f"{X}/cameras/ja_live_1/live", headers=h), 409, "camera_unassigned")
        _node_with(c, [a["id"]])
        r = c.get(f"{X}/cameras/ja_live_1/live", headers=h)
        assert r.status_code == 200, r.text
        live = r.json()
        assert live["webrtc"] is None  # not allowed for this client
        assert live["rtsp"].startswith(f"rtsp://10.0.0.5:8554/cam-{a['id']}/main?t=")
        assert live["hls"].startswith(f"http://10.0.0.5:8888/cam-{a['id']}/main/index.m3u8?t=")
        token = parse_qs(urlsplit(live["hls"]).query)["t"][0]
        p = tokens.verify(token, [SECRET])
        assert p["k"] == "live" and p["c"] == a["id"] and p["p"] == "main" and p["s"].startswith("a:")
        assert 590 <= p["exp"] - p["iat"] <= 600
        _err(c.get(f"{X}/cameras/ja_live_1/live", params={"protocols": "webrtc"}, headers=h), 403,
             "protocol_not_allowed")
        _err(c.get(f"{X}/cameras/ja_live_1/live", params={"profile": "sub"}, headers=h), 404, "profile_not_found")
        usage = c.get(f"/api/v1/api-clients/{p['s'][2:]}/usage").json()
        assert usage[0]["action"] == "ext.live" and usage[0]["camera_id"] == a["id"]


def test_recordings_playback_and_signed_vod_playlist(monkeypatch):
    with _app(monkeypatch) as c:
        a = _camera(c, "ja_rec_1")
        _node_with(c, [a["id"]])
        _, h = _client(c)
        rec = c.get(f"{X}/cameras/ja_rec_1/recordings", headers=h).json()
        assert len(rec["spans"]) == 1 and 290 <= rec["recorded_seconds"] <= 300
        now = datetime.now(timezone.utc)
        params = {"start": (now - timedelta(minutes=5)).isoformat(), "end": (now - timedelta(minutes=2)).isoformat()}
        pb = c.get(f"{X}/cameras/ja_rec_1/playback", params=params, headers=h)
        assert pb.status_code == 200, pb.text
        url = pb.json()["url"]
        assert "/api/ext/v1/vod/index.m3u8?t=" in url
        t = parse_qs(urlsplit(url).query)["t"][0]
        pl = c.get(f"{X}/vod/index.m3u8", params={"t": t})  # no API key: the link is the authority
        assert pl.status_code == 200, pl.text
        node_urls = [line for line in pl.text.splitlines() if "/api/v1/media/" in line]
        assert node_urls and all("t=" in u for u in node_urls)
        node_tok = parse_qs(urlsplit(node_urls[-1].strip()).query)["t"][0]
        np = tokens.verify(node_tok, [SECRET])
        assert np["k"] == "rec" and np["c"] == a["id"]
        _err(c.get(f"{X}/vod/index.m3u8", params={"t": t[:-3] + "AAA"}), 401, "invalid_link")
        # epoch seconds + timestamp form
        ts = int((now - timedelta(minutes=3)).timestamp())
        assert c.get(f"{X}/cameras/ja_rec_1/playback", params={"timestamp": ts, "pre_seconds": 10},
                     headers=h).status_code == 200
        _err(c.get(f"{X}/cameras/ja_rec_1/playback", params={"start": (now - timedelta(days=3)).isoformat(),
                   "end": (now - timedelta(days=2)).isoformat()}, headers=h), 404, "no_recordings")
        _err(c.get(f"{X}/cameras/ja_rec_1/playback", params={"start": "yesterday", "end": "x"}, headers=h), 400,
             "bad_request")


def test_revoke_links_and_revoked_list(monkeypatch):
    with _app(monkeypatch) as c:
        a = _camera(c, "ja_rev_1")
        _node_with(c, [a["id"]])
        client, h = _client(c)
        now = datetime.now(timezone.utc)
        url = c.get(f"{X}/cameras/ja_rev_1/playback", headers=h, params={
            "start": (now - timedelta(minutes=5)).isoformat(), "end": (now - timedelta(minutes=2)).isoformat()}).json()["url"]
        t = parse_qs(urlsplit(url).query)["t"][0]
        assert c.get(f"{X}/vod/index.m3u8", params={"t": t}).status_code == 200
        c.post(f"/api/v1/api-clients/{client['id']}/revoke-links")
        _err(c.get(f"{X}/vod/index.m3u8", params={"t": t}), 401, "invalid_link")

        async def revoked():
            from app.extapi.services import FOREVER, revoked_subjects
            return await revoked_subjects(), FOREVER
        rv, forever = c.portal.call(revoked)
        assert f"a:{client['id']}" in rv and rv[f"a:{client['id']}"] < forever
        c.delete(f"/api/v1/api-clients/{client['id']}")
        rv, forever = c.portal.call(revoked)
        assert rv[f"a:{client['id']}"] == forever  # deleted: every link refused by the nodes


def test_clips_idempotent_by_external_ref(monkeypatch):
    with _app(monkeypatch) as c:
        a = _camera(c, "ja_clip_1")
        _node_with(c, [a["id"]])
        _, h = _client(c)
        ts = int((datetime.now(timezone.utc) - timedelta(minutes=3)).timestamp())
        body = {"camera": "JA_CLIP_1", "timestamp": ts, "pre_seconds": 10, "post_seconds": 10,
                "external_ref": "alert-7781", "metadata": {"source": "va"}}
        r1 = c.post(f"{X}/clips", json=body, headers=h)
        assert r1.status_code == 200, r1.text
        clip = r1.json()
        assert clip["status"] == "queued" and clip["metadata"] == {"source": "va"} and clip["download_url"] is None
        r2 = c.post(f"{X}/clips", json=body, headers=h).json()
        assert r2["id"] == clip["id"]
        assert c.get(f"{X}/clips/by-ref/alert-7781", headers=h).json()["id"] == clip["id"]
        assert c.get(f"{X}/clips/{clip['id']}", headers=h).json()["camera"]["name"] == "ja_clip_1"
        _, other = _client(c, "Other")
        _err(c.get(f"{X}/clips/by-ref/alert-7781", headers=other), 404, "clip_not_found")

        async def ready():
            from app.recordings.models import ExportJob, ExportState
            from utilities.common import utcnow
            await ExportJob.filter(id=clip["id"]).update(state=ExportState.READY,
                                                         expires_at=utcnow() + timedelta(hours=1))
        c.portal.call(ready)
        done = c.get(f"{X}/clips/{clip['id']}", headers=h).json()
        assert done["status"] == "completed"
        assert done["download_url"].startswith(f"http://10.0.0.5:7100/api/v1/exports/{clip['id']}/file?t=")
        p = tokens.verify(parse_qs(urlsplit(done["download_url"]).query)["t"][0], [SECRET])
        assert p["k"] == "clip" and p["x"] == clip["id"]
        _err(c.post(f"{X}/clips", json={"camera": "ja_clip_1", "start": ts - 4000, "end": ts}, headers=h), 400,
             "range_too_long")


# ---------------------------------------------------------------- our own users (MEDIA_AUTH)

def test_internal_links_signed_only_when_media_auth_on(monkeypatch):
    from settings.settings import settings

    with _app(monkeypatch) as c:
        a = _camera(c, "own_cam")
        _node_with(c, [a["id"]])
        live = c.get(f"/api/v1/cameras/{a['id']}/live").json()
        assert "?t=" not in live["streams"][0]["hls"] and live["expires_at"] is None
        assert live["streams"][0]["whep"].endswith(f"/cam-{a['id']}/main/whep")
        assert c.get("/api/v1/media/token", params={"camera_ids": str(a["id"])}).json()["token"] is None

        monkeypatch.setattr(settings, "MEDIA_AUTH", True)
        live = c.get(f"/api/v1/cameras/{a['id']}/live").json()
        s = live["streams"][0]
        assert "?t=" in s["hls"] and "?t=" in s["rtsp"] and "/whep?t=" in s["whep"] and live["expires_at"]
        p = tokens.verify(parse_qs(urlsplit(s["hls"]).query)["t"][0], [SECRET])
        assert p["s"] == "u:0" and p["k"] == "live"
        now = datetime.now(timezone.utc)
        pl = c.get(f"/api/v1/playback/{a['id']}/index.m3u8", params={
            "start": (now - timedelta(minutes=5)).isoformat(), "end": (now - timedelta(minutes=2)).isoformat()})
        assert pl.status_code == 200 and all("t=" in x for x in pl.text.splitlines() if "/api/v1/media/" in x)
        mt = c.get("/api/v1/media/token", params={"camera_ids": f"{a['id']},999"}).json()
        assert tokens.verify(mt["token"], [SECRET])["c"] == [a["id"], 999]  # admin sees all (999 is just absent)
