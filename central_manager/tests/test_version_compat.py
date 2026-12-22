"""V2 (docs/V2_COMPAT_PLAN.md): do node and desktop versions fit central's? Rules, register refusal, API fields."""

import logging

import pytest
from fastapi.testclient import TestClient

from app.version import compat
from settings.settings import settings
from utilities.version import Build

S = compat.VersionStatus


@pytest.mark.parametrize("version, expected", [
    ("1.2.3", (1, 2, 3)), ("1.2.3+61c3017", (1, 2, 3)), ("v1.10.0", (1, 10, 0)),
    ("", None), (None, None), ("abc", None), ("1.2", None),
])
def test_parse(version, expected):
    assert compat.parse(version) == expected


@pytest.mark.parametrize("node, server, status", [
    ("1.2.0", "1.2.0", S.OK),
    ("1.2.7+abc1234", "1.2.0", S.OK),           # PATCH differs: fine
    ("1.1.9", "1.2.0", S.RECOMMENDED),         # older MINOR
    ("1.3.0", "1.2.0", S.RECOMMENDED),         # newer MINOR (central not updated yet)
    ("1.9.0", "1.10.0", S.RECOMMENDED),        # numbers, not text: 1.9 < 1.10, same MAJOR
    ("2.0.0", "1.2.0", S.NEEDED),              # other MAJOR
    ("1.2.0", "2.0.0", S.NEEDED),
    ("0.1.0", "1.2.0", S.UNKNOWN),             # every node before V1
    ("0.1.0+61c3017", "1.2.0", S.UNKNOWN),
    (None, "1.2.0", S.UNKNOWN),
    ("garbage", "1.2.0", S.UNKNOWN),
    ("1.2.0", "0.0.0", S.OK),                  # central without a version: nothing to compare
])
def test_node_rules(node, server, status):
    got, note = compat.node_status(node, server)
    assert got == status
    assert (note == "") == (status == S.OK)


def test_below_minimum_is_needed_even_with_same_major(monkeypatch):
    monkeypatch.setattr(compat, "MIN_NODE", "1.3.0")
    status, note = compat.node_status("1.2.5", "1.4.0")
    assert status == S.NEEDED and "needs 1.3.0 or newer" in note


def test_notes_say_what_to_update(monkeypatch):
    assert compat.node_status("1.4.0", "2.0.0")[1] == "version 1.4.0 is older than server version 2.0.0; update the node"
    assert compat.node_status("3.0.0", "2.0.0")[1].endswith("update the server first")
    monkeypatch.setattr(compat, "MIN_NODE", "1.3.0")
    assert compat.node_status("1.2.0", "1.5.0")[1].endswith("update the node")


def test_numbers_not_text():
    assert compat.parse("1.10.0") > compat.parse("1.9.0")


# ---------------------------------------------------------------- through the app (in-memory SQLite)


@pytest.fixture
def server_120(monkeypatch):
    monkeypatch.setattr(compat, "BUILD", Build("1.2.0", "abc1234"))


def _client():
    import main

    return TestClient(main.app)


def _register(c, name, version):
    body = {"name": name, "api_url": f"http://{name}:7100", "media_host": name}
    if version is not None:
        body["version"] = version
    return c.post("/internal/v1/nodes/register", json=body)


def _node(c, name):
    return next(n for n in c.get("/api/v1/nodes").json() if n["name"] == name)


def test_new_old_node_is_refused_known_one_keeps_working(server_120, caplog):
    with _client() as c, caplog.at_level(logging.WARNING):
        r = _register(c, "too-old", "2.0.0")
        assert r.status_code == 403
        assert r.json()["detail"] == "Node refused: version 2.0.0 is newer than server version 1.2.0; update the server first"
        assert all(n["name"] != "too-old" for n in c.get("/api/v1/nodes").json())
        assert _register(c, "too-old", "0.9.0").status_code == 200  # the same name, pre-V1: never refused

        assert _register(c, "known", "1.2.0").status_code == 200
        r = _register(c, "known", "2.0.0")  # the known node was "updated" to a version that does not fit
        assert r.status_code == 200, r.text
        node = _node(c, "known")
        assert node["version_status"] == "needed" and "update the server first" in node["version_note"]
        assert any("update needed" in m for m in caplog.messages)


def test_switch_off_only_warns(server_120, monkeypatch):
    monkeypatch.setattr(settings, "REFUSE_OLD_NODES", False)
    with _client() as c:
        assert _register(c, "allowed-old", "2.0.0").status_code == 200
        assert _node(c, "allowed-old")["version_status"] == "needed"


def test_pre_v1_and_versionless_nodes_are_never_refused(server_120):
    with _client() as c:
        assert _register(c, "pre-v1", "0.1.0+61c3017").status_code == 200
        assert _register(c, "silent", None).status_code == 200
        assert _node(c, "pre-v1")["version_status"] == "unknown"
        assert _node(c, "silent")["version_status"] == "unknown"


def test_badges_in_node_list_and_detail(server_120):
    with _client() as c:
        _register(c, "same", "1.2.3+abc1234")
        _register(c, "minor", "1.1.0")
        same, minor = _node(c, "same"), _node(c, "minor")
        assert (same["version_status"], same["version_note"]) == ("ok", "")
        assert minor["version_status"] == "recommended" and "older than the server" in minor["version_note"]
        detail = c.get(f"/api/v1/nodes/{minor['id']}").json()
        assert detail["version_status"] == "recommended"


def test_version_api_gives_minimums_and_notes_old_desktop_once(caplog, monkeypatch):
    monkeypatch.setattr(compat, "BUILD", Build("1.2.0"))
    from app.version import router

    router._warned.clear()
    with _client() as c, caplog.at_level(logging.WARNING):
        body = c.get("/api/v1/version").json()
        assert (body["min_node"], body["min_desktop"]) == (compat.MIN_NODE, compat.MIN_DESKTOP)
        for _ in range(3):
            c.get("/api/v1/version", headers={"X-Client-Version": "2.0.0+abc1234"})
        c.get("/api/v1/version", headers={"X-Client-Version": "1.2.0"})  # fits: no log line
    lines = [m for m in caplog.messages if m.startswith("Desktop app")]
    assert len(lines) == 1 and "2.0.0+abc1234" in lines[0]
