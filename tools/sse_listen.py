"""Listen to Vyom-NVR real-time events (docs/ESSI-Service-doc/42_EXTERNAL_EVENTS_SSE_PLAN.md).

    py tools/sse_listen.py --central http://127.0.0.1:8000 --key snx_... [--link events] [--types tamper,video_loss]
                           [--cameras Gate-1,12] [--last-id 123] [--count 10]

Prints one line per event and reconnects with Last-Event-ID after a drop, like a partner server should.
The key can also come from the NVR_API_KEY environment variable (keeps it out of the shell history).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

import httpx


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--central", default="http://127.0.0.1:8000")
    ap.add_argument("--key", default=os.environ.get("NVR_API_KEY", ""))
    ap.add_argument("--link", default="all", choices=["events", "status", "system", "integrations", "all"])
    ap.add_argument("--types")
    ap.add_argument("--cameras")
    ap.add_argument("--groups", help="only with --link all")
    ap.add_argument("--last-id", type=int)
    ap.add_argument("--count", type=int, default=0, help="stop after this many events (0 = never)")
    ap.add_argument("--raw", action="store_true", help="print the full JSON of each event")
    a = ap.parse_args()
    if not a.key:
        print("Give --key or set NVR_API_KEY", file=sys.stderr)
        return 2
    params = {k: v for k, v in {"types": a.types, "cameras": a.cameras, "groups": a.groups}.items() if v}
    last, seen = a.last_id, 0
    while True:
        headers = {"X-API-Key": a.key, "Accept": "text/event-stream"}
        if last is not None:
            headers["Last-Event-ID"] = str(last)
        try:
            with httpx.stream("GET", f"{a.central.rstrip('/')}/api/ext/v1/sse/{a.link}", params=params,
                              headers=headers, timeout=httpx.Timeout(10, read=60)) as r:
                if r.status_code != 200:
                    print(f"HTTP {r.status_code}: {r.read().decode(errors='replace')}", file=sys.stderr)
                    return 1
                print(f"connected ({a.link}, from id {last})", file=sys.stderr)
                ev_id, ev_type, data = None, None, None
                for line in r.iter_lines():
                    if line.startswith("id: "):
                        ev_id = int(line[4:])
                    elif line.startswith("event: "):
                        ev_type = line[7:]
                    elif line.startswith("data: "):
                        data = line[6:]
                    elif line == "" and ev_type:
                        if ev_id is not None:
                            last = ev_id
                        body = json.loads(data or "{}")
                        if a.raw:
                            print(json.dumps(body))
                        else:
                            cam = (body.get("camera") or {}).get("name") or "-"
                            print(f"{ev_id or '-':>8}  {body.get('time', '')[:23]}  {ev_type:<24} "
                                  f"{body.get('state') or '':<7} {cam}")
                        sys.stdout.flush()
                        if ev_type == "closed":
                            return 1
                        seen += 1
                        if a.count and seen >= a.count:
                            return 0
                        ev_id, ev_type, data = None, None, None
        except httpx.HTTPError as exc:
            print(f"dropped ({exc.__class__.__name__}); reconnecting from {last} in 3 s", file=sys.stderr)
        time.sleep(3)


if __name__ == "__main__":
    sys.exit(main())
