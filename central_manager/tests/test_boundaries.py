"""India state outlines (docs/MAP_M2D_PLAN.md §2): the build checks that refuse a wrong map, and serving the file.
The geometry here is TEST ONLY: plain rectangles, not real borders."""

import gzip
import importlib.util
import json
import pathlib

from fastapi.testclient import TestClient

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _tool():
    spec = importlib.util.spec_from_file_location("build_boundaries", ROOT / "tools" / "build_boundaries.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _rect(w, s, e, n, **props):
    return {"type": "Feature", "properties": props,
            "geometry": {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}}


def _fc(*features):
    return {"type": "FeatureCollection", "features": list(features)}


NORTH = (73.3, 32.3, 80.5, 37.0)  # holds every must-be-in point, none of the must-be-out ones


def test_checks_accept_the_full_north_and_refuse_wrong_maps():
    t = _tool()
    states = _fc(_rect(73.3, 32.3, 76.5, 37.0, state="West"), _rect(76.5, 32.3, 80.5, 37.0, state="East"))
    assert t.check(states, _fc(_rect(*NORTH)), 2) == []

    # the outline stops short of Gilgit / Skardu / Aksai Chin: refused
    short = t.check(states, _fc(_rect(73.3, 32.3, 78.0, 35.0)), 2)
    assert any("Gilgit" in e for e in short) and any("Aksai Chin" in e for e in short)
    assert all("not the Government of India map" in e for e in short)

    # a hole where Muzaffarabad is: refused
    holed = {"type": "Polygon", "coordinates": [
        [[73.3, 32.3], [80.5, 32.3], [80.5, 37.0], [73.3, 37.0], [73.3, 32.3]],
        [[73.35, 34.2], [73.7, 34.2], [73.7, 34.6], [73.35, 34.6], [73.35, 34.2]]]}
    errs = t.check(states, _fc({"type": "Feature", "properties": {}, "geometry": holed}), 2)
    assert errs == ["Muzaffarabad (34.37, 73.471) is not inside the outline: not the Government of India map"]

    # a South Asia / world file holds Islamabad: refused
    assert any("Islamabad" in e for e in t.check(states, _fc(_rect(60, 5, 100, 40)), 2))
    # projected metres instead of degrees, wrong count, missing / repeated names
    metres = _fc(_rect(7_000_000, 3_500_000, 8_000_000, 4_200_000))
    assert any("wrong projection" in e for e in t.check(states, metres, 2))
    assert any("expected 36" in e for e in t.check(states, _fc(_rect(*NORTH)), 36))
    bad_names = _fc(_rect(73.3, 32.3, 76.5, 37.0, state=""), _rect(76.5, 32.3, 80.5, 37.0, state="East"),
                    _rect(76.5, 32.3, 80.5, 37.0, state="East"))
    errs = t.check(bad_names, _fc(_rect(*NORTH)), 3)
    assert any("no name" in e for e in errs) and any("East" in e for e in errs)


def test_assemble_marks_layers():
    t = _tool()
    out = t.assemble(_fc(_rect(*NORTH)), _fc({"type": "Feature", "properties": {},
                                              "geometry": {"type": "LineString", "coordinates": [[76.5, 32.3], [76.5, 37]]}}),
                     _fc({"type": "Feature", "properties": {"state": "West"}, "geometry": {"type": "Point", "coordinates": [75, 34]}}),
                     _fc(_rect(0, 0, 1, 1), _rect(1, 0, 2, 1)))
    assert out["states"] == 2
    assert [f["properties"] for f in out["features"]] == [
        {"layer": "outline"}, {"layer": "state_line"}, {"layer": "state_label", "name": "West"}]


def test_endpoint_serves_the_installed_file(tmp_path, monkeypatch):
    import main
    from settings.settings import settings

    monkeypatch.setattr(settings, "MAP_BOUNDARIES_FILE", str(tmp_path / "india_boundaries.json"))
    with TestClient(main.app) as c:
        assert c.get("/api/v1/map/config").json()["boundaries"] is None
        assert c.get("/api/v1/map/boundaries").status_code == 404

        body = json.dumps({"type": "FeatureCollection", "states": 2, "features": [_rect(*NORTH) | {"properties": {"layer": "outline"}}]})
        (tmp_path / "india_boundaries.json").write_text(body)
        info = c.get("/api/v1/map/config").json()["boundaries"]
        assert info["states"] == 2 and len(info["version"]) == 12

        r = c.get("/api/v1/map/boundaries")
        assert r.status_code == 200 and r.json()["features"][0]["properties"]["layer"] == "outline"
        assert r.headers["etag"] == f'"{info["version"]}"' and "max-age=86400" in r.headers["cache-control"]
        assert c.get("/api/v1/map/boundaries", headers={"If-None-Match": r.headers["etag"]}).status_code == 304

        raw = c.get("/api/v1/map/boundaries", headers={"Accept-Encoding": "gzip"})
        assert raw.headers.get("content-encoding") == "gzip" and raw.json()["states"] == 2  # httpx un-gzips
        assert gzip.decompress(gzip.compress(body.encode())) == body.encode()

        # a new build: new version, no restart
        (tmp_path / "india_boundaries.json").write_text(body.replace('"states": 2', '"states": 3'))
        assert c.get("/api/v1/map/config").json()["boundaries"]["states"] == 3
