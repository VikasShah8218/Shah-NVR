"""Location hierarchy (docs/ESSI-Service-doc/20_HIERARCHY_PLAN.md): user-defined levels (2..10), schema rules D2,
the node tree (unique siblings, move within a level, delete moves cameras up), placements, the flat index behind the
camera filters, and CSV import / export with dry run. Real app on in-memory SQLite."""

from fastapi.testclient import TestClient

STREAM = [{"profile": "main", "source_url": "rtsp://1.2.3.4/x", "record": True}]
H = "/api/v1/hierarchy"
ESSI = [{"key": "region", "name": "Region"}, {"key": "district", "name": "District"},
        {"key": "landmark", "name": "Landmark"}, {"key": "pole", "name": "Pole", "has_geo": True}]


def _client():
    import main

    return TestClient(main.app)


def _schema(c, levels, expect=200, dry_run=False):
    r = c.put(f"{H}/schema", json={"levels": levels}, params={"dry_run": dry_run})
    assert r.status_code == expect, r.text
    return r.json()


def _node(c, name, parent_id=None, expect=201, **kw):
    r = c.post(f"{H}/nodes", json={"name": name, "parent_id": parent_id, **kw})
    assert r.status_code == expect, r.text
    return r.json()


def _camera(c, name):
    r = c.post("/api/v1/cameras", json={"name": name, "streams": STREAM})
    assert r.status_code == 201, r.text
    return r.json()


def _names(page):
    return sorted(x["name"] for x in page["items"])


def _under(c, node_id, path="/api/v1/cameras/options"):
    return _names(c.get(path, params={"location_node_id": node_id}).json())


def _essi_tree(c):
    _schema(c, ESSI)
    ka = _node(c, "Kashmir", code="KA")
    an = _node(c, "Anantnag", ka["id"], code="AN")
    j1 = _node(c, "PP Sangam", an["id"], code="J1")
    p1 = _node(c, "P0130", j1["id"], code="P0130", lat=33.83, lon=75.07)
    p2 = _node(c, "P0131", j1["id"], code="P0131", lat=33.84, lon=75.08)
    return ka, an, j1, p1, p2


def test_any_number_of_levels_and_level_follows_parent():
    with _client() as c:
        assert c.get(f"{H}/schema").json()["levels"] == []
        _node(c, "X", expect=409)  # no schema yet
        _schema(c, [{"key": f"l{i}", "name": f"Level {i}"} for i in range(8)])
        parent = None
        for i in range(8):
            parent = _node(c, f"N{i}", parent["id"] if parent else None)
            assert parent["level_key"] == f"l{i}" and parent["depth"] == i
        assert parent["is_leaf_level"] and len(parent["breadcrumb"]) == 7
        _node(c, "too deep", parent["id"], expect=422)
        assert parent["path_label"] == " › ".join(f"N{i}" for i in range(8))
        _schema(c, [{"key": f"l{i}", "name": f"Level {i}"} for i in range(11)], expect=422)


def test_schema_rules_d2_and_yaml_upload():
    with _client() as c:
        templates = {t["key"]: t for t in c.get(f"{H}/templates").json()}
        assert {"essi", "building", "city"} <= set(templates)
        r = c.put(f"{H}/schema", json={"text": templates["essi"]["text"]})
        assert r.status_code == 200 and r.json()["applied"], r.text
        assert [lv["key"] for lv in c.get(f"{H}/schema").json()["levels"]] == ["region", "district", "landmark", "pole"]
        ka = _node(c, "Kashmir")
        _node(c, "Anantnag", ka["id"])
        # rename + add a level at the bottom: fine
        new = [dict(lv) for lv in ESSI] + [{"key": "camera_slot", "name": "Slot"}]
        new[0]["name"] = "Zone"
        plan = _schema(c, new, dry_run=True)
        assert not plan["applied"] and "Rename level 1: Region -> Zone" in plan["changes"]
        assert _schema(c, new)["applied"]
        # a level with nodes can't move or go away
        bad = [ESSI[1], ESSI[0], *ESSI[2:]]
        plan = _schema(c, bad, dry_run=True)
        assert plan["errors"] and not plan["applied"]
        _schema(c, bad, expect=409)
        _schema(c, ESSI[:1], expect=409)
        # an empty level may be replaced
        assert _schema(c, [*ESSI[:3], {"key": "post", "name": "Post"}])["applied"]
        assert c.put(f"{H}/schema", json={"text": "levels: [{key: Bad Key, name: x}]"}).status_code == 422
        assert c.put(f"{H}/schema", json={"text": "{{"}).status_code == 422
        _schema(c, [{"key": "lat", "name": "x"}], expect=422)


