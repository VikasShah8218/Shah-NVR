"""API clients (outside applications of the external stream API): pure helpers, port of
nvr_client/src/features/apiclients/ApiClientsPage.tsx (docs/ESSI-Service-doc/40_EXTERNAL_STREAM_API_PLAN.md §9,
42_EXTERNAL_EVENTS_SSE_PLAN.md, 51_FIELD_STREAMS_PLAN.md).

The form edits a *draft* (plain dict, text fields as the user typed them); `to_body` turns it into the request.
"""

from __future__ import annotations

import copy
import re
from datetime import datetime

from app.core.format import fmt_date_time

PROTOCOLS = [
    {"key": "rtsp", "label": "RTSP", "hint": "live, servers / VLC"},
    {"key": "hls", "label": "LL-HLS", "hint": "live, browsers / phones"},
    {"key": "webrtc", "label": "WebRTC", "hint": "live, lowest delay"},
    {"key": "vod", "label": "Recorded HLS", "hint": "playback"},
    {"key": "clip", "label": "MP4 clips", "hint": "downloads"},
]
EVENT_GROUPS = [
    {"key": "events", "label": "Camera events", "hint": "motion, tamper, video loss, inputs, analytics, operator marks",
     "extra": False},
    {"key": "status", "label": "Camera status",
     "hint": "online / offline, recording started / stopped, moved, added / removed", "extra": False},
    {"key": "system", "label": "System", "hint": "nodes, storage, failover", "extra": True},
    {"key": "integrations", "label": "Integrations", "hint": "Field Streams, ENS, VA jobs, clips ready", "extra": True},
]
EVENT_KEYS = [g["key"] for g in EVENT_GROUPS]

EMPTY = {
    "name": "", "description": "", "enabled": True, "expires": "", "all_cameras": False, "scopes": [],
    "protocols": [p["key"] for p in PROTOCOLS], "allowed_ips": "", "link_ttl_hours": "2", "access": "lan",
    "capabilities": ["view"],
    "field": {"gis": False, "va": False, "va_modes": "anpr", "source_label": "", "generated_by": "",
              "retention_days": "30"},
    "events": {"max_connections": "", "types": "", "links": False, "motion_clips": False},
}


def empty_draft() -> dict:
    return copy.deepcopy(EMPTY)


def _num(v: float) -> str:
    return f"{v:g}"


def to_draft(c: dict) -> dict:
    fo, eo = c.get("field_options") or {}, c.get("event_options") or {}
    return {
        "name": c.get("name") or "", "description": c.get("description") or "", "enabled": bool(c.get("enabled")),
        "expires": (c.get("expires_at") or "")[:10], "all_cameras": bool(c.get("all_cameras")),
        "scopes": [{"kind": s["kind"], "ref_id": s["ref_id"], "label": s.get("label")} for s in c.get("scopes") or []],
        "protocols": list(c.get("protocols") or []), "allowed_ips": "\n".join(c.get("allowed_ips") or []),
        "link_ttl_hours": _num(round((c.get("link_ttl_seconds") or 7200) / 3600, 2)),
        "access": "public" if c.get("access") == "public" else "lan",
        "capabilities": list(c.get("capabilities") or ["view"]),
        "field": {"gis": bool(fo.get("gis")), "va": bool(fo.get("va")),
                  "va_modes": ", ".join(fo.get("va_modes") or ["anpr"]), "source_label": fo.get("source_label") or "",
                  "generated_by": fo.get("generated_by") or "", "retention_days": str(fo.get("retention_days") or 30)},
        "events": {"max_connections": str(eo["max_connections"]) if eo.get("max_connections") else "",
                   "types": ", ".join(eo.get("types") or []), "links": bool(eo.get("links")),
                   "motion_clips": bool(eo.get("motion_clips"))},
    }


def _words(text: str, lower: bool = False) -> list[str]:
    out = [x.strip() for x in re.split(r"[\s,]+", text or "") if x.strip()]
    return [x.lower() for x in out] if lower else out


def _float(text: str) -> float | None:
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def to_body(d: dict) -> dict:
    hours = _float(d.get("link_ttl_hours"))
    expires = None
    if d.get("expires"):  # end of that day, this computer's time zone
        day = datetime.strptime(d["expires"], "%Y-%m-%d").replace(hour=23, minute=59, second=59)
        expires = day.astimezone().isoformat()
    f, e = d["field"], d["events"]
    days = _float(f.get("retention_days"))
    conns = _float(e.get("max_connections"))
    return {
        "name": d["name"].strip(), "description": d["description"].strip() or None, "enabled": bool(d["enabled"]),
        "expires_at": expires, "all_cameras": bool(d["all_cameras"]),
        "scopes": [] if d["all_cameras"] else [{"kind": s["kind"], "ref_id": s["ref_id"]} for s in d["scopes"]],
        "protocols": list(d["protocols"]), "allowed_ips": _words(d.get("allowed_ips")),
        "link_ttl_seconds": round((hours if hours and hours > 0 else 2) * 3600), "access": d["access"],
        "capabilities": list(d["capabilities"]),
        "field_options": {"gis": bool(f["gis"]), "va": bool(f["va"]), "va_modes": _words(f["va_modes"], lower=True),
                          "source_label": f["source_label"].strip(),
                          "generated_by": f["generated_by"].strip() or "SATARK",
                          "retention_days": max(1, round(days)) if days else 30},
        "event_options": {"max_connections": min(100, round(conns)) if conns and conns > 0 else None,
                          "types": _words(e["types"], lower=True), "links": bool(e["links"]),
                          "motion_clips": bool(e["motion_clips"])},
    }


def valid(d: dict) -> bool:
    return bool(d["name"].strip()) and bool(d["protocols"])


def client_row(c: dict) -> dict:
    scopes = len(c.get("scopes") or [])
    what = "All cameras" if c.get("all_cameras") else f"{scopes} scope item{'' if scopes == 1 else 's'}"
    what += f" · {len(c.get('protocols') or [])} protocols"
    if "publish" in (c.get("capabilities") or []):
        what += " · pushes video"
    used = (f"Last used {fmt_date_time(c['last_used_at'])}" + (f" from {c['last_ip']}" if c.get("last_ip") else "")
            if c.get("last_used_at") else "Never used")
    return {"id": c["id"], "name": c.get("name") or "", "enabled": bool(c.get("enabled")), "what": what, "used": used}


def header_text(c: dict) -> str:
    by = f" by {c['created_by']}" if c.get("created_by") else ""
    return f"{c.get('request_count') or 0:,} requests · created {fmt_date_time(c.get('created_at'))}{by}"


def usage_row(u: dict) -> dict:
    ok = u.get("status") == "ok"
    code = (u.get("detail") or {}).get("code") if isinstance(u.get("detail"), dict) else None
    return {"at": fmt_date_time(u.get("at")), "action": (u.get("action") or "").replace("ext.", ""), "ok": ok,
            "camera": f"camera #{u['camera_id']}" if u.get("camera_id") is not None else "",
            "ip": u.get("ip") or "", "error": "" if ok else str(code or u.get("status") or "")}


def scope_row(s: dict) -> dict:
    kind = s["kind"]
    return {**s, "text": s.get("label") or f"{kind} #{s['ref_id']}",
            "icon": {"group": "folder", "location": "map-pin", "camera": "camera"}.get(kind, "camera"),
            "hint": "camera" if kind == "camera" else f"{kind} + below"}
