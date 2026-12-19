"""One version for every part (docs/VERSIONING_PLAN.md V1)."""

import asyncio
import json
import re
from pathlib import Path

import httpx
import pytest

from app.auth.policy import POLICY, SIGNED_IN
from utilities import version as v

REPO = Path(__file__).resolve().parents[2]
SHA = "61c30173aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
OTHER = "0" * 40


def put(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def repo(tmp_path):
    """<tmp>/service/utilities inside a repository with version 1.2.3 on branch feature/x."""
    put(tmp_path / "VERSION", "1.2.3\n")
    put(tmp_path / ".git/HEAD", "ref: refs/heads/feature/x\n")
    put(tmp_path / ".git/refs/heads/feature/x", SHA + "\n")
    (tmp_path / "service/utilities").mkdir(parents=True)
    return tmp_path


def load(repo):
    return v.load(repo / "service/utilities")


def test_version_file_and_branch(repo):
    build = load(repo)
    assert (build.version, build.commit, build.built_at) == ("1.2.3", "61c3017", None)
    assert build.full == "1.2.3+61c3017" and build.label == "1.2.3 (61c3017)"


def test_windows_bom_is_ignored(repo):
    (repo / "VERSION").write_bytes(b"\xef\xbb\xbf1.2.3\r\n")
    assert load(repo).version == "1.2.3"


def test_detached_tag(repo):
    put(repo / ".git/HEAD", SHA + "\n")
    assert load(repo).commit == "61c3017"


def test_packed_refs(repo):
    (repo / ".git/refs/heads/feature/x").unlink()
    put(repo / ".git/packed-refs", f"# pack-refs with: peeled\n{OTHER} refs/heads/main\n{SHA} refs/heads/feature/x\n^{OTHER}\n")
    assert load(repo).commit == "61c3017"


def test_worktree(repo):
    main_git = repo / "main.git"
    (repo / ".git").rename(main_git)
    put(main_git / "worktrees/w/HEAD", "ref: refs/heads/feature/x\n")
    put(main_git / "worktrees/w/commondir", "../..\n")
    put(repo / ".git", "gitdir: main.git/worktrees/w\n")
    assert load(repo).commit == "61c3017"


@pytest.mark.parametrize("head", ["", "ref: refs/heads/gone", "nonsense"])
def test_unreadable_git_keeps_the_version(repo, head):
    put(repo / ".git/HEAD", head)
    build = load(repo)
    assert build.version == "1.2.3" and build.commit is None and build.full == build.label == "1.2.3"


def test_bundle_file_wins(repo):
    put(repo / "service/BUILD.json", json.dumps({"version": "2.0.0", "commit": OTHER, "built_at": "2026-12-19T10:00:00Z"}))
    assert load(repo) == v.Build("2.0.0", "0000000", "2026-12-19T10:00:00Z")


@pytest.mark.parametrize("text", ["{", "[]", "{}", '{"version": "abc"}', '{"version": 2}'])
def test_broken_bundle_file_is_skipped(repo, text):
    put(repo / "service/BUILD.json", text)
    assert load(repo).version == "1.2.3"


@pytest.mark.parametrize("text", [None, "", "1.2", "v1.2.3", "01.2.3"])
def test_nothing_usable(tmp_path, text):
    if text is not None:
        put(tmp_path / "VERSION", text)
    assert v.load(tmp_path, levels=1) == v.Build("0.0.0")


def test_running_copy_matches_the_repo():
    assert v.BUILD.version == (REPO / "VERSION").read_text(encoding="utf-8").strip()
    assert f"## [{v.BUILD.version}]" in (REPO / "CHANGELOG.md").read_text(encoding="utf-8")


def test_the_copies_are_identical():
    mine = (REPO / "central_manager/utilities/version.py").read_text(encoding="utf-8")
    for other in ("media_node/utilities/version.py", "nvr_desktop/app/core/version.py"):
        assert (REPO / other).read_text(encoding="utf-8") == mine, other


def test_no_second_version_number():
    for name in ("central_manager/main.py", "media_node/main.py", "media_node/app/node/services.py",
                 "media_node/app/onvif_server/soap.py"):
        assert not re.search(r'"\d+\.\d+\.\d+"', (REPO / name).read_text(encoding="utf-8")), name
    assert "version" not in json.loads((REPO / "nvr_client/package.json").read_text(encoding="utf-8"))


def test_route():
    import main

    assert main.app.version == v.BUILD.version
    asyncio.run(_check_route(main))


async def _check_route(main):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://t") as client:
        body = (await client.get("/api/v1/version")).json()
        assert body["version"] == v.BUILD.version and body["commit"] == v.BUILD.commit and body["started_at"]
        assert "version" not in (await client.get("/")).json()  # the public route tells nothing


def test_route_needs_sign_in():
    assert POLICY[("GET", "/api/v1/version")] is SIGNED_IN