def test_siblings_unique_geo_attrs_and_move_within_level():
    with _client() as c:
        _schema(c, [{"key": "building", "name": "Building"},
                    {"key": "floor", "name": "Floor",
                     "fields": [{"key": "use", "label": "Use", "type": "select", "options": ["Office", "Store"],
                                 "required": True}]}])
        a = _node(c, "Block A", code="A")
        b = _node(c, "Block B", code="B")
        _node(c, "block a", expect=409)
        _node(c, "Other", code="a", expect=409)
        _node(c, "Block C", lat=1.0, lon=2.0, expect=422)  # building has no geo
        _node(c, "F1", a["id"], expect=422)  # required field missing
        _node(c, "F1", a["id"], attrs={"use": "Garage"}, expect=422)
        f1 = _node(c, "F1", a["id"], attrs={"use": "Office"})
        assert f1["attrs"] == {"use": "Office"} and f1["level_key"] == "floor"
        _node(c, "F1", b["id"], attrs={"use": "Store"})
        cam = _camera(c, "Cam1")
        c.post(f"{H}/placements/assign", json={"camera_ids": [cam["id"]], "node_id": f1["id"]})
        assert _under(c, a["id"]) == ["Cam1"]
        assert c.patch(f"{H}/nodes/{f1['id']}", json={"parent_id": b["id"]}).status_code == 409  # B has an F1
        moved = c.patch(f"{H}/nodes/{f1['id']}", json={"parent_id": b["id"], "name": "F2"})
        assert moved.status_code == 200 and moved.json()["path_label"] == "Block B › F2"
        assert _under(c, a["id"]) == [] and _under(c, b["id"]) == ["Cam1"]
        assert c.patch(f"{H}/nodes/{f1['id']}", json={"parent_id": None}).status_code == 422  # floor can't be top
        assert c.patch(f"{H}/nodes/{a['id']}", json={"parent_id": b["id"]}).status_code == 422  # not a level down


