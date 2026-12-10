"""Signed calls between central and the media nodes (docs/NODE_AUTH_PLAN.md).

* Every node has its own key, derived here from NODE_AUTH_SECRET + node id + key version, so central stores no keys.
  A node gets its key once, when it registers with the enroll signature (NODE_ENROLL_SECRET).
* A call carries X-Node-Id, X-Node-Ts and X-Node-Sig = HMAC-SHA256(node key, direction / time / method / path / body
  hash). "n2c" = node -> central, "c2n" = central -> node, so a captured call cannot be sent back the other way.
* NODE_AUTH: off = nothing is checked (as before); log = checked and counted, but let through; enforce = refused (401).
* Fail closed (docs/SECURITY_HARDENING_PLAN.md P1): with AUTH_ENABLED (a secured site) the effective mode is enforce,
  except NODE_AUTH=log inside its NODE_AUTH_LOG_UNTIL window (max 7 days). Without valid secrets nothing is accepted.
* A node may act only for itself: a node_id in the path, the query or the JSON body must be its own.
* Node token: a short-lived token, signed with the node's key, that web / desktop send with node-page reads.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException, Request

from settings.settings import settings

logger = logging.getLogger("central.nodeauth")

MODES = ("off", "log", "enforce")
H_ID, H_TS, H_SIG, H_ENROLL, H_NONCE = "X-Node-Id", "X-Node-Ts", "X-Node-Sig", "X-Node-Enroll", "X-Node-Nonce"
H_ERROR = "X-Node-Auth-Error"
REGISTER_PATH = "/internal/v1/nodes/register"


def configured_mode() -> str:
    m = (settings.NODE_AUTH or "off").strip().lower()
    return m if m in MODES else "enforce"  # a typo must not open the door


def secured() -> bool:
    """A site with user sign-in on must not have an open node API (assessment 2026-12-10, C1-C3)."""
    return bool(settings.AUTH_ENABLED)


def log_window_ok(today: date | None = None) -> bool:
    today = today or datetime.now(timezone.utc).date()
    try:
        until = date.fromisoformat((settings.NODE_AUTH_LOG_UNTIL or "").strip())
    except ValueError:
        return False
    return today <= until <= today + timedelta(days=7)


def mode() -> str:
    """The effective mode: what NODE_AUTH says, but never weaker than enforce on a secured site."""
    m = configured_mode()
    if secured() and m != "enforce" and not (m == "log" and log_window_ok()):
        return "enforce"
    return m


def forced() -> bool:
    return mode() != configured_mode()


def secrets_ok() -> bool:
    return (len(settings.NODE_AUTH_SECRET) >= 32 and len(settings.NODE_ENROLL_SECRET) >= 32
            and settings.NODE_AUTH_SECRET != settings.NODE_ENROLL_SECRET)


def active() -> bool:
    return mode() != "off"


def check_settings() -> None:
    """Called on start: log / enforce need both secrets."""
    raw = (settings.NODE_AUTH or "off").strip().lower()
    if raw not in MODES:
        raise RuntimeError(f"NODE_AUTH must be one of {', '.join(MODES)} (got {settings.NODE_AUTH!r})")
    if forced():
        if secrets_ok():
            logger.error("NODE_AUTH=%s on a site with AUTH_ENABLED: node calls are checked as NODE_AUTH=enforce "
                         "(set NODE_AUTH=enforce, or NODE_AUTH=log with NODE_AUTH_LOG_UNTIL for a short rollout)", raw)
        else:
            logger.error("SECURITY: AUTH_ENABLED is on but node authentication is not set up: every media node call "
                         "is REFUSED until NODE_AUTH_SECRET + NODE_ENROLL_SECRET are set (py tools/node_secrets.py) "
                         "and NODE_AUTH=enforce on central and the nodes")
        return
    if raw == "off":
        return
    if len(settings.NODE_AUTH_SECRET) < 32 or len(settings.NODE_ENROLL_SECRET) < 32:
        raise RuntimeError("NODE_AUTH=log/enforce needs NODE_AUTH_SECRET (central only) and NODE_ENROLL_SECRET (also in "
                           "every media node's .env), each at least 32 characters. Make them with: "
                           "py tools/node_secrets.py")
    if settings.NODE_AUTH_SECRET == settings.NODE_ENROLL_SECRET:
        raise RuntimeError("NODE_AUTH_SECRET and NODE_ENROLL_SECRET must differ")


# ---------------------------------------------------------------- keys and signatures


def node_key(node_id: int, version: int) -> str:
    return hmac.new(settings.NODE_AUTH_SECRET.encode(), f"node-key:{node_id}:{version}".encode(),
                    hashlib.sha256).hexdigest()


def body_hash(body: bytes | None) -> str:
    return hashlib.sha256(body or b"").hexdigest()


def sign(key: str, direction: str, ts: int | str, method: str, path: str, body: bytes | None, nonce: str = "") -> str:
    text = f"{direction}\n{ts}\n{nonce}\n{method.upper()}\n{path}\n{body_hash(body)}"
    return hmac.new(key.encode(), text.encode(), hashlib.sha256).hexdigest()


def enroll_sig(ts: int | str, body: bytes | None, nonce: str = "") -> str:
    return hmac.new(settings.NODE_ENROLL_SECRET.encode(), f"enroll\n{ts}\n{nonce}\n{body_hash(body)}".encode(),
                    hashlib.sha256).hexdigest()


def request_path(request: Request) -> str:
    """The path + query exactly as sent (what the caller signed)."""
    raw = request.scope.get("raw_path") or request.url.path.encode()
    path = raw.decode("latin-1") if isinstance(raw, bytes) else str(raw)
    qs = request.scope.get("query_string") or b""
    return f"{path}?{qs.decode('latin-1')}" if qs else path


# ---------------------------------------------------------------- node key state (cached a few seconds)


@dataclass
class KeyState:
    version: int
    revoked: bool
    approved: bool
    at: float = field(default_factory=time.monotonic)


_keys: dict[int, KeyState] = {}


async def key_state(node_id: int) -> KeyState | None:
    cached = _keys.get(node_id)
    if cached and time.monotonic() - cached.at < 5:
        return cached
    from app.nodes.models import MediaNode

    row = await MediaNode.filter(id=node_id).values("key_version", "key_revoked", "approved")
    if not row:
        _keys.pop(node_id, None)
        return None
    state = KeyState(row[0]["key_version"], row[0]["key_revoked"], row[0]["approved"])
    _keys[node_id] = state
    return state


def forget(node_id: int) -> None:
    _keys.pop(node_id, None)


# ---------------------------------------------------------------- what the Nodes page shows (in memory)


@dataclass
class NodeStats:
    signed_calls: int = 0
    last_signed_at: float | None = None
    refused_calls: int = 0  # unsigned or bad (counted in log mode too)
    last_refused_at: float | None = None
    last_error: str | None = None


stats: dict[int, NodeStats] = {}
_last_warn: dict[tuple[int, str], float] = {}


def _ok(node_id: int) -> None:
    s = stats.setdefault(node_id, NodeStats())
    s.signed_calls += 1
    s.last_signed_at = time.time()


def _bad(node_id: int, code: str, message: str, request: Request, status: int = 401) -> None:
    s = stats.setdefault(node_id, NodeStats())
    s.refused_calls += 1
    s.last_refused_at = time.time()
    s.last_error = code
    key = (node_id, code)
    if time.monotonic() - _last_warn.get(key, 0) > 60:  # one line a minute per node and reason
        _last_warn[key] = time.monotonic()
        logger.warning("Node call %s %s from %s (node %s): %s%s", request.method, request.url.path,
                       request.client.host if request.client else "?", node_id or "?", message,
                       "" if mode() == "enforce" else " (NODE_AUTH=log: let through)")
    if mode() == "enforce":
        headers = {H_ERROR: code}
        if code == "clock_skew":
            headers["X-Server-Time"] = str(int(time.time()))
        raise HTTPException(status, message, headers=headers)


def view(node_id: int) -> dict:
    s = stats.get(node_id) or NodeStats()
    return {"mode": mode(), "configured": configured_mode(), "forced": forced(), "secrets": secrets_ok(),
            "signed_calls": s.signed_calls, "last_signed_at": s.last_signed_at,
            "refused_calls": s.refused_calls, "last_refused_at": s.last_refused_at, "last_error": s.last_error}


# ---------------------------------------------------------------- replay guard


_seen: dict[str, float] = {}


def _replayed(sig: str) -> bool:
    now = time.monotonic()
    if len(_seen) > 50000:
        for k in [k for k, exp in _seen.items() if exp < now]:
            _seen.pop(k, None)
    exp = _seen.get(sig)
    if exp is not None and exp > now:
        return True
    _seen[sig] = now + 2 * settings.NODE_AUTH_SKEW_SECONDS
    return False


def _fresh(ts: str) -> bool:
    try:
        return abs(time.time() - int(ts)) <= settings.NODE_AUTH_SKEW_SECONDS
    except (TypeError, ValueError):
        return False


# ---------------------------------------------------------------- incoming: node -> central


def _claimed_node_ids(request: Request, body: bytes) -> set[int]:
    """Every node_id the call speaks for: path, query and the top level of a JSON body."""
    out: set[int] = set()
    for raw in (request.path_params.get("node_id"), request.query_params.get("node_id")):
        if raw is not None:
            try:
                out.add(int(raw))
            except (TypeError, ValueError):
                out.add(-1)
    if body and body[:1] == b"{":
        try:
            data = json.loads(body)
        except ValueError:
            data = None
        if isinstance(data, dict) and data.get("node_id") is not None:
            try:
                out.add(int(data["node_id"]))
            except (TypeError, ValueError):
                out.add(-1)
    return out


async def check_internal(request: Request) -> int | None:
    """The guard for /internal/v1/*: the signing node's id (None while off or when let through in log mode)."""
    if not active() or request.url.path == REGISTER_PATH:  # register is checked in its route (enroll signature)
        return None
    if not secrets_ok():  # forced enforce without secrets: nothing can be checked, so nothing is accepted
        _bad(0, "not_configured", "node authentication is not set up on central (NODE_AUTH secrets)", request, 503)
        return None
    body = await request.body()
    claimed = _claimed_node_ids(request, body)
    attributed = next(iter(claimed), 0) if len(claimed) == 1 else 0
    raw_id, ts, sig = request.headers.get(H_ID), request.headers.get(H_TS), request.headers.get(H_SIG)
    if not (raw_id and ts and sig):
        _bad(attributed, "unsigned", "unsigned node call", request)
        return None
    try:
        node_id = int(raw_id)
    except ValueError:
        _bad(attributed, "bad_node_id", "bad X-Node-Id", request)
        return None
    state = await key_state(node_id)
    if state is None:
        _bad(node_id, "unknown_node", "unknown node", request)
        return None
    if state.revoked:
        _bad(node_id, "key_revoked", "this node's key is revoked", request, 403)
        return None
    if not _fresh(ts):
        _bad(node_id, "clock_skew", f"node clock differs from central by more than {settings.NODE_AUTH_SKEW_SECONDS} s",
             request)
        return None
    expected = sign(node_key(node_id, state.version), "n2c", ts, request.method, request_path(request), body,
                    request.headers.get(H_NONCE, ""))
    if not hmac.compare_digest(expected, sig):
        _bad(node_id, "bad_signature", "bad node signature (old key? re-register)", request)
        return None
    if _replayed(sig):
        _bad(node_id, "replayed", "the same signed call was sent twice", request)
        return None
    if claimed - {node_id}:
        _bad(node_id, "other_node", "a node may act only for itself", request, 403)
        return None
    if not state.approved:
        _bad(node_id, "not_approved", "this node waits for an admin to activate it", request, 403)
        return None
    _ok(node_id)
    return node_id


async def check_enroll(request: Request) -> bool:
    """Register: True when the enroll signature is good (the answer then carries the node key)."""
    if not active():
        return False
    if not secrets_ok():
        _bad(0, "not_configured", "node authentication is not set up on central (NODE_AUTH secrets)", request, 503)
        return False
    ts, sig = request.headers.get(H_TS), request.headers.get(H_ENROLL)
    body = await request.body()
    if not (ts and sig):
        _bad(0, "unsigned", "register without the enroll signature (NODE_ENROLL_SECRET missing on the node?)", request)
        return False
    if not _fresh(ts):
        _bad(0, "clock_skew", f"node clock differs from central by more than {settings.NODE_AUTH_SKEW_SECONDS} s",
             request)
        return False
    if not hmac.compare_digest(enroll_sig(ts, body, request.headers.get(H_NONCE, "")), sig):
        _bad(0, "bad_enroll", "bad enroll signature (NODE_ENROLL_SECRET differs from central's)", request)
        return False
    if _replayed(sig):
        _bad(0, "replayed", "the same register call was sent twice", request)
        return False
    return True


async def signed_by(request: Request, node) -> bool:
    """Register carrying the node's own key signature too (P3): proves it is that node, not a newcomer with the
    shared enroll secret taking over its name."""
    raw_id, ts, sig = request.headers.get(H_ID), request.headers.get(H_TS), request.headers.get(H_SIG)
    if not (raw_id and ts and sig) or raw_id != str(node.id) or not secrets_ok():
        return False
    expected = sign(node_key(node.id, node.key_version), "n2c", ts, request.method, request_path(request),
                    await request.body(), request.headers.get(H_NONCE, ""))
    return hmac.compare_digest(expected, sig)


def refuse_address_change(node, request: Request) -> None:
    _bad(node.id, "address_takeover", f"register as '{node.name}' with a new address but without that node's key "
         "(a different machine?): keeping the old address", request, 409)


def refuse_revoked(node_id: int, request: Request) -> None:
    _bad(node_id, "key_revoked", "this node's key is revoked: activate it again on the Nodes page", request, 403)


# ---------------------------------------------------------------- outgoing: central -> node


def headers_for(node, method: str, path: str, body: bytes | None) -> dict[str, str]:
    """Signed headers for a call to a node (empty while NODE_AUTH is off)."""
    if not active() or not secrets_ok():
        return {}
    ts, nonce = int(time.time()), secrets.token_hex(8)  # the nonce lets two identical calls in one second both pass
    return {H_ID: str(node.id), H_TS: str(ts), H_NONCE: nonce,
            H_SIG: sign(node_key(node.id, node.key_version), "c2n", ts, method, path, body, nonce)}


# ---------------------------------------------------------------- node token (web / desktop node pages)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def node_token(node, subject: str) -> str | None:
    """nt1.<node>.<exp>.<subject>.<sig>, signed with the node's key; None while NODE_AUTH is off."""
    if not active() or not secrets_ok():
        return None
    exp = int(time.time()) + settings.NODE_TOKEN_TTL_SECONDS
    sub = _b64(subject.encode())[:64]
    sig = hmac.new(node_key(node.id, node.key_version).encode(), f"node-token\n{node.id}\n{exp}\n{sub}".encode(),
                   hashlib.sha256).hexdigest()
    return f"nt1.{node.id}.{exp}.{sub}.{sig}"
