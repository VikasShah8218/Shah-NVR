"""Field Streams test tool (docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md §12).

  mocks    GIS + Video Analytics mock servers (http). VA fetches the clip address it is given (proves it plays).
  satark   one phone the way the Satark app + relay do it: sealed login, create session, WHIP via
           /api/go2rtc/webrtc?dst=, heartbeats, optional drop + reconnect (a new session), report, chunked upload
           WITHOUT Content-Range (the relay strips it), complete, finalize, release.
  native   the same with the native API (X-API-Key) and a direct-to-node upload with Content-Range.

Needs aiortc for WHIP (pip install aiortc; or PYTHONPATH to a folder with it). Secrets come from env vars only:
SATARK_PASS (satark mode), FIELD_KEY (native mode).

  py tools/field_simulator.py mocks --gis-port 8771 --va-port 8772
  py tools/field_simulator.py satark --vms http://127.0.0.1:8000 --video clip.mp4 --live 20 --drop-after 8
  py tools/field_simulator.py native --vms http://127.0.0.1:8000 --video clip.mp4 --live 15
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

CHUNK = 5 * 1024 * 1024  # the Satark app's chunk size


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ---------------------------------------------------------------- GIS / VA mocks

def mocks(gis_port: int, va_port: int) -> None:
    jobs: dict[str, dict] = {}

    class Base(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def body(self) -> dict:
            n = int(self.headers.get("content-length") or 0)
            try:
                return json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return {}

        def send(self, code: int, data: dict) -> None:
            raw = json.dumps(data).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    class Gis(Base):
        def do_POST(self):
            data = self.body()
            log("GIS  POST", self.path, "key" if self.headers.get("x-api-key") else "no-key", json.dumps(data))
            self.send(201, {"success": True, "id": len(data), "process_id": data.get("process_id"), "reloaded": True})

    class Va(Base):
        def do_POST(self):
            data = self.body()
            if self.path.rstrip("/").endswith("/login"):
                log("VA   login for", data.get("username"), "app", data.get("app_key"))
                return self.send(200, {"access_token": "mock-token", "expires_in": 3600})
            if self.path.endswith("/stop"):
                return self.send(200, {"success": True})
            url = data.pop("rtsp_url", "")
            ok = False
            try:
                r = httpx.get(url, headers={"Range": "bytes=0-65535"}, timeout=10)
                ok = r.status_code in (200, 206) and len(r.content) > 0
                log("VA   fetched clip:", r.status_code, len(r.content), "bytes", r.headers.get("content-type"))
            except httpx.HTTPError as exc:
                log("VA   could NOT fetch the clip:", exc)
            log("VA   job", json.dumps(data))
            jobs[data.get("process_id", "?")] = {"polls": 0, "ok": ok}
            self.send(200, {"job_id": len(jobs), "status": "submitted"})

        def do_GET(self):
            pid = self.path.rstrip("/").rsplit("/", 1)[-1]
            job = jobs.get(pid)
            if job is None:
                return self.send(404, {"detail": "unknown"})
            job["polls"] += 1
            status = "done" if job["polls"] >= 2 else "running"
            self.send(200, {"status": status if job["ok"] else "failed", "detections": 3 if status == "done" else 1})

    for port, handler, name in ((gis_port, Gis, "GIS"), (va_port, Va, "VA")):
        server = ThreadingHTTPServer(("0.0.0.0", port), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        log(f"{name} mock on http://127.0.0.1:{port}")
    while True:
        time.sleep(3600)


# ---------------------------------------------------------------- WHIP publisher (aiortc)

async def publish(whip_url: str, video: str, seconds: float, headers: dict, client: httpx.AsyncClient) -> bool:
    from aiortc import RTCPeerConnection, RTCSessionDescription
    from aiortc.contrib.media import MediaPlayer
    from aiortc.rtcrtpsender import RTCRtpSender

    pc = RTCPeerConnection()
    player = MediaPlayer(video, loop=True)
    sender = pc.addTransceiver(player.video, direction="sendonly")
    caps = RTCRtpSender.getCapabilities("video")
    h264 = [c for c in caps.codecs if c.mimeType == "video/H264"]
    if h264:
        sender.setCodecPreferences(h264)  # the Android app forces H.264 too
    await pc.setLocalDescription(await pc.createOffer())
    while pc.iceGatheringState != "complete":
        await asyncio.sleep(0.1)
    r = await client.post(whip_url, content=pc.localDescription.sdp.encode(),
                          headers={"Content-Type": "application/sdp", **headers}, timeout=15)
    if r.status_code not in (200, 201):
        log("WHIP refused:", r.status_code, r.text[:200])
        await pc.close()
        return False
    await pc.setRemoteDescription(RTCSessionDescription(sdp=r.text, type="answer"))
    log(f"WHIP answered {r.status_code}; publishing {seconds:.0f} s")
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        await asyncio.sleep(1)
        if pc.connectionState == "failed":
            log("peer connection failed")
            break
    log("publisher state at stop:", pc.connectionState)
    await pc.close()
    if player.video:
        player.video.stop()
    return True


# ---------------------------------------------------------------- Satark app via relay

def seal(key_b64: str, fields: dict) -> dict:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    pub = serialization.load_der_public_key(base64.b64decode(key_b64))
    aes, iv = AESGCM.generate_key(256), os.urandom(12)
    data = AESGCM(aes).encrypt(iv, json.dumps(fields).encode(), None)
    wrapped = pub.encrypt(aes, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
    return {"key": base64.b64encode(wrapped).decode(), "iv": base64.b64encode(iv).decode(),
            "data": base64.b64encode(data).decode()}


def report_body(user_id: int, start: float) -> dict:
    return {"purpose": "Patrol", "require_analytics": True, "location_lat": 33.7311, "location_lon": 75.1487,
            "location_text": "KP Road", "district": "AN", "district_name": "Anantnag", "landmark": "Lal Chowk",
            "analytics_types": ["anpr", "face"], "notes": "simulator run", "blacklisted_vehicle": False,
            "camera_name": f"user_{user_id}_{int(start)}", "user_id": user_id, "username": f"Officer {user_id}",
            "start_time": start}


async def satark(args) -> None:
    password = os.environ.get("SATARK_PASS")
    if not password:
        sys.exit("Set SATARK_PASS (the relay account password)")
    base = args.vms.rstrip("/")
    csrf = {"X-CSRF-TOKEN": "1"}
    async with httpx.AsyncClient(base_url=base, timeout=60) as c:
        assert (await c.get("/api/version")).status_code == 200
        k = (await c.get("/api/login/key")).json()
        r = await c.post("/api/login", json={"user": args.user, "sealed": seal(k["key"], {"password": password,
                                                                                          "nonce": k["nonce"]})},
                         headers=csrf)
        log("login:", r.status_code)
        r.raise_for_status()
        start = time.time()
        device = {"label": "phone1", "deviceId": args.device_id, "deviceName": "SimPhone"}
        segments = [args.drop_after, args.live - args.drop_after] if 0 < args.drop_after < args.live else [args.live]
        session = None
        for i, seconds in enumerate(segments):
            if session:  # the app deletes the old session and makes a new one on every reconnect
                await c.delete(f"/api/mobile_streams/sessions/{session['session_id']}", headers=csrf)
                log("dropped; reconnecting in", args.gap, "s")
                await asyncio.sleep(args.gap)
            session = (await c.post("/api/mobile_streams/sessions", json=device, headers=csrf)).json()
            assert session["whip_url"] is None and session["deviceId"] == args.device_id, session
            log(f"session {i + 1}:", session["session_id"], "status", session["status"])
            await c.post(f"/api/mobile_streams/sessions/{session['session_id']}/heartbeat", headers=csrf)
            hb = asyncio.create_task(_heartbeats(c, session["session_id"], csrf))
            ok = await publish(f"{base}/api/go2rtc/webrtc?dst={session['stream_name']}", args.video, seconds, csrf, c)
            hb.cancel()
            if not ok:
                sys.exit(1)
        sid = session["session_id"]
        r = await c.post(f"/api/mobile_streams/sessions/{sid}/report", json=report_body(args.user_id, start),
                         headers=csrf)
        log("report:", r.status_code, r.json())
        data = Path(args.video).read_bytes()
        init = (await c.post(f"/api/mobile_streams/sessions/{sid}/upload/init",
                             json={"filename": Path(args.video).name, "total_bytes": len(data)}, headers=csrf)).json()
        log("upload init:", init)
        for n, off in enumerate(range(0, len(data), CHUNK)):
            chunk = data[off:off + CHUNK]
            headers = {"Content-Type": "application/octet-stream", "Idempotency-Key": f"{init['upload_id']}-{n}",
                       **csrf}
            if not args.relay:  # direct: the app sends Content-Range; the relay strips it
                headers["Content-Range"] = f"bytes {off}-{off + len(chunk) - 1}/{len(data)}"
            r = await c.put(f"/api/mobile_streams/uploads/{init['upload_id']}/chunk", content=chunk, headers=headers)
            log("chunk", n, r.status_code, r.json())
        r = await c.post(f"/api/mobile_streams/uploads/{init['upload_id']}/complete", headers=csrf)
        log("complete:", r.status_code, r.json())
        r = await c.post(f"/api/mobile_streams/sessions/{sid}/finalize_submission", headers=csrf)
        log("finalize:", r.status_code, r.json())
        pid = report_body(args.user_id, start)["camera_name"]
        job = (await c.get(f"/api/external_video_analytics/{pid}?refresh=false")).json()
        log("analytics:", job.get("status"), "clip address:", "yes" if job.get("rtsp_url") else "no")
        ev = (await c.get(f"/api/external_videos/{job.get('video_id')}")).json()
        log("recovery check:", ev)
        r = await c.delete(f"/api/mobile_streams/sessions/{sid}", headers=csrf)
        log("release:", r.status_code)


async def _heartbeats(c: httpx.AsyncClient, sid: str, headers: dict) -> None:
    while True:
        await asyncio.sleep(20)
        await c.post(f"/api/mobile_streams/sessions/{sid}/heartbeat", headers=headers)


# ---------------------------------------------------------------- native client

async def native(args) -> None:
    key = os.environ.get("FIELD_KEY")
    if not key:
        sys.exit("Set FIELD_KEY (an API client key with the publish capability)")
    h = {"X-API-Key": key}
    async with httpx.AsyncClient(base_url=args.vms.rstrip("/"), timeout=60, headers=h) as c:
        s = (await c.post("/api/field/v1/sessions", json={"label": "drone1", "device_id": args.device_id,
                                                          "access": args.access})).json()
        log("session:", s["session_id"], "broadcast", s["broadcast_id"], "urls", sorted(s["publish_urls"]))
        url = s["publish_urls"]["whip"] if not args.via_central else f"/api/field/v1/sessions/{s['session_id']}/whip"
        target = url if url.startswith("http") else f"{args.vms.rstrip('/')}{url}"
        async with httpx.AsyncClient(timeout=30) as plain:
            await publish(target, args.video, args.live, h if args.via_central else {}, plain)
        start = time.time()
        r = await c.post(f"/api/field/v1/sessions/{s['session_id']}/report", json=report_body(args.user_id, start))
        log("report:", r.json())
        data = Path(args.video).read_bytes()
        up = (await c.post(f"/api/field/v1/sessions/{s['session_id']}/uploads",
                           json={"filename": Path(args.video).name, "total_bytes": len(data),
                                 "access": args.access})).json()
        log("upload to node:", up["upload_url"].split("?")[0])
        async with httpx.AsyncClient(timeout=120) as node:
            for off in range(0, len(data), CHUNK):
                chunk = data[off:off + CHUNK]
                r = await node.put(up["upload_url"], content=chunk,
                                   headers={"Content-Range": f"bytes {off}-{off + len(chunk) - 1}/{len(data)}"})
                log("chunk", off, r.status_code, r.json())
            base, _, query = up["upload_url"].partition("?")
            log("complete:", (await node.post(f"{base}/complete?{query}")).json())
        for _ in range(30):
            st = (await c.get(f"/api/field/v1/uploads/{up['upload_id']}")).json()
            if st["status"] in ("complete", "failed"):
                break
            await asyncio.sleep(1)
        log("upload:", st)
        log("analytics:", (await c.post(f"/api/field/v1/clips/{up['video_id']}/analytics", json={})).json()
            .get("status"))
        await c.delete(f"/api/field/v1/sessions/{s['session_id']}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("mocks")
    m.add_argument("--gis-port", type=int, default=8771)
    m.add_argument("--va-port", type=int, default=8772)
    for name in ("satark", "native"):
        s = sub.add_parser(name)
        s.add_argument("--vms", required=True)
        s.add_argument("--video", required=True)
        s.add_argument("--live", type=float, default=15)
        s.add_argument("--user-id", type=int, default=42)
        s.add_argument("--device-id", default="TP1A.220624.014")
        if name == "satark":
            s.add_argument("--user", default="satark")
            s.add_argument("--drop-after", type=float, default=0, help="drop + reconnect after N s of live")
            s.add_argument("--gap", type=float, default=5, help="seconds offline before the reconnect")
            s.add_argument("--relay", action=argparse.BooleanOptionalAction, default=True,
                           help="strip Content-Range like the Satark relay (default on)")
        else:
            s.add_argument("--access", default="lan", choices=("lan", "public"))
            s.add_argument("--via-central", action="store_true", help="WHIP through central instead of the node")
    args = p.parse_args()
    if args.cmd == "mocks":
        mocks(args.gis_port, args.va_port)
    else:
        asyncio.run(satark(args) if args.cmd == "satark" else native(args))


if __name__ == "__main__":
    main()
