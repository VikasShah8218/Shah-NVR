"""External Video Store: pure display helpers (port of nvr_client/src/features/extvideo/ExternalVideosPage.tsx).

docs/ESSI-Service-doc/32_EXTERNAL_VIDEO_DESKTOP_PLAN.md §3. No Qt here, so everything is unit-tested directly.
"""

from __future__ import annotations

from pathlib import PurePath

from app.core.downloads import safe_name
from app.core.format import format_bytes

SOURCES = [{"value": "", "label": "All sources"}, {"value": "satark", "label": "Satark"},
           {"value": "trinetra", "label": "Trinetra / Preksha"}, {"value": "ens", "label": "ENS dashboard"}]
STATES = [{"value": "", "label": "Any state"}, {"value": "ready", "label": "Has ready files"},
          {"value": "active", "label": "Downloading"}, {"value": "failed", "label": "Has failed files"}]
SOURCE_LABEL = {"satark": "Satark", "trinetra": "Trinetra", "ens": "ENS"}
SCOPE = {"room_composite": ("Whole meeting", "users"), "participant": ("Participant", "user"),
         "screen_share": ("Screen share", "monitor-up")}
STATUS_LABEL = {"completed": "Ready", "pending": "Waiting", "downloading": "Downloading", "error": "Failed",
                "deleting": "Deleting"}
STATUS_TONE = {"completed": "success", "pending": "muted", "downloading": "info", "error": "danger",
               "deleting": "muted"}
ACCESS_MODES = ("auto", "lan", "public")


def duration_text(seconds: float | None) -> str:
    """4161.6 -> "1:09:22", 245 -> "4:05", None / 0 -> "—" (same as the web)."""
    if not seconds:
        return "—"
    s = round(seconds)
    h, m, r = s // 3600, (s % 3600) // 60, s % 60
    return f"{h}:{m:02d}:{r:02d}" if h else f"{m}:{r:02d}"


def clock(seconds: float | None) -> str:
    """Player time: like duration_text, but 0 -> "0:00"."""
    return duration_text(seconds) if seconds and seconds >= 0.5 else "0:00"


def source_label(c: dict) -> str:
    system = c.get("source_system") or ""
    return SOURCE_LABEL.get(system) or system or c.get("source") or ""


def file_label(item: dict) -> str:
    scope = SCOPE.get(item.get("scope") or "", ("File", ""))[0]
    name = item.get("participant_name")
    return f"{scope}: {name}" if name else scope


def progress(item: dict) -> int | None:
    """Download percent while downloading (None otherwise)."""
    expected = item.get("size_expected") or 0
    if item.get("status") != "downloading" or not expected:
        return None
    return min(100, round((item.get("received_bytes") or 0) * 100 / expected))


def file_row(item: dict) -> dict:
    """An API file + the texts the file row shows."""
    status = item.get("status") or ""
    pct = progress(item)
    meta = f"{format_bytes(item.get('size_bytes') or item.get('size_expected'))} · {duration_text(item.get('duration_seconds'))}"
    if item.get("node_name"):
        meta += f" · on {item['node_name']}"
    if status != "completed" and item.get("attempts"):
        meta += f" · try {item['attempts']}"
    return {**item,
            "label": file_label(item),
            "icon": SCOPE.get(item.get("scope") or "", ("", "video"))[1],
            "statusLabel": STATUS_LABEL.get(status, status) + (f" {pct}%" if pct is not None else ""),
            "tone": STATUS_TONE.get(status, "muted"),
            "meta": meta,
            "errorText": (item.get("last_error") or "") if status == "error" else "",
            "ready": status == "completed",
            "failed": status == "error"}


def collection_row(c: dict) -> dict:
    """An API meeting summary + the texts of its table row."""
    n = c.get("participant_count") or 0
    return {**c,
            "titleText": c.get("title") or c.get("external_ref") or "",
            "subText": f"{c.get('external_ref') or ''} · {n} participant{'' if n == 1 else 's'}",
            "sourceLabel": source_label(c),
            "startedAt": c.get("started_at") or c.get("created_at") or ""}