def test_placement_filters_index_and_effective_point():
    with _client() as c:
        ka, an, j1, p1, p2 = _essi_tree(c)
        cams = {n: _camera(c, n) for n in ("ka_an_j1_p0130_a_1", "ka_an_j1_p0131_f_1", "loose")}
        r = c.put(f"/api/v1/cameras/{cams['ka_an_j1_p0130_a_1']['id']}/placement", json={"node_id": p1["id"]})
        assert r.status_code == 200 and r.json()["effective_lat"] == 33.83
        assert r.json()["path_label"] == "Kashmir › Anantnag › PP Sangam › P0130"
        r = c.put(f"/api/v1/cameras/{cams['ka_an_j1_p0131_f_1']['id']}/placement",
                  json={"node_id": p2["id"], "lat": 1.5, "lon": 2.5, "heading": 90})
        assert r.json()["effective_lat"] == 1.5  # own point wins (D7)
        for node in (ka, an, j1):
            assert _under(c, node["id"]) == ["ka_an_j1_p0130_a_1", "ka_an_j1_p0131_f_1"]
            assert _under(c, node["id"], "/api/v1/cameras") == ["ka_an_j1_p0130_a_1", "ka_an_j1_p0131_f_1"]
        assert _under(c, p1["id"]) == ["ka_an_j1_p0130_a_1"]
        direct = c.get("/api/v1/cameras/options", params={"location_node_id": j1["id"], "location_direct": True})
        assert direct.json()["total"] == 0  # the cameras sit on poles, not on the landmark itself
        assert _names(c.get("/api/v1/cameras/options", params={"unplaced": True}).json()) == ["loose"]
        opt = c.get("/api/v1/cameras/options", params={"q": "p0130"}).json()["items"][0]
        assert opt["location_node_id"] == p1["id"] and opt["location_path"].endswith("P0130")
        full = c.get(f"/api/v1/cameras/{cams['loose']['id']}").json()
        assert full["location"] is None
        tree = c.get(f"{H}/nodes").json()["items"][0]
        assert (tree["name"], tree["cameras_total"], tree["child_nodes"]) == ("Kashmir", 2, 1)
        assert c.get(f"{H}/nodes", params={"parent_id": j1["id"]}).json()["items"][0]["cameras_direct"] == 1
        found = c.get(f"{H}/nodes/search", params={"q": "sangam", "level": "landmark"}).json()
        assert [n["id"] for n in found["items"]] == [j1["id"]]
        assert c.get(f"{H}/nodes/search", params={"q": "p0131"}).json()["items"][0]["id"] == p2["id"]  # by code
        assert c.get("/api/v1/cameras/options", params={"location_node_id": 999}).status_code == 404
        # clear a placement completely
        c.put(f"/api/v1/cameras/{cams['ka_an_j1_p0130_a_1']['id']}/placement", json={})
        assert c.get(f"/api/v1/cameras/{cams['ka_an_j1_p0130_a_1']['id']}/placement").json() is None
        assert _under(c, ka["id"]) == ["ka_an_j1_p0131_f_1"]
        assert c.post(f"{H}/reindex").json()["rows"] == 4


def test_delete_moves_cameras_up_and_never_touches_cameras():
    with _client() as c:
        ka, an, j1, p1, p2 = _essi_tree(c)
        cam = _camera(c, "Cam")
        c.post(f"{H}/placements/assign", json={"camera_ids": [cam["id"]], "node_id": p1["id"]})
        assert c.delete(f"{H}/nodes/{an['id']}").status_code == 409  # has locations below
        r = c.delete(f"{H}/nodes/{p1['id']}")
        assert r.json() == {"nodes": 1, "cameras_moved": 1}
        assert c.get(f"/api/v1/cameras/{cam['id']}").json()["location"]["node_id"] == j1["id"]
        r = c.delete(f"{H}/nodes/{an['id']}", params={"subtree": True})
        assert r.json() == {"nodes": 3, "cameras_moved": 1}
        assert c.get(f"/api/v1/cameras/{cam['id']}").json()["location"]["node_id"] == ka["id"]
        assert _under(c, ka["id"]) == ["Cam"]
        c.delete(f"{H}/nodes/{ka['id']}")
        assert c.get(f"/api/v1/cameras/{cam['id']}").status_code == 200
        assert c.get(f"/api/v1/cameras/{cam['id']}/placement").json() is None  # nothing left to keep
        # deleting the camera removes its placement and index rows
        ka2 = _node(c, "Kashmir")
        c.post(f"{H}/placements/assign", json={"camera_ids": [cam["id"]], "node_id": ka2["id"]})
        assert c.delete(f"/api/v1/cameras/{cam['id']}").status_code == 204
        assert c.get(f"{H}/nodes").json()["items"][0]["cameras_total"] == 0


ESSI_CSV = """region,region_code,district,district_code,landmark,landmark_code,pole,pole_code,lat,lon
Kashmir,KA,Anantnag,AN,PP Sangam,J1,P0130,P0130,33.8316151,75.0708465
Kashmir,KA,Anantnag,AN,PP Sangam,J1,P0131,P0131,33.8316076,75.0707261
Jammu,JA,Kathua,KA,Palli,C2,P0020,P0020,32.4225429,75.4477586
Jammu,JA,,,Palli,C2,P0021,P0021,1,2
Kashmir,KA,Anantnag,AN,PP Sangam,J1,P0132,P0132,33.1,
"""


