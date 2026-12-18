"""Signed calls between this node and central (docs/NODE_AUTH_PLAN.md).

* Outgoing (node -> central): every call carries X-Node-Id / X-Node-Ts / X-Node-Sig, signed with this node's key
  ("n2c"). Register carries the enroll signature instead (NODE_ENROLL_SECRET) and receives the key.
* Incoming (central -> node): control routes (ONVIF, PTZ, event push, field sync) need central's "c2n" signature.
* Node pages (status, logs, segments, ...): central's signature or a node token (web / desktop), or a local caller.
* NODE_AUTH: off = nothing checked; log = checked and logged, let through; enforce = refused (401).
* Fail closed (docs/SECURITY_HARDENING_PLAN.md P1): with MEDIA_AUTH on, the effective mode is enforce, except
  NODE_AUTH=log inside its NODE_AUTH_LOG_UNTIL window (max 7 days).
* Also when central gave this node a key (docs/TEST_REPORT_FIX_PLAN.md B, test report F-028): central hands out keys
  only while it checks nodes itself, so a secured central never leaves an open node behind because MEDIA_AUTH was
  forgotten here. A register answer without a key (central's node auth is off) drops the key again.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import secrets
import time
from datetime import date, datetime, timedelta, timezone

import httpx
from fastapi import HTTPException, Request

from settings.settings import settings

logger = logging.getLogger("node.nodeauth")

MODES = ("off", "log", "enforce")
H_ID, H_TS, H_SIG, H_ENROLL, H_TOKEN = "X-Node-Id", "X-Node-Ts", "X-Node-Sig", "X-Node-Enroll", "X-Node-Token"
H_NONCE = "X-Node-Nonce"
H_ERROR = "X-Node-Auth-Error"
KV_KEY = "node_key"
REGISTER_PATH = "/internal/v1/nodes/register"
REENROLL_CODES = {"unsigned", "bad_signature", "unknown_node"}  # central wants a (new) key: register again


class _State:
    def __init__(self) -> None:
        self.key: str | None = None
        self.key_version: int | None = None
        self.need_register = False
        self.refused = 0  # incoming calls refused (or let through in log mode)
        self.last_error: str | None = None
        self.central_error: str | None = None  # what central said about our calls
        self.seen: dict[str, float] = {}
        self.last_warn: dict[str, float] = {}


state = _State()


def configured_mode() -> str:
    m = (settings.NODE_AUTH or "off").strip().lower()
    return m if m in MODES else "enforce"


def log_window_ok(today: date | None = None) -> bool:
    today = today or datetime.now(timezone.utc).date()
    try:
        until = date.fromisoformat((settings.NODE_AUTH_LOG_UNTIL or "").strip())
    except ValueError:
        return False
    return today <= until <= today + timedelta(days=7)


def secured() -> bool:
    """A secured site: MEDIA_AUTH on here, or central checks nodes (it gave us a key)."""
    return bool(settings.MEDIA_AUTH or state.key)


def mode() -> str:
    """Effective mode: never weaker than enforce on a secured site."""
    m = configured_mode()
    if secured() and m != "enforce" and not (m == "log" and log_window_ok()):
        return "enforce"
    return m


def active() -> bool:
    return mode() != "off"


def cors_origins() -> list[str]:
    """Browser origins allowed to read this node (API, HLS, WebRTC). On a secured site "*" is ignored (test report
    F-064: any web page an operator opened could read the node); list the web app instead."""
    listed = [o.strip().rstrip("/") for o in (settings.CORS_ORIGINS or "").split(",") if o.strip()]
    return [o for o in listed if o != "*"] if secured() else listed


def cors_allows(origin: str) -> bool:
    allowed = cors_origins()
    return "*" in allowed or origin.rstrip("/") in allowed


def _cors_warning() -> None:
    if secured() and "*" in [o.strip() for o in (settings.CORS_ORIGINS or "").split(",")]:
        logger.error("SECURITY: CORS_ORIGINS=* is ignored on a secured node%s; list the web app origins, e.g. "
                     "CORS_ORIGINS=http://192.168.1.3:5180 (browsers can't play this node's video until then)",
                     "" if cors_origins() else " and nothing else is listed")


def check_settings() -> None:
    raw = (settings.NODE_AUTH or "off").strip().lower()
    if raw not in MODES:
        raise RuntimeError(f"NODE_AUTH must be one of {', '.join(MODES)} (got {settings.NODE_AUTH!r})")
    _cors_warning()
    if mode() != raw:
        logger.error("SECURITY: NODE_AUTH=%s with MEDIA_AUTH on: central's calls are checked as NODE_AUTH=enforce%s",
                     raw, "" if len(settings.NODE_ENROLL_SECRET) >= 32 else
                     " but NODE_ENROLL_SECRET is missing, so this node cannot get its key and refuses central's "
                     "control calls (py tools/node_secrets.py)")
        return
    if raw != "off" and len(settings.NODE_ENROLL_SECRET) < 32:
        raise RuntimeError("NODE_AUTH=log/enforce needs NODE_ENROLL_SECRET (at least 32 characters, the same as "
                           "central's). Make it with: py tools/node_secrets.py")


def report() -> dict:
    """For the heartbeat / status page."""
    return {"mode": mode(), "configured": configured_mode(), "has_key": bool(state.key), "key_version": state.key_version,
            "refused": state.refused, "last_error": state.last_error, "central_error": state.central_error}


# ---------------------------------------------------------------- key storage (local SQLite)


async def load_key() -> None:
    from app.node.models import KeyValue

    saved = await KeyValue.get_value(KV_KEY)
    if isinstance(saved, dict) and saved.get("key"):
        state.key, state.key_version = str(saved["key"]), saved.get("version")


async def save_key(key: str | None, version: int | None) -> None:
    from app.node.models import KeyValue

    if not key:
        return
    state.key, state.key_version, state.need_register, state.central_error = key, version, False, None
    await KeyValue.set_value(KV_KEY, {"key": key, "version": version})
    logger.info("Node key received from central (version %s)", version)
    if configured_mode() != "enforce" and mode() == "enforce":
        logger.warning("SECURITY: central uses node authentication, so this node checks central's calls and its own "
                       "pages as NODE_AUTH=enforce (NODE_AUTH=%s here)", configured_mode())
        _cors_warning()


async def drop_key() -> None:
    """Central answered register without a key: its node authentication is off, so this node follows it."""
    from app.node.models import KeyValue

    if not state.key:
        return
    state.key, state.key_version = None, None
    await KeyValue.filter(key=KV_KEY).delete()
    logger.warning("Central sent no node key (its NODE_AUTH is off): the stored key is dropped")


# ---------------------------------------------------------------- signatures (same as central's)


def body_hash(body: bytes | None) -> str:
    return hashlib.sha256(body or b"").hexdigest()


def sign(key: str, direction: str, ts: int | str, method: str, path: str, body: bytes | None, nonce: str = "") -> str:
    text = f"{direction}\n{ts}\n{nonce}\n{method.upper()}\n{path}\n{body_hash(body)}"
    return hmac.new(key.encode(), text.encode(), hashlib.sha256).hexdigest()


def enroll_sig(ts: int | str, body: bytes | None, nonce: str = "") -> str:
    return hmac.new(settings.NODE_ENROLL_SECRET.encode(), f"enroll\n{ts}\n{nonce}\n{body_hash(body)}".encode(),
                    hashlib.sha256).hexdigest()


# ---------------------------------------------------------------- outgoing: node -> central


def sign_request(request: httpx.Request, node_id: int | None) -> None:
    """httpx request hook of the central client."""
    path = request.url.raw_path.decode("latin-1")
    is_register = path.split("?", 1)[0].endswith(REGISTER_PATH)
    # Register is enroll-signed whenever this node has the enroll secret, even with NODE_AUTH off here: a central that
    # checks nodes then hands out a key and this node follows it to enforce (TEST_REPORT_FIX_PLAN B).
    if not active() and not (is_register and settings.NODE_ENROLL_SECRET):
        return
    ts, nonce = int(time.time()), secrets.token_hex(8)
    body = request.content
    if is_register:
        if settings.NODE_ENROLL_SECRET:
            request.headers.update({H_TS: str(ts), H_NONCE: nonce, H_ENROLL: enroll_sig(ts, body, nonce)})
        if state.key and node_id is not None:  # P3: proves we are that node, so central accepts a new address
            request.headers.update({H_ID: str(node_id), H_SIG: sign(state.key, "n2c", ts, request.method, path, body,
                                                                     nonce)})
        return
    if state.key and node_id is not None:
        request.headers.update({H_ID: str(node_id), H_TS: str(ts), H_NONCE: nonce,
                                H_SIG: sign(state.key, "n2c", ts, request.method, path, body, nonce)})


def on_central_refused(code: str | None, detail: str) -> None:
    """Central refused one of our calls (401 / 403 with X-Node-Auth-Error)."""
    if not code:
        return
    state.central_error = code
    if code in REENROLL_CODES:
        state.need_register = True
    if time.monotonic() - state.last_warn.get(f"c:{code}", 0) > 60:
        state.last_warn[f"c:{code}"] = time.monotonic()
        hint = {"clock_skew": "fix this PC's clock (NTP)", "key_revoked": "an admin revoked this node's key",
                "not_approved": "an admin must activate this node on the Nodes page",
                "bad_enroll": "NODE_ENROLL_SECRET differs from central's"}.get(code, "registering again for a new key")
        logger.error("Central refused this node's call (%s): %s. %s", code, detail[:200], hint)


# ---------------------------------------------------------------- incoming


def _is_loopback(ip: str | None) -> bool:
    try:
        return ip is not None and ipaddress.ip_address(ip).is_loopback
    except ValueError:
        return False


def _path(request: Request) -> str:
    raw = request.scope.get("raw_path") or request.url.path.encode()
    path = raw.decode("latin-1") if isinstance(raw, bytes) else str(raw)
    qs = request.scope.get("query_string") or b""
    return f"{path}?{qs.decode('latin-1')}" if qs else path


def _fail(request: Request, code: str, message: str) -> None:
    state.refused += 1
    state.last_error = code
    if time.monotonic() - state.last_warn.get(code, 0) > 60:
        state.last_warn[code] = time.monotonic()
        logger.warning("Call %s %s from %s: %s%s", request.method, request.url.path,
                       request.client.host if request.client else "?", message,
                       "" if mode() == "enforce" else " (NODE_AUTH=log: let through)")
    if mode() == "enforce":
        raise HTTPException(401, message, headers={H_ERROR: code})


def _replayed(sig: str) -> bool:
    now = time.monotonic()
    if len(state.seen) > 20000:
        state.seen = {k: v for k, v in state.seen.items() if v > now}
    if state.seen.get(sig, 0) > now:
        return True
    state.seen[sig] = now + 2 * settings.NODE_AUTH_SKEW_SECONDS
    return False


async def _central_signed(request: Request) -> bool:
    """True when central's signature is good; otherwise _fail (raises in enforce)."""
    from app.node.utils import runtime

    raw_id, ts, sig = request.headers.get(H_ID), request.headers.get(H_TS), request.headers.get(H_SIG)
    if not (raw_id and ts and sig):
        _fail(request, "unsigned", "this call needs central's signature")
        return False
    if not state.key or runtime.node_id is None:
        _fail(request, "no_key", "this node has no key yet (not registered with node auth)")
        return False
    if raw_id != str(runtime.node_id):
        _fail(request, "other_node", "the call is for another node")
        return False
    try:
        fresh = abs(time.time() - int(ts)) <= settings.NODE_AUTH_SKEW_SECONDS
    except ValueError:
        fresh = False
    if not fresh:
        _fail(request, "clock_skew", f"central's clock differs by more than {settings.NODE_AUTH_SKEW_SECONDS} s")
        return False
    body = await request.body()
    nonce = request.headers.get(H_NONCE, "")
    if not hmac.compare_digest(sign(state.key, "c2n", ts, request.method, _path(request), body, nonce), sig):
        _fail(request, "bad_signature", "bad central signature (key rotated? the node re-registers)")
        state.need_register = True
        return False
    if _replayed(sig):
        _fail(request, "replayed", "the same signed call was sent twice")
        return False
    return True


