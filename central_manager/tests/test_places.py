"""Map place search (docs/MAP_M2D_PLAN.md §1): the GeoNames import parser, ranking, config, the online switch.
Real app on in-memory SQLite."""

import importlib.util
import pathlib

from fastapi.testclient import TestClient

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _tool():
    spec = importlib.util.spec_from_file_location("import_geonames", ROOT / "tools" / "import_geonames.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _client():
    import main

    return TestClient(main.app)


ADMIN1 = {"IN.12": "Jammu and Kashmir"}
ADMIN2 = {"IN.12.620": "Anantnag", "IN.12.621": "Srinagar"}


def _row(gid, name, lat, lon, cls="P", code="PPL", alts="", a2="620", pop=0, ascii_name=None):
    cols = [str(gid), name, ascii_name or name, alts, str(lat), str(lon), cls, code, "IN", "", "12", a2, "", "",
            str(pop), "", "1600", "Asia/Kolkata", "2024-01-01"]
    return "\t".join(cols) + "\n"


ROWS = [
    _row(1, "Srinagar", 34.0837, 74.7973, code="PPLA", a2="621", pop=975857, alts="Sirinagar,Shrinagar,SXR,https://x"),
    _row(2, "Lal Chowk", 34.0700, 74.8093, code="PPLX", a2="621"),
    _row(3, "Anantnag", 33.7311, 75.1487, code="PPLA2", pop=108505, alts="Islamabad"),
    _row(4, "Anantnag District", 33.67, 75.25, cls="A", code="ADM2"),
    _row(5, "Sangam", 33.80, 75.08),
    _row(6, "Sangam", 25.43, 81.88, pop=5000),  # far away (outside the camera area), bigger
    _row(7, "Old Fort", 34.1, 74.8, cls="S", code="CSTL"),
    _row(8, "Old Town", 34.1, 74.8, cls="P", code="PPLH"),  # historical: not kept
    _row(9, "Some Road", 34.1, 74.8, cls="R", code="RD"),  # roads: not kept
]


def test_parser_keeps_useful_places_and_spellings():
    t = _tool()
    got = [t.parse_row(r, ADMIN1, ADMIN2) for r in ROWS]
    kept = [g[0][0] for g in got if g]
    assert kept == [1, 2, 3, 4, 5, 6, 7]
    place, names = got[0]
    assert place[1:6] == ("Srinagar", "PPLA", "P", "Jammu and Kashmir", "Srinagar")
    assert dict(names) == {"srinagar": 0, "sirinagar": 1, "shrinagar": 1, "sxr": 1}  # the URL dropped
    assert dict(got[1][1]) == {"lal chowk": 0, "chowk": 2}  # later words searchable


def _seed(c):
    t = _tool()

    async def go():
        places, names = [], []
        for r in ROWS:
            g = t.parse_row(r, ADMIN1, ADMIN2)
            if g:
                places.append(g[0])
                names.extend((g[0][0], s, rank, g[0][8]) for s, rank in g[1])
        await t.import_rows(places, names)

    c.portal.call(go)
    from app.places import services

    services._count_cache = (0.0, 0)


def test_search_ranking_and_config():
    with _client() as c:
        assert c.get("/api/v1/map/config").json()["places"] == 0
        _seed(c)
        cfg = c.get("/api/v1/map/config").json()
        assert (cfg["places"], cfg["places_online"]) == (7, False)

        def names(q, **kw):
            r = c.get("/api/v1/map/places", params={"q": q, **kw})
            assert r.status_code == 200, r.text
            return [(i["name"], i["sub"]) for i in r.json()["items"]]

        assert names("srinagar")[0] == ("Srinagar", "Jammu and Kashmir")  # a place's own district is not repeated
        assert names("sirin")[0][0] == "Srinagar"  # alternate spelling
        assert names("chowk") == [("Lal Chowk", "Srinagar, Jammu and Kashmir")]  # a later word
        # same name: the one inside the camera area first, though the other is bigger
        sangam = c.get("/api/v1/map/places", params={"q": "sangam"}).json()["items"]
        assert [round(i["lat"]) for i in sangam] == [34, 25]
        # exact name before a longer name that starts with it
        assert [n for n, _ in names("anantnag")] == ["Anantnag", "Anantnag District"]
        hit = c.get("/api/v1/map/places", params={"q": "anantnag d"}).json()["items"][0]
        assert (hit["kind"], hit["kind_label"], hit["source"]) == ("ADM2", "District", "offline")
        assert names("old")[0][0] == "Old Fort"
        assert c.get("/api/v1/map/places", params={"q": "s"}).status_code == 422  # 2 letters at least
        assert names("zzz") == []


def test_online_lookup_is_off_by_default():
    with _client() as c:
        r = c.get("/api/v1/map/places", params={"q": "lal chowk", "online": "true"})
        assert r.status_code == 409


def test_online_lookup_through_central(monkeypatch):
    from app.places import services
    from settings.settings import settings

    monkeypatch.setattr(settings, "MAP_GEOCODER_ENABLED", True)
    calls = []

    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return [{"osm_type": "node", "osm_id": 42, "name": "Hazratbal", "type": "place_of_worship",
                     "display_name": "Hazratbal, Srinagar, Jammu and Kashmir, India", "lat": "34.1279", "lon": "74.8414"}]

    class FakeClient:
        def __init__(self, **kw):
            calls.append(kw["headers"]["User-Agent"])

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, params):
            assert params["countrycodes"] == "in"
            return FakeResponse()

    monkeypatch.setattr(services.httpx, "AsyncClient", FakeClient)
    services._online_cache.clear()
    with _client() as c:
        for _ in range(2):  # the second answer comes from the cache
            items = c.get("/api/v1/map/places", params={"q": "hazratbal", "online": "true"}).json()["items"]
            assert items[0]["id"] == "osm:node42"
            assert (items[0]["kind_label"], items[0]["source"], items[0]["sub"]) == (
                "Place of worship", "online", "Srinagar, Jammu and Kashmir, India")
        assert calls == ["Shah-NVR map place search"]  # one call, generic client name
        assert c.get("/api/v1/map/config").json()["places_online"] is True
