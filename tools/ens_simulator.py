"""Fake ENS for testing the External Video Store (docs/ESSI-Service-doc/30_EXTERNAL_VIDEO_STORE_PLAN.md §9 step 6).

It does what ENS does (docs/essi-service-integration/ENS_VMS_INTEGRATION.md):
  1. serves MP4 files at /recordings/<folder>/<file>?expires=..&for=vms&sig=.. and logs every FULL download (§6.3);
  2. signs a meeting manifest exactly like ENS (_auth_headers: "{ts}.POST.{path}.{sha256(body)}") and POSTs it to
     {--vms}/api/v1/integrations/ens/satark-alert-meetings/{room}/recordings, then prints the answer (§5).

    py tools/ens_simulator.py --vms http://127.0.0.1:8000 --files a.mp4 b.mp4 [--port 8765] [--room bridge-1a2b3c4d]
    (the key comes from the ENS_KEY environment variable, never the command line)

Central needs ENS_DOWNLOAD_ORIGINS=http://127.0.0.1:<port> (an http origin is accepted only when listed).
--empty sends the §11.6 connection test ({"recordings":[]}). --serve-only keeps serving without sending.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

SIGN_KEY = secrets.token_hex(16)  # ENS's own link-signing key (the VMS never needs it)


def link_sig(path: str, expires: int) -> str:
    return hmac.new(SIGN_KEY.encode(), f"{path}:{expires}:vms".encode(), hashlib.sha256).hexdigest()


def serve(files: dict[str, Path], port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            path, _, query = self.path.partition("?")
            params = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
            name = path.rsplit("/", 1)[-1]
            try:
                expires = int(params.get("expires", "0"))
            except ValueError:
                expires = 0
            ok = (path.startswith("/recordings/") and ".." not in path and expires > time.time()
                  and params.get("for") == "vms" and hmac.compare_digest(params.get("sig", ""), link_sig(path, expires)))
            if not ok or name not in files:
                body = b'{"detail":"This recording/file link is invalid or expired."}'
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                print(f"[ens] 403 {path}")
                return
            data = files[name].read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
                print(f"[ens] downloaded by VMS in full: {name} ({len(data)} bytes, UA {self.headers.get('User-Agent')})")
            except OSError:
                print(f"[ens] download of {name} cut short")

    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def manifest(room: str, base: str, files: dict[str, Path], ttl: int) -> bytes:
    folder = f"Notify_Meeting_{room}_{time.strftime('%Y-%m-%d')}"
    expires = int(time.time()) + ttl
    recs = []
    for i, (name, path) in enumerate(files.items()):
        url_path = f"/recordings/{folder}/{name}"
        scope = "room_composite" if i == 0 else ("screen_share" if "screen" in name else "participant")
        recs.append({"filename": name, "url": f"{base}{url_path}?expires={expires}&for=vms&sig={link_sig(url_path, expires)}",
                     "size_bytes": path.stat().st_size, "content_type": "video/mp4",
                     "created_at": time.strftime("%Y-%m-%dT%H:%M:%S+05:30"), "duration_seconds": None, "scope": scope,
                     "participant": None if scope != "participant" else
                     {"identity": f"trinetra:{i}", "display_name": f"Participant {i}", "role": "participant",
                      "source": "trinetra"}, "metadata": {}})
    body = {"source_system": "trinetra", "handoff_type": "external_integration_meeting_recording",
            "source_app": "trinetra", "reason": "external_meeting_ended", "room_name": room, "meet_id": room,
            "title": "Notify Meeting - Simulated session", "description": "Made by tools/ens_simulator.py",
            "status": "closed", "created_at": time.strftime("%Y-%m-%dT%H:%M:%S+05:30"),
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S+05:30"), "ended_at": time.strftime("%Y-%m-%dT%H:%M:%S+05:30"),
            "alert": {"message": "Simulated alert", "event_type": "test"},
            "created_by": {"display_name": "Control Room 1", "username": "control1"}, "target_satark_user_ids": [],
            "participants": [{"identity": f"trinetra:{i}", "display_name": f"Participant {i}", "role": "participant",
                              "source": "trinetra", "status": "left"} for i in range(1, max(len(files), 2))],
            "recordings": recs, "metadata": {}}
    return json.dumps(body, separators=(",", ":")).encode("utf-8")


def send(vms: str, room: str, body: bytes, key: str) -> None:
    path = f"/api/v1/integrations/ens/satark-alert-meetings/{room}/recordings"
    ts = str(int(time.time()))
    canonical = f"{ts}.POST.{path}.{hashlib.sha256(body).hexdigest()}"
    sig = hmac.new(key.encode(), canonical.encode(), hashlib.sha256).hexdigest()
    r = httpx.post(vms.rstrip("/") + path, content=body, timeout=10,
                   headers={"Content-Type": "application/json", "X-ENS-Timestamp": ts, "X-ENS-Signature": sig})
    print(f"[ens] handoff {room}: HTTP {r.status_code} {r.text}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--vms", default="http://127.0.0.1:8000")
    ap.add_argument("--files", nargs="*", default=[])
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1", help="host the VMS uses to reach this simulator")
    ap.add_argument("--room", default=f"bridge-{secrets.token_hex(4)}")
    ap.add_argument("--ttl", type=int, default=86400)
    ap.add_argument("--empty", action="store_true")
    ap.add_argument("--serve-only", action="store_true")
    ap.add_argument("--wait", type=float, default=120, help="seconds to keep serving after the handoff")
    args = ap.parse_args()
    key = os.environ.get("ENS_KEY", "")
    if not key and not args.serve_only:
        print("Set ENS_KEY (the same value as central's ENS_HMAC_SECRET)", file=sys.stderr)
        return 2
    files = {Path(f).name: Path(f) for f in args.files}
    server = serve(files, args.port)
    base = f"http://{args.host}:{args.port}"
    print(f"[ens] serving {len(files)} file(s) at {base}/recordings/...")
    if args.empty:
        room = "ens-signature-test"
        send(args.vms, room, b'{"recordings":[]}', key)
    elif not args.serve_only:
        send(args.vms, args.room, manifest(args.room, base, files, args.ttl), key)
    try:
        time.sleep(args.wait if not args.serve_only else 10 ** 9)
    except KeyboardInterrupt:
        pass
    server.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