async def require_central(request: Request) -> None:
    """Router / route dependency for control calls (ONVIF, PTZ, event push, field sync)."""
    if active():
        await _central_signed(request)


def _token_ok(token: str) -> str | None:
    """None when the node token is good, else the reason."""
    from app.node.utils import runtime

    parts = token.split(".")
    if len(parts) != 5 or parts[0] != "nt1":
        return "bad node token"
    _, node, exp, sub, sig = parts
    if not state.key or node != str(runtime.node_id):
        return "node token is for another node"
    try:
        if int(exp) < time.time():
            return "node token expired"
    except ValueError:
        return "bad node token"
    expected = hmac.new(state.key.encode(), f"node-token\n{node}\n{exp}\n{sub}".encode(), hashlib.sha256).hexdigest()
    return None if hmac.compare_digest(expected, sig) else "bad node token signature"


async def require_reader(request: Request) -> None:
    """Node pages: central's signature, a node token (header X-Node-Token or ?nt=), or a caller on this PC."""
    if not active():
        return
    if request.headers.get(H_SIG):
        await _central_signed(request)
        return
    if _is_loopback(request.client.host if request.client else None):
        return
    token = request.headers.get(H_TOKEN) or request.query_params.get("nt")
    if not token:
        _fail(request, "no_token", "a node token is required (open the node from the NVR app)")
        return
    reason = _token_ok(token)
    if reason:
        _fail(request, "bad_token", reason)
