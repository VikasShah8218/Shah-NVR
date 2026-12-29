"""Map view (docs/MAP_PLAN.md): the placement rule (own point > node point > not on the map),
geo levels as layers, scope, bad points, ETag. Real app on in-memory SQLite."""

from fastapi.testclient import TestClient
from tortoise.expressions import Q

from tests.test_hierarchy import ESSI, _camera, _node, _schema

H = "/api/v1/hierarchy"


def _client():
    import main

    return TestClient(main.app)


def _place(c, cam, node_id=None, **kw):
    r = c.put(f"/api/v1/cameras/{cam['id']}/placement", json={"node_id": node_id, **kw})
    assert r.status_code == 200, r.text


def _tree(c):
    _schema(c, ESSI)
    ka = _node(c, "Kashmir", code="KA")
    an = _node(c, "Anantnag", ka["id"], code="AN")
    j1 = _node(c, "PP Sangam", an["id"], code="J1")
    p1 = _node(c, "P0130", j1["id"], code="P0130", lat=33.83, lon=75.07)
    p2 = _node(c, "P0131", j1["id"], code="P0131", lat=33.84, lon=75.08)
    return ka, an, j1, p1, p2


def test_placement_rule_layers_and_counts():
    with _client() as c:
        ka, an, j1, p1, p2 = _tree(c)
        on_pole = [_camera(c, f"ka_an_j1_p0130_f_{i}") for i in (1, 2, 3)]
        for cam in on_pole:
            _place(c, cam, p1["id"])
        own = _camera(c, "own_point")
        _place(c, own, p2["id"], lat=33.9, lon=75.2, heading=90)
        on_region = _camera(c, "on_region")
        _place(c, on_region, ka["id"])
        on_landmark = _camera(c, "on_landmark")
        _place(c, on_landmark, j1["id"])
        _camera(c, "not_placed")

        r = c.get("/api/v1/map/features")
        assert r.status_code == 200, r.text
        d = r.json()
        assert [lv["key"] for lv in d["levels"] if lv["has_geo"]] == ["pole"]
        assert [lv["key"] for lv in d["levels"]] == ["region", "district", "landmark", "pole"]
        places = {p["name"]: p for p in d["places"]}  # the filter: non-geo nodes above what is shown
        assert set(places) == {"Kashmir", "Anantnag", "PP Sangam"}
        assert places["Anantnag"]["parent_id"] == ka["id"] and places["Kashmir"]["parent_id"] is None
        nodes = {n["name"]: n for n in d["nodes"]}
        assert set(nodes) == {"P0130", "P0131"}
        assert nodes["P0130"]["cameras"] == 3 and nodes["P0131"]["cameras"] == 1
        assert nodes["P0130"]["path"] == "Kashmir / Anantnag / PP Sangam / P0130"
        assert nodes["P0130"]["ancestors"] == [ka["id"], an["id"], j1["id"]]

        cams = {x["name"]: x for x in d["cameras"]}
        assert set(cams) == {"ka_an_j1_p0130_f_1", "ka_an_j1_p0130_f_2", "ka_an_j1_p0130_f_3", "own_point"}
        first = cams["ka_an_j1_p0130_f_1"]
        assert (first["lat"], first["lon"], first["source"], first["node_id"]) == (33.83, 75.07, "node", p1["id"])
        assert first["ancestors"] == [ka["id"], an["id"], j1["id"], p1["id"]]
        assert first["state"] == "offline"  # no node runs it
        o = cams["own_point"]
        assert (o["lat"], o["lon"], o["source"], o["heading"]) == (33.9, 75.2, "own", 90)
        assert d["unplaced"] == 3 and d["bad_points"] == 0  # region, landmark without geo, not placed


def test_second_geo_level_and_bad_points():
    with _client() as c:
        _schema(c, [{"key": "district", "name": "District", "has_geo": True},
                    {"key": "pole", "name": "Pole", "has_geo": True}])
        d1 = _node(c, "Kathua", lat=32.38, lon=75.52)
        zero = _node(c, "P0000", d1["id"], lat=0, lon=0)
        cam = _camera(c, "on_zero")
        _place(c, cam, zero["id"])
        d = c.get("/api/v1/map/features").json()
        assert [lv["key"] for lv in d["levels"] if lv["has_geo"]] == ["district", "pole"]
        assert d["places"] == []  # every level has geo: nothing to filter by
        assert [n["name"] for n in d["nodes"]] == ["Kathua"]  # 0,0 is no point
        assert d["cameras"] == [] and d["unplaced"] == 1 and d["bad_points"] == 1


def test_scoped_user_sees_only_own_cameras_and_poles(monkeypatch):
    from app.auth import scope

    with _client() as c:
        _, _, _, p1, p2 = _tree(c)
        a, b = _camera(c, "cam_a"), _camera(c, "cam_b")
        _place(c, a, p1["id"])
        _place(c, b, p2["id"])

        async def only_a(p=None):
            return Q(id__in=[a["id"]])

        monkeypatch.setattr(scope, "camera_q", only_a)
        d = c.get("/api/v1/map/features").json()
        assert [x["name"] for x in d["cameras"]] == ["cam_a"]
        assert [n["name"] for n in d["nodes"]] == ["P0130"]
        assert {p["name"] for p in d["places"]} == {"Kashmir", "Anantnag", "PP Sangam"}

        r = c.post("/api/v1/map/thumbnails", json={"camera_ids": [a["id"], b["id"]]})
        assert r.json()["items"] == {str(a["id"]): None, str(b["id"]): None}  # b is not visible


