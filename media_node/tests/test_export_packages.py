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
                                         "README.txt", "manifest.json", "verify_export.py"]  # unsigned: no .sig
        assert zf.getinfo("Gate/2026-07-17_1400-1500.mp4").compress_type == zipfile.ZIP_STORED
        assert sha(zf.read("Lobby/2026-07-17_1400-1500.mp4")) == sha(remote)
        assert json.loads(zf.read("manifest.json"))["package"]["reference"] == "SIA-K FIR 02/2026"
        assert "certutil -hashfile" in zf.read("README.txt").decode()
        assert "NOT signed" in zf.read("README.txt").decode()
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


# ---------------------------------------------------------------- E2: signature + the receivers' verify tool
from pathlib import Path  # noqa: E402
import base64  # noqa: E402
import shutil  # noqa: E402

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from app.exports import verify_export  # noqa: E402

REPO = Path(__file__).resolve().parents[2]


def signed_zip(exports, key=None):
    """Build a package the way central + node do: central signs the canonical manifest, the node writes the ZIP."""
    key = key or Ed25519PrivateKey.generate()
    a, b = b"A" * 400_000, b"B" * 300_000
    part(exports, "job-a", a)
    part(exports, "job-b", b)
    files = [{"job_id": "job-a", "path": "Gate/2026-07-17_1400-1500.mp4", "local": True, "url": None,
              "size_bytes": len(a), "sha256": sha(a)},
             {"job_id": "job-b", "path": "Gate/2026-07-17_1500-1600.mp4", "local": True, "url": None,
              "size_bytes": len(b), "sha256": sha(b)}]
    pkg = package(files)
    pem = key.public_key().public_bytes(serialization.Encoding.PEM,
                                        serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    pkg["manifest"]["files"] = [{"path": f["path"], "size_bytes": f["size_bytes"], "sha256": f["sha256"]} for f in files]
    pkg["manifest"]["signature"] = {"algorithm": "Ed25519", "key_fingerprint": verify_export.fingerprint(pem)}
    pkg["signature"] = base64.b64encode(key.sign(verify_export.canonical(pkg["manifest"]))).decode()
    pkg["public_key_pem"] = pem
    path, _size, _digest = assemble.build_zip(pkg, lambda d, t: False)
    return path, pem


def rewrite(src: Path, dst: Path, change) -> Path:
    """Copy a ZIP, letting change(name, data) return new bytes (or None to drop the entry)."""
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_STORED) as zout:
        for info in zin.infolist():
            data = change(info.filename, zin.read(info.filename))
            if data is not None:
                zout.writestr(info.filename, data)
    return dst


def test_verify_tool_copies_are_identical():
    tool = (REPO / "tools" / "verify_export.py").read_bytes()
    assert assemble.VERIFY_TOOL.read_bytes() == tool
    desktop = REPO / "nvr_desktop" / "app" / "features" / "exports" / "verify_export.py"
    assert desktop.read_bytes() == tool


def test_signed_package_verifies_and_tampering_is_caught(exports, tmp_path):
    path, pem = signed_zip(exports)
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        assert {"manifest.sig", "public_key.pem", "verify_export.py", "README.txt"} <= names
        readme = zf.read("README.txt").decode()
        assert verify_export.fingerprint(pem) in readme and "python verify_export.py" in readme
    ok = verify_export.verify(path)
    assert ok.valid and ok.signature_ok and ok.files_checked == 2 and ok.key_source == "package", ok.report()
    assert ok.reference == "SIA-K FIR 02/2026" and ok.report().startswith("VALID")
    assert verify_export.verify(path, expected_fingerprint=verify_export.fingerprint(pem).lower()).valid

    work = tmp_path / "t"
    work.mkdir()
    flip = lambda n, d: (d[:10] + b"X" + d[11:]) if n.endswith("1400-1500.mp4") else d  # noqa: E731
    bad = verify_export.verify(rewrite(path, work / "byte.zip", flip))
    assert not bad.valid and any("SHA-256 differs" in p for p in bad.problems) and bad.signature_ok

    def edit_manifest(n, d):
        if n != "manifest.json":
            return d
        m = json.loads(d)
        m["package"]["reference"] = "other case"
        return json.dumps(m).encode()
    bad = verify_export.verify(rewrite(path, work / "manifest.zip", edit_manifest))
    assert not bad.valid and not bad.signature_ok and any("signature does not match" in p for p in bad.problems)

    other = Ed25519PrivateKey.generate()
    def resign(n, d):  # a forger re-signs with their own key and swaps the key file: only the fingerprint catches it
        if n == "public_key.pem":
            return other.public_key().public_bytes(serialization.Encoding.PEM,
                                                   serialization.PublicFormat.SubjectPublicKeyInfo)
        if n == "manifest.sig":
            with zipfile.ZipFile(path) as zf:
                m = json.loads(zf.read("manifest.json"))
            return base64.b64encode(other.sign(verify_export.canonical(m)))
        return d
    forged = rewrite(path, work / "forged.zip", resign)
    assert verify_export.verify(forged).valid  # self-consistent...
    bad = verify_export.verify(forged, expected_fingerprint=verify_export.fingerprint(pem))
    assert not bad.valid and any("different key" in p for p in bad.problems)  # ...but not the NVR's key
    key_file = work / "nvr.pem"
    key_file.write_text(pem)
    assert not verify_export.verify(forged, public_key=key_file).valid

    extra = rewrite(path, work / "extra.zip", lambda n, d: d)
    with zipfile.ZipFile(extra, "a") as zf:
        zf.writestr("Gate/added.mp4", b"x")
    bad = verify_export.verify(extra)
    assert not bad.valid and any("extra file" in p for p in bad.problems)

    gone = verify_export.verify(rewrite(path, work / "gone.zip",
                                        lambda n, d: None if n.endswith("1500-1600.mp4") else d))
    assert not gone.valid and any("missing file" in p for p in gone.problems)
    nosig = verify_export.verify(rewrite(path, work / "nosig.zip", lambda n, d: None if n == "manifest.sig" else d))
    assert not nosig.valid and any("not signed" in p for p in nosig.problems)


def test_verify_unpacked_folder_and_cli(exports, tmp_path, capsys):
    path, pem = signed_zip(exports)
    folder = tmp_path / "unpacked"
    with zipfile.ZipFile(path) as zf:
        zf.extractall(folder)
    assert verify_export.verify(folder).valid
    assert verify_export.main([str(folder), "--fingerprint", verify_export.fingerprint(pem)]) == 0
    assert capsys.readouterr().out.startswith("VALID")
    (folder / "Gate" / "2026-07-17_1400-1500.mp4").write_bytes(b"changed")
    assert verify_export.main([str(folder)]) == 1
    assert "NOT VALID" in capsys.readouterr().out
    assert verify_export.main([str(tmp_path / "nope.zip")]) == 2


def test_manifest_with_unsafe_path_is_refused(tmp_path):
    folder = tmp_path / "p"
    folder.mkdir()
    (folder / "manifest.json").write_text(json.dumps({"format": verify_export.FORMAT, "package": {},
        "files": [{"path": "../outside.txt", "size_bytes": 1, "sha256": "0" * 64}]}))
    (tmp_path / "outside.txt").write_text("x")
    res = verify_export.verify(folder)
    assert not res.valid and any("missing file" in p or "unsafe" in p for p in res.problems)
