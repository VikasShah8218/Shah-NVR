"""External Video Store on the node (docs/ESSI-Service-doc/30_EXTERNAL_VIDEO_STORE_PLAN.md §6): download from a
local fake ENS (real HTTP server), size / redirect / expiry rules, finish (index to the front, audio to AAC),
cleanup, and serving with MEDIA_AUTH tokens of kind "xv"."""

import asyncio
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.extvideo import service
from app.extvideo.router import router
from app.mediaauth import service as mediaauth
from app.mediaauth import tokens
from app.node.utils import CentralError, central, runtime
from settings.settings import settings

ID = "ev_" + "a1" * 12
SECRET = "n" * 40
HAVE_FFMPEG = bool(shutil.which(settings.FFMPEG_BIN))


@pytest.fixture(scope="module")
def media(tmp_path_factory) -> dict[str, bytes]:
    """Two small MP4s made with ffmpeg: AAC audio with the index at the end, and AC-3 audio (needs AAC)."""
    if not HAVE_FFMPEG:
        pytest.skip("ffmpeg not available")
    d = tmp_path_factory.mktemp("media")
    out = {}
    for name, audio in (("aac.mp4", "aac"), ("ac3.mp4", "ac3")):
        path = d / name
        subprocess.run([settings.FFMPEG_BIN, "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=2",
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", audio, "-shortest", str(path)], check=True)
        out[name] = path.read_bytes()
    return out


class FakeENS:
    """Serves /recordings/<name> like ENS (Content-Length, optional redirect), counts full downloads."""

    def __init__(self, files: dict[str, bytes]):
        self.files = files
        self.full = []
        self.redirects: dict[str, str] = {}
        self.status: dict[str, int] = {}
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                name = self.path.split("?")[0].rsplit("/", 1)[-1]
                if name in fake.redirects:
                    self.send_response(302)
                    self.send_header("Location", fake.redirects[name])
                    self.end_headers()
                    return
                if name in fake.status or name not in fake.files:
                    self.send_response(fake.status.get(name, 404))
                    self.end_headers()
                    return
                data = fake.files[name]
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                fake.full.append(name)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def url(self, name: str) -> str:
        return f"{self.base}/recordings/folder/{name}?expires={int(time.time()) + 3600}&for=vms&sig={'a' * 64}"

    def close(self):
        self.server.shutdown()


@pytest.fixture
def calls(monkeypatch, tmp_path):
    """Central stubbed: records every report the node makes."""
    log = {"progress": [], "complete": [], "fail": [], "deleted": [], "deletions": []}
    monkeypatch.setattr(settings, "EXTVIDEO_ENABLED", True)
    monkeypatch.setattr(settings, "EXTVIDEO_DIR", tmp_path / "ext")
    monkeypatch.setattr(settings, "EXTVIDEO_MIN_FREE_GB", 0)
    monkeypatch.setattr(runtime, "node_id", 7)

    async def complete(item_id, node_id, **fields):
        if log.get("complete_error"):
            raise CentralError(409, "gone")
        log["complete"].append((item_id, fields))

    async def fail(item_id, node_id, message, retryable=True):
        log["fail"].append((item_id, message, retryable))
        return {"status": "pending"}

    async def progress(item_id, node_id, received):
        log["progress"].append(received)

    async def deletions(node_id):
        return log["deletions"]

    async def deleted(item_id, node_id):
        log["deleted"].append(item_id)

    monkeypatch.setattr(central, "extvideo_complete", complete)
    monkeypatch.setattr(central, "extvideo_fail", fail)
    monkeypatch.setattr(central, "extvideo_progress", progress)
    monkeypatch.setattr(central, "extvideo_deletions", deletions)
    monkeypatch.setattr(central, "extvideo_deleted", deleted)
    return log


def job(url, filename="recording-group-Notify_Meeting-bridge-1a2b3c4d-112812.mp4", size=0, **kw):
    return {"id": ID, "url": url, "filename": filename, "size_expected": size, "content_type": "video/mp4",
            "link_expires_at": int(time.time()) + 3600, "attempt": 1, "max_attempts": 5,
            "collection_ref": "bridge-1a2b3c4d", "created_date": "2026-12-05", **kw}


# ---------------------------------------------------------------- small helpers

def test_safe_names_and_moov_detection(tmp_path):
    assert service.safe_name("../../etc/passwd") == "passwd"
    assert service.safe_name("a\\b\\c d.mp4") == "c d.mp4"
    assert service.safe_name("x<>|:?.mp4") == "x_____.mp4"
    assert service.safe_name("...") == "video.mp4"
    late = tmp_path / "late.mp4"
    late.write_bytes((24).to_bytes(4, "big") + b"ftyp" + b"\0" * 16 + (16).to_bytes(4, "big") + b"mdat" + b"\0" * 8 +
                     (8).to_bytes(4, "big") + b"moov")
    early = tmp_path / "early.mp4"
    early.write_bytes((8).to_bytes(4, "big") + b"ftyp" + (8).to_bytes(4, "big") + b"moov" + (8).to_bytes(4, "big") + b"mdat")
    assert service.moov_after_mdat(late) and not service.moov_after_mdat(early)


# ---------------------------------------------------------------- downloads

def test_download_finish_and_complete(calls, media):
    ens = FakeENS({"m.mp4": media["aac.mp4"], "a.mp4": media["ac3.mp4"]})
    try:
        assert service.moov_after_mdat(_write(settings.EXTVIDEO_DIR.parent / "orig.mp4", media["aac.mp4"]))
        asyncio.run(service.process(job(ens.url("m.mp4"), size=len(media["aac.mp4"]))))
        assert calls["fail"] == [] and len(calls["complete"]) == 1
        item_id, fields = calls["complete"][0]
        assert item_id == ID and fields["relpath"] == f"2026-12-05/{ID}/recording-group-Notify_Meeting-bridge-1a2b3c4d-112812.mp4"
        stored = settings.EXTVIDEO_DIR / fields["relpath"]
        assert stored.is_file() and fields["size_bytes"] == stored.stat().st_size and len(fields["sha256"]) == 64
        assert 1.5 < fields["duration_seconds"] < 2.6 and fields["content_type"] == "video/mp4"
        assert not service.moov_after_mdat(stored)  # index moved to the front: plays while loading
        assert ens.full == ["m.mp4"] and service.find_file(ID) == stored
        assert not list((settings.EXTVIDEO_DIR / "_tmp").iterdir())

        # AC-3 audio becomes AAC
        shutil.rmtree(settings.EXTVIDEO_DIR)
        calls["complete"].clear()
        asyncio.run(service.process(job(ens.url("a.mp4"), filename="p.mp4")))
        stored = settings.EXTVIDEO_DIR / calls["complete"][0][1]["relpath"]
        info = asyncio.run(service.probe(stored))
        assert {s["codec_name"] for s in info["streams"] if s["codec_type"] == "audio"} == {"aac"}
    finally:
        ens.close()


def _write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_download_failures_go_back_to_central(calls, media):
    data = media["aac.mp4"]
    ens = FakeENS({"m.mp4": data})
    try:
        ens.status["gone.mp4"] = 403
        asyncio.run(service.process(job(ens.url("gone.mp4"))))
        assert calls["fail"][-1] == (ID, "ENS answered HTTP 403", True)

        asyncio.run(service.process(job(ens.url("m.mp4"), size=len(data) + 5)))
        assert calls["fail"][-1][1].startswith("Size mismatch") and calls["fail"][-1][2]

        asyncio.run(service.process(job(ens.url("m.mp4"), link_expires_at=int(time.time()) - 1)))
        assert calls["fail"][-1] == (ID, "Download link expired; ENS must send the meeting again", False)
        assert ens.full == ["m.mp4"]  # the size-mismatch try fetched it; the expired one never asked

        ens.redirects["r.mp4"] = "https://evil.example.com/x.mp4"
        asyncio.run(service.process(job(ens.url("r.mp4"))))
        assert calls["fail"][-1] == (ID, "Redirect to another origin refused", False)

        ens.redirects["same.mp4"] = "/recordings/folder/m.mp4"  # same origin: followed
        asyncio.run(service.process(job(ens.url("same.mp4"))))
        assert len(calls["complete"]) == 1

        ens.files["bad.mp4"] = b"this is not a video at all"
        asyncio.run(service.process(job(ens.url("bad.mp4"))))
        assert calls["fail"][-1][1].startswith("Not a readable video file") and calls["fail"][-1][2] is False
        assert service.find_file(ID) is None  # a failed try leaves nothing behind in that id's folder
    finally:
        ens.close()
    # ENS down: a connection error is a retryable try
    asyncio.run(service.process(job("http://127.0.0.1:9/recordings/x.mp4?expires=9999999999")))
    assert calls["fail"][-1][1] == "Could not connect to ENS" and calls["fail"][-1][2]


def test_deleted_meanwhile_leaves_no_orphan(calls, media):
    ens = FakeENS({"m.mp4": media["aac.mp4"]})
    try:
        calls["complete_error"] = True
        asyncio.run(service.process(job(ens.url("m.mp4"))))
        assert service.find_file(ID) is None and calls["fail"] == []
    finally:
        ens.close()


def test_claim_tick_respects_switch_and_busy(calls, monkeypatch):
    claimed = []

    async def claim(node_id, free):
        claimed.append(free)
        return None
    monkeypatch.setattr(central, "extvideo_claim", claim)
    asyncio.run(service.download_tick())
    assert len(claimed) == 1 and claimed[0] is not None
    service.state.busy = True
    asyncio.run(service.download_tick())
    service.state.busy = False
    monkeypatch.setattr(settings, "EXTVIDEO_ENABLED", False)
    asyncio.run(service.download_tick())
    assert len(claimed) == 1
    assert asyncio.run(service.report()) == {"enabled": False}


def test_cleanup_removes_marked_files_and_old_parts(calls):
    folder = settings.EXTVIDEO_DIR / "2026-12-05" / ID
    _write(folder / "x.mp4", b"data")
    old_part = _write(settings.EXTVIDEO_DIR / "_tmp" / "ev_old.part", b"x")
    import os
    os.utime(old_part, (time.time() - 90000, time.time() - 90000))
    calls["deletions"] = [{"id": ID, "relpath": f"2026-12-05/{ID}/x.mp4"}, {"id": "../../evil"}]
    asyncio.run(service.cleanup_tick())
    assert not folder.exists() and not (settings.EXTVIDEO_DIR / "2026-12-05").exists()
    assert calls["deleted"] == [ID] and not old_part.exists()
    report = asyncio.run(service.report())
    assert report["enabled"] and report["used_bytes"] == 0 and report["busy"] is False


# ---------------------------------------------------------------- serving

def test_file_serving_with_tokens_and_range(calls, monkeypatch):
    _write(settings.EXTVIDEO_DIR / "2026-12-05" / ID / "meeting.mp4", b"0123456789" * 10)
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app, client=("192.168.1.50", 5000))
    url = f"/api/v1/extvideo/{ID}/file"
    assert c.get(url).status_code == 200  # MEDIA_AUTH off: plays as before
    r = c.get(url, headers={"Range": "bytes=10-19"})
    assert r.status_code == 206 and r.content == b"0123456789"
    assert "inline" in r.headers["content-disposition"]
    assert "attachment" in c.get(url, params={"download": 1}).headers["content-disposition"]
    assert c.get("/api/v1/extvideo/ev_nothere0000000000000000/file").status_code == 404
    assert c.get("/api/v1/extvideo/..%2F..%2Fsecret/file").status_code == 404

    monkeypatch.setattr(settings, "MEDIA_AUTH", True)
    monkeypatch.setattr(settings, "MEDIA_TOKEN_SECRET", SECRET)
    monkeypatch.setattr(settings, "MEDIA_TOKEN_SECRET_OLD", "")
    mediaauth.state.revoked = {}
    assert c.get(url).status_code == 401
    good = tokens.make(SECRET, "u:1", "xv", "*", 60, x=ID)[0]
    assert c.get(url, params={"t": good}).status_code == 200
    other = tokens.make(SECRET, "u:1", "xv", "*", 60, x="ev_" + "b2" * 12)[0]
    clip = tokens.make(SECRET, "u:1", "clip", "*", 60, x=ID)[0]
    assert c.get(url, params={"t": other}).status_code == 401
    assert c.get(url, params={"t": clip}).status_code == 401
    local = TestClient(app, client=("127.0.0.1", 5000))
    assert local.get(url).status_code == 200  # this PC is always allowed


def test_mkv_becomes_mp4(calls, tmp_path):
    """Other containers are stored as MP4 (video copied) so every browser plays them; subtitles do not block it."""
    if not HAVE_FFMPEG:
        pytest.skip("ffmpeg not available")
    srt = tmp_path / "s.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nhello\n", encoding="utf-8")
    files = {}
    for name, audio in (("ac3.mkv", "ac3"), ("aac.mkv", "aac")):
        out = tmp_path / name
        subprocess.run([settings.FFMPEG_BIN, "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=2",
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-i", str(srt),
                        "-map", "0", "-map", "1", "-map", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", audio, "-c:s", "srt", "-shortest", str(out)], check=True)
        files[name] = out.read_bytes()
    ens = FakeENS(files)
    try:
        for name in files:
            calls["complete"].clear()
            shutil.rmtree(settings.EXTVIDEO_DIR, ignore_errors=True)
            asyncio.run(service.process(job(ens.url(name), filename=f"meeting-{name}")))
            assert calls["fail"] == [], calls["fail"]
            fields = calls["complete"][0][1]
            stored = settings.EXTVIDEO_DIR / fields["relpath"]
            assert fields["relpath"].endswith(f"meeting-{name[:-4]}.mp4") and fields["content_type"] == "video/mp4"
            assert stored.is_file() and fields["size_bytes"] == stored.stat().st_size
            assert not list(stored.parent.glob("*.mkv"))  # the original is not kept twice
            codecs = {s["codec_type"]: s["codec_name"] for s in asyncio.run(service.probe(stored))["streams"]}
            assert codecs == {"video": "h264", "audio": "aac"}
            assert not service.moov_after_mdat(stored) and service.find_file(ID) == stored
    finally:
        ens.close()


def test_ffmpeg_falls_back_to_the_bundled_copy(monkeypatch, tmp_path):
    """shah-ho-1 has ffmpeg only in media_node/bin, not on PATH: a bare name must still find it."""
    import os
    import settings.settings as mod
    exe = ".exe" if os.name == "nt" else ""
    (tmp_path / "bin").mkdir()
    for name in ("ffmpeg", "ffprobe"):
        (tmp_path / "bin" / f"{name}{exe}").write_bytes(b"")
    monkeypatch.setattr(mod, "BASE_DIR", tmp_path)
    monkeypatch.setenv("PATH", "")
    s = mod.Settings(FFMPEG_BIN="ffmpeg", FFPROBE_BIN="ffprobe")
    assert s.FFMPEG_BIN == str(tmp_path / "bin" / f"ffmpeg{exe}") and s.FFPROBE_BIN.endswith(f"ffprobe{exe}")
    assert mod.Settings(FFMPEG_BIN=r"D:\tools\ffmpeg.exe").FFMPEG_BIN == r"D:\tools\ffmpeg.exe"  # a path is kept


def test_tls_verify_extra_ca(monkeypatch, tmp_path):
    """EXTVIDEO_CA_FILE adds a trusted certificate (LAN ENS, self-signed); unset = normal checks; bad file = error."""
    import ssl

    import certifi
    monkeypatch.setattr(settings, "EXTVIDEO_CA_FILE", "")
    assert service.tls_verify() is True
    monkeypatch.setattr(settings, "EXTVIDEO_CA_FILE", certifi.where())  # any valid PEM bundle
    assert isinstance(service.tls_verify(), ssl.SSLContext)
    monkeypatch.setattr(settings, "EXTVIDEO_CA_FILE", str(tmp_path / "missing.pem"))
    with pytest.raises(service.DownloadError):
        service.tls_verify()


def test_runtime_certs_from_central(monkeypatch):
    """Certificates added on central's Settings → Integrations arrive in the heartbeat and are trusted for downloads
    (60_RUNTIME_SETTINGS_PLAN.md §4); a repeat of the same version changes nothing."""
    import ssl

    import certifi
    from app.node.services import apply_runtime

    pem = open(certifi.where(), encoding="ascii").read().split("-----END CERTIFICATE-----")[0] + \
        "-----END CERTIFICATE-----\n"
    monkeypatch.setattr(settings, "EXTVIDEO_CA_FILE", "")
    monkeypatch.setattr(runtime, "runtime_version", 0)
    monkeypatch.setattr(runtime, "extvideo_ca_pems", [])
    assert service.tls_verify() is True
    apply_runtime({"version": 3, "extvideo_ca_pems": [pem, "not a cert"]})
    assert runtime.runtime_version == 3 and runtime.extvideo_ca_pems == [pem]
    assert isinstance(service.tls_verify(), ssl.SSLContext)
    apply_runtime({"version": 3, "extvideo_ca_pems": []})  # same version: kept
    assert runtime.extvideo_ca_pems == [pem]
    apply_runtime(None)  # an older central sends nothing
    assert runtime.extvideo_ca_pems == [pem]