def test_etag_and_config():
    with _client() as c:
        _tree(c)
        r = c.get("/api/v1/map/features")
        etag = r.headers["etag"]
        assert c.get("/api/v1/map/features", headers={"If-None-Match": etag}).status_code == 304
        _node(c, "P0999", r.json()["nodes"][0]["ancestors"][-1], lat=33.5, lon=75.0)
        assert c.get("/api/v1/map/features", headers={"If-None-Match": etag}).status_code == 200

        cfg = c.get("/api/v1/map/config").json()
        assert cfg["default_style"] == "satellite" and len(cfg["bounds"]) == 4
        assert "{z}" in cfg["terrain_url"] and cfg["terrain_exaggeration"] > 1
        assert {s["key"] for s in cfg["styles"]} == {"dark", "streets", "satellite"}


def test_thumbnails_pick_newest_chunk_sub_before_main():
    from datetime import timedelta

    from app.nodes.models import MediaNode
    from app.recordings.models import RecordingSegment, SegmentStatus
    from utilities.common import utcnow

    with _client() as c:
        cam = _camera(c, "cam_t")
        other = _camera(c, "cam_none")
        t0 = utcnow() - timedelta(hours=1)

        async def seed():
            node = await MediaNode.create(name="n1", api_url="http://10.0.0.1:7100", media_host="10.0.0.1")

            async def seg(profile, minutes, status=SegmentStatus.AVAILABLE):
                start = t0 + timedelta(minutes=minutes)
                return await RecordingSegment.create(
                    camera_id=cam["id"], profile=profile, node=node, start_time=start,
                    end_time=start + timedelta(seconds=60), duration_ms=60000, size_bytes=1, file_path="x.mp4",
                    parts=[], status=status)

            await seg("main", 30)  # newer, but main
            sub_old = await seg("sub", 10)
            sub_new = await seg("sub", 20)
            await seg("sub", 40, SegmentStatus.DELETING)  # being deleted: never
            return node.id, str(sub_old.id), str(sub_new.id)

        node_id, _, sub_new = c.portal.call(seed)
        r = c.post("/api/v1/map/thumbnails", json={"camera_ids": [cam["id"], other["id"]]})
        assert r.status_code == 200, r.text
        items = r.json()["items"]
        assert items[str(other["id"])] is None
        t = items[str(cam["id"])]
        assert (t["segment_id"], t["node_id"], t["profile"], t["at_ms"]) == (sub_new, node_id, "sub", 58000)
        assert (t["node_url"], t["node_public_url"]) == ("http://10.0.0.1:7100", None)
        assert c.post("/api/v1/map/thumbnails", json={"camera_ids": list(range(1, 52))}).status_code == 422


# ---------------------------------------------------------------- live status + events (docs/MAP_M2B_PLAN.md §2.1)
def _status(c, node, cam, st):
    r = c.post(f"/internal/v1/nodes/{node}/stream-status",
               json={"items": [{"camera_id": cam["id"], "profile": "main", "status": st}]})
    assert r.status_code == 204, r.text


def _activity(c, since=None):
    from app.map import services

    services._snapshot = None  # no 2 s sharing inside a test
    r = c.get("/api/v1/map/activity", params={"since": since} if since else {})
    assert r.status_code == 200, r.text
    return r.json()


def test_activity_states_changes_and_events(monkeypatch):
    from tests.test_events import _assign, _node as _media_node

    with _client() as c:
        node = _media_node(c)
        up, down, off = _camera(c, "up"), _camera(c, "down"), _camera(c, "off")
        for cam in (up, down, off):
            _assign(c, cam["id"], node)
        _status(c, node, up, "RECORDING")
        _status(c, node, down, "CONNECTING")
        assert c.patch(f"/api/v1/cameras/{off['id']}", json={"enabled": False}).status_code == 200

        first = _activity(c)
        assert first["states"] == {"offline": [down["id"]], "disabled": [off["id"]]}
        assert {x["id"]: x["state"] for x in first["changed"]} == {down["id"]: "offline", off["id"]: "disabled"}
        assert all(x["since"] for x in first["changed"])
        assert first["events"] == []  # the first call only gives the cursor

        # the same status again is not a change; a new one is, with its time
        _status(c, node, up, "RECORDING")
        assert _activity(c, first["cursor"])["changed"] == []
        _status(c, node, down, "STREAMING")
        ev = c.post(f"/api/v1/cameras/{up['id']}/events", json={"type": "api", "label": "person"}).json()
        nxt = _activity(c, first["cursor"])
        assert nxt["states"]["offline"] == []
        assert [(x["id"], x["state"]) for x in nxt["changed"]] == [(down["id"], "online")]
        assert [(e["id"], e["camera_id"], e["label"]) for e in nxt["events"]] == [(ev["id"], up["id"], "person")]
        assert _activity(c, nxt["cursor"])["events"] == []

        # a scoped user: own cameras only
        from app.auth import scope

        async def only_up(p=None):
            return Q(id__in=[up["id"]])

        monkeypatch.setattr(scope, "camera_q", only_up)
        scoped = _activity(c)
        assert scoped["states"] == {"offline": [], "disabled": []} and scoped["changed"] == []
        c.post(f"/api/v1/cameras/{down['id']}/events", json={"type": "api"})
        assert _activity(c, first["cursor"])["events"][0]["camera_id"] == up["id"]
        assert {e["camera_id"] for e in _activity(c, first["cursor"])["events"]} == {up["id"]}


def test_activity_events_need_the_events_licence():
    from app.license import service
    from app.license.service import Entitlements

    with _client() as c:
        cam = _camera(c, "cam")
        first = _activity(c)
        c.post(f"/api/v1/cameras/{cam['id']}/events", json={"type": "api"})
        full = service.large_unlimited()
        service.set_override(Entitlements(**{**full.__dict__, "features": full.features - {"EVENTS"}}))
        assert _activity(c, first["cursor"])["events"] == []
