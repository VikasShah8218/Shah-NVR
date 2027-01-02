"""The web app served by central (docs/WEB_APP_SERVING_PLAN.md)."""

import asyncio

import httpx
import pytest

from app.webapp import services as webapp
from main import app
from settings.settings import settings

INDEX = "<!doctype html><html><head><title>NVR</title></head><body><div id=root></div></body></html>"
BIG_JS = "console.log('x');\n" * 200


@pytest.fixture
def dist(tmp_path, monkeypatch):
    root = tmp_path / "web"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text(INDEX, encoding="utf-8")
    (root / "assets" / "index-abc123.js").write_bytes(BIG_JS.encode())
    (root / "logo.svg").write_text("<svg/>", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("outside", encoding="utf-8")
    monkeypatch.setattr(settings, "WEB_DIST_DIR", str(root))
    monkeypatch.setattr(settings, "WEB_APP_ENABLED", True)
    webapp._cache.clear()
    return root


def call(method: str, path: str, **headers) -> httpx.Response:
    async def go():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://cm:8000") as client:
            return await client.request(method, path, headers=headers)

    return asyncio.run(go())


def test_index_at_root_with_marker(dist):
    r = call("GET", "/")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert r.headers["cache-control"] == "no-cache"
    assert '<meta name="snvr-served-by" content="central">' in r.text
    assert "<title>NVR</title>" in r.text


def test_app_pages_fall_back_to_index(dist):
    for path in ("/playback", "/cameras/12", "/live/screen/2", "/auth/callback"):
        r = call("GET", path)
        assert r.status_code == 200, path
        assert "snvr-served-by" in r.text, path


def test_hashed_asset_cached_for_a_year_and_gzipped(dist):
    r = call("GET", "/assets/index-abc123.js", **{"accept-encoding": "gzip"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/javascript")
    assert "immutable" in r.headers["cache-control"]
    assert r.headers["content-encoding"] == "gzip"
    assert r.text == BIG_JS  # httpx unzips
    plain = call("GET", "/assets/index-abc123.js", **{"accept-encoding": "identity"})
    assert "content-encoding" not in plain.headers
    assert plain.content == BIG_JS.encode()


def test_etag_gives_304(dist):
    first = call("GET", "/logo.svg")
    assert first.headers["cache-control"] == "no-cache"
    again = call("GET", "/logo.svg", **{"if-none-match": first.headers["etag"]})
    assert again.status_code == 304
    assert again.content == b""


def test_missing_file_is_404_not_index(dist):
    r = call("GET", "/assets/index-old999.js")
    assert r.status_code == 404
    assert "snvr-served-by" not in r.text


def test_no_way_out_of_the_folder(dist):
    for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/assets/..%2f..%2fsecret.txt", "/..%5csecret.txt"):
        r = call("GET", path)
        assert "outside" not in r.text, path


def test_api_paths_untouched(dist):
    assert call("GET", "/api/v1/no-such-thing").status_code in (403, 404)
    assert "snvr-served-by" not in call("GET", "/api/v1/no-such-thing").text
    assert call("GET", "/openapi.json").json()["info"]["title"] == settings.APP_NAME
    assert call("POST", "/playback").status_code != 200  # only GET/HEAD are page requests


def test_head_sends_no_body(dist):
    r = call("HEAD", "/")
    assert r.status_code == 200
    assert r.content == b""
    assert int(r.headers["content-length"]) > 0


def test_no_build_means_api_only(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "WEB_DIST_DIR", str(tmp_path / "missing"))
    assert not webapp.active()
    assert call("GET", "/").json()["service"] == settings.APP_NAME
    assert "no build" in webapp.describe()


def test_switch_off(dist, monkeypatch):
    monkeypatch.setattr(settings, "WEB_APP_ENABLED", False)
    assert call("GET", "/").json()["service"] == settings.APP_NAME


def test_new_build_shows_without_restart(dist):
    assert "<title>NVR</title>" in call("GET", "/").text
    (dist / "index.html").write_text(INDEX.replace("NVR", "NVR v2"), encoding="utf-8")
    import os
    os.utime(dist / "index.html", ns=(1, 10**18))  # make sure the stamp changes on fast file systems
    assert "<title>NVR v2</title>" in call("GET", "/").text
