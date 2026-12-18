"""Field Streams page: pure helpers (port of nvr_client/src/features/field/FieldStreamsPage.tsx).

Phones, drones and body cams push a live broadcast, then the full clip; the report puts it on the GIS map and can
send the clip to Video Analytics (docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md).
"""

from __future__ import annotations

from app.core.format import fmt_date_time, format_bytes

STATES = [
    {"value": "open", "label": "Open (live / waiting)"},
    {"value": "all", "label": "All"},
    {"value": "live", "label": "Live"},
    {"value": "reconnecting", "label": "Reconnecting"},
    {"value": "waiting", "label": "Waiting"},
    {"value": "ended", "label": "Ended"},
    {"value": "closed", "label": "Closed"},
]
END_REASON = {
    "report": "Stopped by the field user",
    "released": "Field app closed the session",
    "heartbeat_lost": "Field app went silent",
    "operator": "Ended by an operator",
    "no_video": "No video arrived",
    "reconnect_timeout": "Did not reconnect in time",
}
STATE_TONE = {"live": "success", "reconnecting": "warning"}
JOB_TONE = {"done": "success", "running": "info", "sending": "info", "failed": "danger"}
CLIP_LABEL = {"receiving": "Uploading", "completed": "Ready", "error": "Failed", "pending": "Waiting"}
OPEN_STATES = ("live", "reconnecting", "waiting")


def when(iso) -> str:
    return fmt_date_time(iso) if iso else "—"


def duration(value) -> str:
    if not value:
        return "—"
    s = round(value)
    h, m, r = s // 3600, (s % 3600) // 60, s % 60
    return f"{h}:{m:02d}:{r:02d}" if h else f"{m}:{r:02d}"


def title(b: dict) -> str:
    return b.get("username") or b.get("label") or b.get("device_name") or b.get("id") or ""


def job_pill(label: str, status) -> dict:
    return {"text": f"{label} {status}" if status else f"{label} —", "tone": JOB_TONE.get(status or "", "muted")}


def broadcast_row(b: dict) -> dict:
    sub = (b.get("source") or "") + "".join(f" · {b[k]}" for k in ("device_name", "camera_name") if b.get(k))
    live = duration(b.get("live_seconds")) + (f" · {b['drops']}×" if b.get("drops") else "")
    clip = CLIP_LABEL.get(b.get("clip_status") or "", b.get("clip_status") or "—")
    return {"id": b["id"], "title": title(b), "sub": sub, "state": b.get("state") or "",
            "stateTone": STATE_TONE.get(b.get("state") or "", "muted"),
            "endReason": END_REASON.get(b.get("end_reason") or "", b.get("end_reason") or ""),
            "started": when(b.get("started_at")), "live": live, "clip": clip,
            "gis": job_pill("GIS", b.get("gis_status")), "va": job_pill("VA", b.get("va_status"))}


ROLES = ["id", "title", "sub", "state", "stateTone", "endReason", "started", "live", "clip", "gis", "va"]


def status_cards(s: dict) -> list[dict]:
    """The four tiles over the list (empty when the module is off: the page shows the warning instead)."""
    if not s or not s.get("enabled"):
        return []
    va = ("on" if s.get("va_login") else "on, no login") if s.get("va_enabled") else "off"
    pushers = s.get("publish_clients") or 0
    satark_hint = ('create the API client "satark" with Push video' if s.get("satark_enabled") and not s.get("satark_client")
                   else f"{pushers} app{'' if pushers == 1 else 's'} may push video")
    return [
        {"icon": "radio", "title": f"{s.get('live', 0)} live",
         "hint": f"{s.get('reconnecting', 0)} reconnecting · {s.get('today', 0)} today",
         "tone": "success" if s.get("live") else "muted", "hintTone": "warning" if s.get("reconnecting") else "muted"},
        {"icon": "upload", "title": f"{s.get('uploads_active', 0)} uploading",
         "hint": f"{s.get('analytics_running', 0)} in analysis", "tone": "info" if s.get("uploads_active") else "muted",
         "hintTone": "muted"},
        {"icon": "scan-search", "title": f"GIS {'on' if s.get('gis_enabled') else 'off'} · VA {va}",
         "hint": f"{s.get('hook_failures', 0)} failed hand-offs", "tone": "muted",
         "hintTone": "danger" if s.get("hook_failures") else "muted"},
        {"icon": "smartphone",
         "title": f"Satark on ({s.get('satark_auth_mode')})" if s.get("satark_enabled") else "Satark off",
         "hint": satark_hint,
         "tone": "muted" if not s.get("satark_enabled") else "success" if s.get("satark_client") else "warning",
         "hintTone": "muted"},
    ]


