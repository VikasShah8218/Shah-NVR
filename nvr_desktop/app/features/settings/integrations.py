"""Settings -> Integrations: pure helpers (port of nvr_client/src/features/settings/IntegrationsTab.tsx).

Server settings of the outside services, added ON TOP of central's .env with no restart
(docs/ESSI-Service-doc/60_RUNTIME_SETTINGS_PLAN.md). .env entries are shown locked; secrets only as set / not set.
"""

from __future__ import annotations

from app.core.auth.permissions import Perm
from app.core.format import fmt_date_time

GROUPS = [
    {"id": "ens", "title": "ENS meeting recordings", "description": "Where the media node may download meeting recordings from."},
    {"id": "satark", "title": "Satark mobile app", "description": "The Satark relay / backend that streams phones to this NVR."},
    {"id": "web", "title": "Web apps (CORS)", "description": "Browser apps allowed to call this API."},
    {"id": "gis", "title": "GIS server", "description": "Mobile cameras are put on the GIS map after a broadcast.", "test": "gis"},
    {"id": "va", "title": "Video Analytics", "description": "Clips are sent for analytics (external-backfill).", "test": "va"},
    {"id": "field", "title": "Field Streams", "description": "Live video pushed from phones and outside apps."},
]
KIND_ORDER = {"switch": 0, "list": 1, "certs": 2, "value": 3}
SOURCE = {"env": ".env", "ui": "this page"}
# who may open the tab (the server's read rule) / change it
VIEW_PERMS = (Perm.INTEGRATIONS_MANAGE, Perm.NODES_MANAGE, Perm.EXTVIDEO_MANAGE, Perm.FIELD_MANAGE)
MANAGE_PERM = Perm.INTEGRATIONS_MANAGE


def status_flags(s: dict) -> list[dict]:
    """The four set / not set chips of the status card."""
    s = s or {}
    lan = s.get("satark_auth_mode") == "lan"
    satark_ok = bool(s.get("satark_login_set")) or lan
    return [
        {"ok": bool(s.get("ens_key_set")),
         "text": f"ENS key {s.get('ens_key_fingerprint')}" if s.get("ens_key_set") else "ENS key not set"},
        {"ok": satark_ok,
         "text": "Satark " + ("LAN mode" if lan else "login set" if s.get("satark_login_set") else "login not set")},
        {"ok": bool(s.get("gis_key_set")), "text": "GIS key set" if s.get("gis_key_set") else "GIS key not set"},
        {"ok": bool(s.get("va_account_set")),
         "text": "VA account set" if s.get("va_account_set") else "VA account not set"},
    ]


def last_change(s: dict) -> str:
    s = s or {}
    if not s.get("last_change_at"):
        return ""
    return (f"Last change: {s.get('last_change_key')} by {s.get('last_change_by')} · "
            f"{fmt_date_time(s['last_change_at'])} (full history in the Audit log)")


def cert_row(c: dict) -> dict:
    days = c.get("days_left") or 0
    return {**c,
            "namesText": "For: " + (", ".join(c.get("names") or []) or "no host names listed"),
            "validText": f"Valid until {fmt_date_time(c.get('not_after'))[:11].strip()} ({days} days) · "
                         f"SHA-256 {(c.get('fingerprint') or '')[:16]}…",
            "warn": days < 30}


def _text(v) -> str:
    return "" if v is None or v == "" else str(v)


def entry_row(e: dict, manage: bool) -> dict:
    """One setting + what its row shows. `canEdit` = the user may change it and the entry allows it."""
    kind = e.get("kind") or "value"
    can_edit = bool(manage and e.get("editable"))
    row = {**e, "kind": kind, "canEdit": can_edit, "help": e.get("help") or "", "reason": e.get("reason") or ""}
    if kind == "switch":
        env_on, on = bool(e.get("env")), bool(e.get("effective"))
        row.update(on=on, state="Off in .env" if not env_on else "On" if on else "Paused",
                   tone="success" if on else "warning" if env_on else "muted")
    elif kind == "list":
        row.update(envItems=list(e.get("env") or []), uiItems=list(e.get("ui") or []),
                   placeholder="192.168.1.50 or 192.168.1.0/24" if e.get("item") == "ipnet"
                   else "https://192.168.1.103:8445")
    elif kind == "certs":
        row.update(certRows=[cert_row(c) for c in e.get("certs") or []])
    else:
        lo, hi = e.get("lo"), e.get("hi")
        numeric = e.get("item") in ("int", "float")
        row.update(uiText=_text(e.get("ui")), effectiveText=_text(e.get("effective")) or "–",
                   sourceText=SOURCE.get(e.get("source") or "", "default"), numeric=numeric,
                   choices=list(e.get("choices") or []),
                   placeholder="http://192.168.1.50:9000" if e.get("item") == "url"
                   else f"allowed {lo} – {hi}" if lo is not None and hi is not None else "")
    return row


def groups(data: dict, manage: bool) -> list[dict]:
    """The cards: each group with its entries (switches, lists, certificates, then values); empty groups left out."""
    entries = (data or {}).get("entries") or []
    out = []
    for g in GROUPS:
        mine = [e for e in entries if e.get("group") == g["id"]]
        if not mine:
            continue
        mine.sort(key=lambda e: KIND_ORDER.get(e.get("kind") or "value", 3))
        out.append({**g, "test": g.get("test", ""), "entries": [entry_row(e, manage) for e in mine]})
    return out


def value_to_send(entry: dict, text: str):
    """A value field's text as the server wants it (numbers for int / float)."""
    if entry.get("item") == "int":
        return int(float(text))
    if entry.get("item") == "float":
        return float(text)
    return text


def remove_cert(entry: dict, fingerprint: str) -> list[str]:
    """The page's PEMs without the one with this fingerprint (`ui_pems` and `certs` are in the same order)."""
    certs = entry.get("certs") or []
    return [pem for i, pem in enumerate(entry.get("ui_pems") or [])
            if i >= len(certs) or certs[i].get("fingerprint") != fingerprint]
