"""Exports page (evidence export packages, docs/EVIDENCE_EXPORT_PLAN.md E1): pure helpers, port of
nvr_client/src/features/exports/ExportsPage.tsx and EvidenceExportDialog.tsx."""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.format import fmt_date_time, format_bytes, format_duration

MAX_CAMERAS = 16
MAX_HOURS = 168
STATE = {
    "QUEUED": ("Queued", "muted"),
    "RUNNING": ("Exporting", "info"),
    "ASSEMBLING": ("Building ZIP", "info"),
    "READY": ("Ready", "success"),
    "PARTIAL": ("Some parts failed", "warning"),
    "FAILED": ("Failed", "danger"),
    "CANCELLED": ("Cancelled", "muted"),
    "EXPIRED": ("Expired", "muted"),
}
ACTIVE = {"QUEUED", "RUNNING", "ASSEMBLING"}
MODES = [{"value": "original", "label": "Original (as recorded, for evidence)"},
         {"value": "compressed", "label": "Compressed H.264 (smaller)"}]
QUALITIES = [{"value": "high", "label": "High quality"}, {"value": "balanced", "label": "Balanced"},
             {"value": "small", "label": "Small file"}]


def when(iso) -> str:
    return fmt_date_time(iso) if iso else "—"


def state_label(state: str) -> str:
    return STATE.get(state, (state, "muted"))[0]


def state_tone(state: str) -> str:
    return STATE.get(state, (state, "muted"))[1]


def package_row(p: dict) -> dict:
    ready = p.get("state") == "READY"
    return {"id": str(p["id"]), "reference": p.get("reference") or "No reference",
            "who": f"{p.get('created_by') or '—'} · {when(p.get('created_at'))}",
            "state": p.get("state") or "", "stateLabel": state_label(p.get("state") or ""),
            "stateTone": state_tone(p.get("state") or ""), "active": p.get("state") in ACTIVE,
            "percent": float(p.get("percent") or 0),
            "period": f"{when(p.get('start_time'))} → {when(p.get('end_time'))}",
            "cameras": len(p.get("camera_ids") or []),
            "size": format_bytes(p.get("zip_size_bytes")) if ready else f"~{format_bytes(p.get('estimated_bytes'))}"}


ROLES = ["id", "reference", "who", "state", "stateLabel", "stateTone", "active", "percent", "period", "cameras", "size"]


def camera_rows(detail: dict) -> list[dict]:
    rows = []
    for c in detail.get("cameras") or []:
        extra = []
        if c.get("parts_failed"):
            extra.append(f"{c['parts_failed']} failed")
        rows.append({"name": c.get("name") or "", "files": f"{c.get('parts_done', 0)}/{c.get('parts_total', 0)} files"
                                                         f" · {format_bytes(c.get('bytes'))}",
                     "failed": int(c.get("parts_failed") or 0),
                     "gaps": f"gaps {format_duration((c.get('gap_seconds') or 0) * 1000)}"
                     if (c.get("gap_seconds") or 0) > 1 else ""})
    return rows


def progress_text(detail: dict) -> str:
    if detail.get("state") == "ASSEMBLING":
        return "Building the ZIP"
    return f"{detail.get('parts_done', 0)} of {detail.get('parts_total', 0)} files exported"


def estimate_rows(estimate: dict) -> list[dict]:
    rows = []
    for c in estimate.get("cameras") or []:
        gap = sum(g.get("seconds") or 0 for g in c.get("gaps") or [])
        if not c.get("recorded"):
            text, tone = "profile not recorded", "danger"
        elif not c.get("parts"):
            text, tone = "no recording in this period", "danger"
        else:
            text, tone = f"{c['parts']} files · {format_bytes(c.get('bytes'))}", "muted"
        rows.append({"name": c.get("name") or "", "text": text, "tone": tone,
                     "gaps": f"gaps {format_duration(gap * 1000)}" if gap > 1 and c.get("parts") else ""})
    return rows


def estimate_total(estimate: dict) -> str:
    if not estimate:
        return ""
    return (f"{estimate.get('parts', 0)} files · about {format_bytes(estimate.get('bytes'))} · "
            f"{format_duration((estimate.get('recorded_seconds') or 0) * 1000)} recorded")


def problem(camera_ids: list[int], start_ms: float, end_ms: float, now_ms: float) -> str:
    hours = (end_ms - start_ms) / 3_600_000
    if not camera_ids:
        return "Choose at least one camera."
    if len(camera_ids) > MAX_CAMERAS:
        return f"At most {MAX_CAMERAS} cameras."
    if not hours > 0:
        return "The end must be after the start."
    if hours > MAX_HOURS:
        return f"At most {MAX_HOURS // 24} days."
    if end_ms > now_ms + 60_000:
        return "The end cannot be in the future."
    return ""


def iso(ms: float) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def package_body(camera_ids: list[int], start_ms: float, end_ms: float, mode: str, quality: str,
                 reference: str) -> dict:
    return {"camera_ids": list(camera_ids), "profile": "main", "start_time": iso(start_ms), "end_time": iso(end_ms),
            "mode": mode if mode in ("original", "compressed") else "original", "reference": reference.strip() or None,
            "quality": quality if quality in ("high", "balanced", "small") else "balanced", "video_codec": "h264",
            "processor": "auto", "max_height": 0, "max_fps": 0, "include_audio": True, "audio_bitrate_kbps": 128}


def verify_view(result, path: str, expected_fingerprint: str | None) -> dict:
    """The "Verify a package" panel, from verify_export.Result."""
    if result.valid:
        note = ("Signed with this NVR's key." if expected_fingerprint
                else "Signature valid. This NVR's key is unknown here: compare the fingerprint with the published one.")
    else:
        note = "The package was changed, is incomplete, or was not signed by this NVR."
    return {"path": path, "valid": bool(result.valid), "title": "VALID" if result.valid else "NOT VALID", "note": note,
            "facts": [x for x in [
                {"label": "Reference", "value": result.reference or "-"},
                {"label": "Created by", "value": result.created_by or "-"},
                {"label": "Period", "value": result.period},
                {"label": "Files", "value": f"{result.files_checked} of {result.files_listed} checked"
                                            + (f" · {result.missing_parts} part(s) not in the package"
                                               if result.missing_parts else "")},
                {"label": "Signature", "value": "valid" if result.signature_ok else "NOT valid"},
                {"label": "Key", "value": result.fingerprint},
            ] if x["value"]] if result.package_id or result.files_listed else [],
            "problems": list(result.problems[:50]) + ([f"… and {len(result.problems) - 50} more"]
                                                       if len(result.problems) > 50 else [])}


def verify_error(path: str, exc: Exception) -> dict:
    return {"path": path, "valid": False, "title": "NOT VALID", "note": f"Cannot read the package: {exc}",
            "facts": [], "problems": []}