def participant_rows(participants: list) -> list[dict]:
    return [{"name": str(p.get("display_name") or p.get("identity") or "—"), "role": str(p.get("role") or "—"),
             "joined_at": p.get("joined_at") or "", "left_at": p.get("left_at") or ""}
            for p in participants or [] if isinstance(p, dict)]


def detail_rows(d: dict) -> list[dict]:
    """The meeting facts under the title: [{label, value, kind}] (kind "time" values are ISO times for Fmt)."""
    rows = [{"label": "Started", "value": d.get("started_at") or "", "kind": "time"},
            {"label": "Ended", "value": d.get("ended_at") or "", "kind": "time"},
            {"label": "Received", "value": d.get("created_at") or "", "kind": "time"}]
    by = d.get("created_by") or {}
    if by.get("display_name") or by.get("username"):
        rows.append({"label": "Created by", "value": str(by.get("display_name") or by.get("username")), "kind": "text"})
    alert = d.get("alert") or {}
    if alert.get("message"):
        text = str(alert["message"]) + (f" ({alert['event_type']})" if alert.get("event_type") else "")
        rows.append({"label": "Alert", "value": text, "kind": "text"})
    if d.get("reason"):
        rows.append({"label": "Ended by", "value": str(d["reason"]).replace("_", " "), "kind": "text"})
    if d.get("description"):
        rows.append({"label": "Description", "value": str(d["description"]), "kind": "text"})
    return rows


def status_cards(s: dict | None) -> list[dict]:
    """The 4 status tiles above the list (empty while unknown or when the module is off)."""
    if not s or not s.get("enabled"):
        return []
    counts = s.get("counts") or {}
    nodes = [n for n in s.get("nodes") or [] if n.get("enabled") and n.get("chosen", True)]
    node_text = " · ".join(f"{n.get('name')}: {format_bytes(n.get('free_bytes'))} free{'' if n.get('online') else ' (offline)'}"
                           for n in nodes) or "No storing node reports in"
    active = (counts.get("pending") or 0) + (counts.get("downloading") or 0)
    failed = counts.get("error") or 0
    ttl = s.get("ttl_days") or 0
    key_ok = bool(s.get("ens_key_set") and s.get("ens_origins"))
    return [
        {"icon": "hard-drive", "label": "Stored", "value": format_bytes(s.get("stored_bytes") or 0), "hint": node_text,
         "tone": "info" if nodes and all(n.get("online") for n in nodes) else "warning"},
        {"icon": "film", "label": "Files ready", "value": str(counts.get("completed") or 0),
         "hint": f"kept {ttl} days" if ttl else "kept until deleted", "tone": "success"},
        {"icon": "loader-circle" if active else "download", "label": "Downloading", "value": str(active),
         "hint": f"{failed} failed", "tone": "danger" if failed else "info"},
        {"icon": "key-round", "label": "ENS",
         "value": f"key {s.get('ens_key_fingerprint')}" if s.get("ens_key_set") else "key not set",
         "hint": ", ".join(s.get("ens_origins") or []) or "no download origin set",
         "tone": "success" if key_ok else "warning"},
    ]


def download_name(room: str, server_name: str, item: dict) -> str:
    """`<room>_<stored name>`: the node's name is the stored file (an ENS 1.mkv is kept as 1.mp4)."""
    name = server_name or item.get("original_filename") or f"{item.get('id', 'file')}.mp4"
    if not PurePath(name).suffix:
        name += ".mp4"
    prefix = safe_name(room, "") if room else ""
    name = safe_name(name, "file.mp4")
    return f"{prefix}_{name}" if prefix and not name.startswith(prefix + "_") else name


def base_url(url: str) -> str:
    """scheme://host:port of a node link (what the LAN probe asks)."""
    scheme, _, rest = url.partition("://")
    return f"{scheme}://{rest.split('/', 1)[0]}" if rest else ""
