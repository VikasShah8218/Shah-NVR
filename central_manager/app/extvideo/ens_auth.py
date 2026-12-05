"""HMAC check of the ENS recording handoff (docs/essi-service-integration/ENS_VMS_INTEGRATION.md §5.2).

Exactly what the reference VMS accepts (ESSI Frigate fork, frigate/ens_integrations/auth.py), so ENS needs no change:

    canonical = "{timestamp}.POST.{path}.{sha256_hex(raw body)}"
    signature = lowercase_hex(HMAC_SHA256(secret, canonical))
    path      = "/api/v1/integrations/ens/satark-alert-meetings/{room_name}/recordings"

* the path is rebuilt from the room name with ENS_HANDOFF_PATH_PREFIX (ENS signs the path it calls, /api/...);
* the key works as raw UTF-8 text or, when it is base64, as the decoded bytes;
* an optional "sha256=" prefix on the signature is accepted;
* the timestamp must be within ENS_HMAC_SKEW_SECONDS of our clock.
The request id (SHA-256 of the canonical string) lets the caller refuse a replay of the same signed request.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import time

from settings.settings import settings


class ENSAuthError(Exception):
    """The handoff failed authentication; the message is safe to return to the caller."""


class ENSSecretMissing(ENSAuthError):
    """This server has no key: our setup, answered as a plain 'Authentication failed'."""


def canonical_path(room_name: str) -> str:
    return f"{settings.ENS_HANDOFF_PATH_PREFIX}/v1/integrations/ens/satark-alert-meetings/{room_name}/recordings"


def _keys(secret: str) -> list[bytes]:
    keys = [secret.encode("utf-8")]
    try:
        decoded = base64.b64decode(secret, validate=True)
        if decoded and decoded not in keys:
            keys.append(decoded)
    except (binascii.Error, ValueError):
        pass
    return keys


def secrets() -> list[str]:
    return [s.strip() for s in (settings.ENS_HMAC_SECRET, settings.ENS_HMAC_SECRET_OLD) if s and s.strip()]


def fingerprint() -> str:
    """Short public check value to compare keys with the ENS team without sending the key."""
    s = settings.ENS_HMAC_SECRET.strip()
    return hashlib.sha256(("ens-fp:" + s).encode("utf-8")).hexdigest()[:8] if s else ""


def sign(secret: str, room_name: str, body: bytes, timestamp: int) -> str:
    """What ENS sends (used by the tests and tools/ens_simulator.py)."""
    canonical = f"{timestamp}.POST.{canonical_path(room_name)}.{hashlib.sha256(body).hexdigest()}"
    return hmac.new(secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_handoff(room_name: str, timestamp_header: str | None, signature_header: str | None, raw_body: bytes,
                   now: float | None = None) -> tuple[str, int]:
    """(request id, last second it may still arrive) of a correctly signed handoff, else ENSAuthError."""
    keys_text = secrets()
    if not keys_text:
        raise ENSSecretMissing("ENS_HMAC_SECRET is not configured")
    if not timestamp_header or not signature_header:
        raise ENSAuthError("missing signature or timestamp header")
    try:
        ts = int(timestamp_header)
    except (TypeError, ValueError):
        raise ENSAuthError("invalid timestamp header") from None
    skew = settings.ENS_HMAC_SKEW_SECONDS
    if abs((now if now is not None else time.time()) - ts) > skew:
        raise ENSAuthError("timestamp outside allowed skew")
    provided = signature_header.strip()
    if provided.lower().startswith("sha256="):
        provided = provided[len("sha256="):]
    canonical = (f"{timestamp_header.strip()}.POST.{canonical_path(room_name)}."
                 f"{hashlib.sha256(raw_body).hexdigest()}").encode("utf-8")
    if not provided.isascii() or not any(
            hmac.compare_digest(hmac.new(key, canonical, hashlib.sha256).hexdigest(), provided)
            for secret in keys_text for key in _keys(secret)):
        raise ENSAuthError("signature mismatch")
    return hashlib.sha256(canonical).hexdigest(), ts + skew
