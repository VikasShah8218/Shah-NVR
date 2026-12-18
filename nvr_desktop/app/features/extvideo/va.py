"""Video Analytics for ENS meeting recordings: pure helpers (port of nvr_client/src/features/extvideo/VaPanel.tsx).

One VA job per chosen file. The main recording (the room composite, longest first) is picked by default: it already
holds every participant, so more files = duplicate alerts (docs/ESSI-Service-doc/57_ENS_VA_ANALYTICS_PLAN.md).
"""

from __future__ import annotations

import re

from app.features.extvideo.format import file_label

MODES = [
    {"value": "anpr", "label": "Number plates (ANPR)"},
    {"value": "frs", "label": "Faces (FRS)"},
    {"value": "crowd", "label": "Crowd"},
    {"value": "abandoned", "label": "Abandoned object"},
]
BACKFILL = [
    {"value": "match", "label": "Only watchlist plates (recommended)"},
    {"value": "blacklist", "label": "Every plate, add to watchlist"},
]
JOB_LABEL = {"pending": "Queued", "sending": "Sending", "running": "Analysing", "done": "Done", "failed": "Failed",
             "cancelled": "Stopped"}
JOB_TONE = {"pending": "muted", "sending": "info", "running": "info", "done": "success", "failed": "danger",
            "cancelled": "muted"}
ACTIVE = ("pending", "sending", "running")


def badge_text(job: dict) -> str:
    status = job.get("status") or ""
    text = f"VA {JOB_LABEL.get(status, status)}"
    if job.get("detections") is not None and status in ("done", "running"):
        text += f" · {job['detections']}"
    return text


def job_row(job: dict, when: str = "") -> dict:
    """An API job + the texts the panel shows (`when` = the created time, formatted by the caller)."""
    status = job.get("status") or ""
    meta = " · ".join(x for x in (job.get("process_id") or "", ", ".join(job.get("modes") or []), when,
                                  job.get("created_by") or "") if x)
    return {**job,
            "name": job.get("filename") or job.get("item_id") or "",
            "badge": badge_text(job),
            "tone": JOB_TONE.get(status, "muted"),
            "active": status in ACTIVE,
            "meta": meta,
            "errorText": (job.get("last_error") or "") if status == "failed" else "",
            "canRetry": status in ("failed", "cancelled"),
            "canStop": status in ACTIVE,
            "tip": job.get("last_error") or job.get("process_id") or ""}


def latest_jobs(jobs: list[dict]) -> dict[str, dict]:
    """The newest job of each file (jobs come newest first)."""
    out: dict[str, dict] = {}
    for j in jobs or []:
        if j.get("item_id") and j["item_id"] not in out:
            out[j["item_id"]] = j
    return out


def ready_files(files: list[dict]) -> list[dict]:
    return [f for f in files or [] if f.get("status") == "completed"]


def main_file(files: list[dict]) -> dict | None:
    """The room composite if there is one (the longest), else the longest file."""
    pool = [f for f in files if f.get("scope") == "room_composite"] or list(files)
    return max(pool, key=lambda f: f.get("duration_seconds") or 0, default=None)


def send_choices(detail: dict, jobs: list[dict]) -> dict:
    """What the send dialog starts with: ready files (main one chosen), the alert's district / landmark."""
    files = ready_files(detail.get("files") or [])
    main = main_file(files)
    sent = latest_jobs(jobs)
    alert = detail.get("alert") or {}
    text = lambda v: "" if v is None else str(v)  # noqa: E731
    return {
        "files": [{"id": f["id"], "label": file_label(f), "filename": f.get("original_filename") or "",
                   "chosen": main is not None and f["id"] == main["id"],
                   "sent": badge_text(sent[f["id"]]) if f["id"] in sent else "",
                   "sentTone": JOB_TONE.get(sent[f["id"]].get("status"), "muted") if f["id"] in sent else ""}
                  for f in files],
        "district": text(alert.get("district_name") or alert.get("district")),
        "landmark": text(alert.get("landmark") or alert.get("location_text") or alert.get("location")),
    }


def send_body(item_ids: list[str], modes: list[str], backfill: str, district: str, landmark: str,
              rerun: bool) -> dict:
    """The send request, as the web builds it: a number = VA district id, else a district name."""
    body: dict = {"item_ids": list(item_ids), "modes": list(modes), "backfill_type": backfill,
                  "generated_by": "SATARK", "rerun": bool(rerun)}
    d = (district or "").strip()
    if d:
        body["district" if re.fullmatch(r"\d+", d) else "district_name"] = d
    if (landmark or "").strip():
        body["landmark"] = landmark.strip()
    return body