def test_csv_import_dry_run_then_apply_and_export_round_trip():
    with _client() as c:
        _schema(c, ESSI)
        dry = c.post(f"{H}/nodes/import", json={"csv": ESSI_CSV}).json()
        assert dry["dry_run"] and dry["rows"] == 5 and dry["created"] == 3
        assert [e["row"] for e in dry["errors"]] == [4, 5]  # a gap; lat without lon
        assert c.get(f"{H}/schema").json()["nodes"] == 0  # rolled back
        real = c.post(f"{H}/nodes/import", json={"csv": ESSI_CSV, "dry_run": False}).json()
        assert (real["created"], real["unchanged"], len(real["errors"])) == (3, 0, 2)
        assert c.get(f"{H}/schema").json()["nodes"] == 2 + 2 + 2 + 3
        again = c.post(f"{H}/nodes/import", json={"csv": ESSI_CSV, "dry_run": False}).json()
        assert (again["created"], again["updated"], again["unchanged"]) == (0, 0, 3)
        renamed = ESSI_CSV.replace("PP Sangam", "Sangam Chowk")
        assert c.post(f"{H}/nodes/import", json={"csv": renamed, "dry_run": False}).json()["updated"] == 1
        exported = c.get(f"{H}/nodes/export")
        assert exported.status_code == 200 and exported.headers["content-type"].startswith("text/csv")
        text = exported.content.decode("utf-8-sig")
        assert text.splitlines()[0] == "region,region_code,district,district_code,landmark,landmark_code,pole,pole_code,lat,lon"
        assert "Kashmir,KA,Anantnag,AN,Sangam Chowk,J1,P0130,P0130,33.8316151,75.0708465" in text
        assert c.post(f"{H}/nodes/import", json={"csv": text, "dry_run": False}).json()["created"] == 0


def test_placements_csv_by_camera_name_or_id():
    with _client() as c:
        _schema(c, ESSI)
        c.post(f"{H}/nodes/import", json={"csv": ESSI_CSV, "dry_run": False})
        a = _camera(c, "ka_an_j1_p0130_a_1")
        _camera(c, "ka_an_j1_p0131_f_1")
        _camera(c, "dup")
        _camera(c, "dup")
        csv = ("camera,region,district,landmark_code,pole_code,heading\n"
               "ka_an_j1_p0130_a_1,Kashmir,Anantnag,J1,P0130,45\n"
               "KA_AN_J1_P0131_F_1,Kashmir,Anantnag,J1,P0131,\n"
               "dup,Kashmir,,,,\n"
               "nope,Kashmir,,,,\n"
               "ka_an_j1_p0130_a_1,Kashmir,,,,\n"
               f"{a['id']},Kashmir,Anantnag,J9,,\n")
        dry = c.post(f"{H}/placements/import", json={"csv": csv}).json()
        assert dry["created"] == 2 and [e["row"] for e in dry["errors"]] == [3, 4, 5, 6]
        assert c.get("/api/v1/cameras/options", params={"unplaced": True}).json()["total"] == 4
        c.post(f"{H}/placements/import", json={"csv": csv, "dry_run": False})
        kashmir = c.get(f"{H}/nodes/search", params={"q": "kashmir"}).json()["items"][0]
        assert _under(c, kashmir["id"]) == ["ka_an_j1_p0130_a_1", "ka_an_j1_p0131_f_1"]
        assert c.get(f"/api/v1/cameras/{a['id']}/placement").json()["heading"] == 45
        text = c.get(f"{H}/placements/export").content.decode("utf-8-sig")
        assert f"{a['id']},ka_an_j1_p0130_a_1,Kashmir,KA,Anantnag,AN,PP Sangam,J1,P0130,P0130,,,45.0" in text
        back = c.post(f"{H}/placements/import", json={"csv": text, "dry_run": False}).json()
        assert back["unchanged"] == 4 and back["errors"] == [] and back["created"] == 0