def facts(b: dict) -> list[dict]:
    rows = [
        ("Device", " · ".join(x for x in (b.get("device_name"), b.get("device_id")) if x) or "—"),
        ("Started", when(b.get("started_at"))),
        ("First video", when(b.get("first_live_at"))),
        ("Ended", when(b.get("ended_at"))),
        ("Ended by", END_REASON.get(b.get("end_reason") or "", b.get("end_reason") or "") or "—"),
        ("Live time", duration(b.get("live_seconds"))
         + (f" · {b['drops']} drop{'' if b['drops'] == 1 else 's'}" if b.get("drops") else "")),
        ("Node", b.get("node_name") or "—"),
    ]
    if b.get("camera_name"):
        rows.append(("Name", b["camera_name"]))
    return [{"label": k, "value": v} for k, v in rows]


def report_rows(report: dict | None) -> list[dict]:
    if not report:
        return []
    r = report
    s = lambda k: None if r.get(k) in (None, "") else str(r[k])  # noqa: E731
    rows = []
    if s("username"):
        rows.append(("Officer", s("username") + (f" (#{s('user_id')})" if s("user_id") else "")))
    if s("purpose"):
        rows.append(("Purpose", s("purpose")))
    lat, lon = r.get("location_lat"), r.get("location_lon")
    if lat is not None and lon is not None:
        place = " · ".join(x for x in (s("location_text"), s("landmark"), s("district_name") or s("district")) if x)
        rows.append(("Location", f"{place or '—'}  ({lat:.5f}, {lon:.5f})"))
    asked = ", ".join(r.get("analytics_types") or []) or "default"
    rows.append(("Analytics", f"asked: {asked}" if r.get("require_analytics") else "not asked"))
    if r.get("blacklisted_vehicle"):
        rows.append(("Vehicle", f"Blacklisted {s('blacklisted_vehicle_number') or ''}".strip()))
    if s("notes"):
        rows.append(("Notes", s("notes")))
    return [{"label": k, "value": v, "danger": k == "Vehicle"} for k, v in rows]


def clip_row(c: dict) -> dict:
    status = c.get("status") or ""
    label = CLIP_LABEL.get(status, status)
    if status == "receiving" and c.get("size_expected"):
        label += f" {min(100, round((c.get('received_bytes') or 0) * 100 / c['size_expected']))}%"
    meta = f"{format_bytes(c.get('size_bytes') or c.get('size_expected'))} · {duration(c.get('duration_seconds'))}"
    if c.get("expires_at"):
        meta += f" · kept until {when(c['expires_at'])}"
    tone = JOB_TONE["done"] if status == "completed" else JOB_TONE["failed"] if status == "error" else JOB_TONE["running"]
    return {"id": c["id"], "filename": c.get("filename") or "", "statusLabel": label, "tone": tone, "meta": meta,
            "error": c.get("last_error") or "", "ready": status == "completed"}


def job_row(j: dict) -> dict:
    status = j.get("status") or ""
    meta = (f"{j.get('process_id') or '—'} · {j.get('trigger') or 'auto'}"
            + (f" by {j['created_by']}" if j.get("created_by") else "") + f" · {when(j.get('created_at'))}"
            + (f" · try {j['attempts']}" if (j.get("attempts") or 0) > 1 else "")
            + (f" · next {when(j['next_try_at'])}" if status == "pending" and j.get("next_try_at") else ""))
    extra = []
    if j.get("kind") == "va" and j.get("modes"):
        extra.append(", ".join(j["modes"]))
    if j.get("detections") is not None:
        extra.append(f"{j['detections']} detections")
    return {"id": j["id"], "name": "GIS map" if j.get("kind") == "gis" else "Video Analytics", "status": status,
            "tone": JOB_TONE.get(status, "muted"), "extra": " · ".join(extra), "meta": meta,
            "error": j.get("last_error") or "", "canRetry": status in ("failed", "cancelled"),
            "canStop": j.get("kind") == "va" and status in ("running", "pending", "sending")}


def session_rows(sessions: list[dict]) -> list[dict]:
    return [{"text": f"#{i + 1} · {when(s.get('created_at'))}", "open": not s.get("released_at"),
             "state": (s.get("release_reason") or "released").replace("_", " ") if s.get("released_at") else "open"}
            for i, s in enumerate(sessions or [])]
