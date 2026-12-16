"""Evidence export packages on the node: the ZIP (docs/EVIDENCE_EXPORT_PLAN.md E1)."""

import hashlib
import json
import os
import time
import zipfile

import httpx
import pytest

from app.exports import assemble, service


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def exports(tmp_path, monkeypatch):
    monkeypatch.setattr(assemble, "EXPORT_DIR", tmp_path)
    monkeypatch.setattr(service, "EXPORT_DIR", tmp_path)
    monkeypatch.setattr(assemble.settings, "EXPORT_MIN_FREE_BYTES", 0)
    return tmp_path


def part(root, job_id: str, data: bytes) -> None:
    (root / job_id).mkdir()
    (root / job_id / "output.mp4").write_bytes(data)


def package(files):
    return {"id": "11111111-1111-1111-1111-111111111111", "zip_name": "evidence_x.zip", "files": files,
            "manifest": {"format": "shah-nvr-evidence-export/1",
                         "package": {"id": "1111", "reference": "SIA-K FIR 02/2026", "created_by": "admin",
                                     "created_at": "2026-12-16T10:00:00Z", "requested_start": "a",
                                     "requested_end": "b", "server_utc_offset": "+0530"},
                         "files": [{"path": f["path"]} for f in files], "missing_parts": []}}


def remote_transport(blobs: dict):
    def handler(request: httpx.Request) -> httpx.Response:
        data = blobs.get(request.url.path)
        return httpx.Response(200, content=data) if data is not None else httpx.Response(401)
    return httpx.MockTransport(handler)


def test_zip_holds_local_and_remote_parts_manifest_and_readme(exports, monkeypatch):
    local, remote = b"L" * 3_000_000, b"R" * 1_500_000
    part(exports, "job-a", local)
    real = httpx.Client
    monkeypatch.setattr(assemble.httpx, "Client",
                        lambda **kw: real(transport=remote_transport({"/api/v1/exports/job-b/file": remote})))
    files = [{"job_id": "job-a", "path": "Gate/2026-07-17_1400-1500.mp4", "local": True, "url": None,
              "size_bytes": len(local), "sha256": sha(local)},
             {"job_id": "job-b", "path": "Lobby/2026-07-17_1400-1500.mp4", "local": False,
              "url": "http://n2:7100/api/v1/exports/job-b/file?t=x", "size_bytes": len(remote), "sha256": sha(remote)}]
    reports = []
    path, size, digest = assemble.build_zip(package(files), lambda d, t: reports.append((d, t)) and False)
    assert path.name == "package.zip" and size == path.stat().st_size and digest == sha(path.read_bytes())
    with zipfile.ZipFile(path) as zf:
        assert sorted(zf.namelist()) == ["Gate/2026-07-17_1400-1500.mp4", "Lobby/2026-07-17_1400-1500.mp4",
                                         "README.txt", "manifest.json"]
        assert zf.getinfo("Gate/2026-07-17_1400-1500.mp4").compress_type == zipfile.ZIP_STORED
        assert sha(zf.read("Lobby/2026-07-17_1400-1500.mp4")) == sha(remote)
        assert json.loads(zf.read("manifest.json"))["package"]["reference"] == "SIA-K FIR 02/2026"
        assert "certutil -hashfile" in zf.read("README.txt").decode()
    assert json.loads((path.parent / "metadata.json").read_text())["name"] == "evidence_x.zip"


def test_changed_part_is_refused(exports):
    part(exports, "job-a", b"tampered")
    files = [{"job_id": "job-a", "path": "Gate/x.mp4", "local": True, "url": None, "size_bytes": 8,
              "sha256": sha(b"original")}]
    with pytest.raises(RuntimeError, match="SHA-256 differs"):
        assemble.build_zip(package(files), lambda d, t: False)


def test_remote_refusal_and_missing_part_fail(exports, monkeypatch):
    real = httpx.Client
    monkeypatch.setattr(assemble.httpx, "Client", lambda **kw: real(transport=remote_transport({})))
    remote = [{"job_id": "job-b", "path": "L/x.mp4", "local": False, "url": "http://n2/api/v1/exports/job-b/file",
               "size_bytes": 1, "sha256": None}]
    with pytest.raises(RuntimeError, match="answered 401"):
        assemble.build_zip(package(remote), lambda d, t: False)
    missing = [{"job_id": "nope", "path": "G/x.mp4", "local": True, "url": None, "size_bytes": 1, "sha256": None}]
    with pytest.raises(RuntimeError, match="missing on this node"):
        assemble.build_zip(package(missing), lambda d, t: False)


def test_cancel_during_copy(exports, monkeypatch):
    data = b"x" * 5_000_000
    part(exports, "job-a", data)
    monkeypatch.setattr(assemble, "REPORT_SECONDS", 0)
    files = [{"job_id": "job-a", "path": "G/x.mp4", "local": True, "url": None, "size_bytes": len(data),
              "sha256": sha(data)}]
    with pytest.raises(assemble.PackageCancelled):
        assemble.build_zip(package(files), lambda d, t: True)


def test_cleanup_keeps_package_parts_longer(exports, monkeypatch):
    old = time.time() - 30 * 3600  # older than a single export's 24 h
    for name, meta in (("single", {"name": "a.mp4"}), ("part", {"name": "b.mp4", "package_id": "p1"}),
                       ("pkg-1", {"name": "e.zip"})):
        (exports / name).mkdir()
        (exports / name / "metadata.json").write_text(json.dumps(meta))
        os.utime(exports / name, (old, old))
    import asyncio
    asyncio.run(service.export_cleanup_tick())
    assert not (exports / "single").exists() and (exports / "part").exists() and (exports / "pkg-1").exists()
