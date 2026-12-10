"""Satark adapter login (docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md §8.2).

The Satark relay signs in like it does to the reference VMS (Satark's vms_auth.py): GET /api/login/key gives an RSA
public key + one-time nonce, POST /api/login sends {"user", "sealed": {key, iv, data}} where data is AES-256-GCM of
{"password", "nonce"} and key is the AES key wrapped with RSA-OAEP-SHA256 (Frigate util/sealed_credentials.py).
The answer sets the cookie frigate_token; later calls carry it plus X-CSRF-TOKEN: 1.

SATARK_AUTH_MODE=lan instead lets SATARK_ALLOWED_IPS call without a login (an on-site install's internal listener).
Either way the calls run as the API client SATARK_CLIENT_NAME (capability "publish").
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import threading
import time

from fastapi import HTTPException, Request

from app.auth.principal import set_current
from app.extapi import keys, media
from app.extapi.models import ApiClient
from app.extapi.services import client_principal
from app.runtime import service as rt
from settings.settings import settings

logger = logging.getLogger("central.satark")

COOKIE = "frigate_token"
NONCE_TTL = 300
PBKDF2_ITERATIONS = 310_000

_lock = threading.Lock()
_private_key = None
_nonce_secret = secrets.token_bytes(32)
_used: dict[str, int] = {}


def _key():
    global _private_key
    if _private_key is None:
        from cryptography.hazmat.primitives.asymmetric import rsa

        with _lock:
            if _private_key is None:
                _private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return _private_key


def public_key() -> str:
    from cryptography.hazmat.primitives import serialization

    der = _key().public_key().public_bytes(serialization.Encoding.DER,
                                           serialization.PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(der).decode("ascii")


def _sign(message: str) -> str:
    return hmac.new(_nonce_secret, message.encode(), hashlib.sha256).hexdigest()


def issue_nonce() -> str:
    message = f"{int(time.time())}.{secrets.token_hex(16)}"
    return f"{message}.{_sign(message)}"


def _spend_nonce(nonce: str) -> None:
    message, _, signature = (nonce or "").rpartition(".")
    if not message or not hmac.compare_digest(signature.encode(), _sign(message).encode()):
        raise ValueError("the nonce was not issued here")
    now = time.time()
    try:
        expires_at = int(message.split(".", 1)[0]) + NONCE_TTL
    except ValueError:
        raise ValueError("bad nonce") from None
    if expires_at < now:
        raise ValueError("the nonce has expired")
    with _lock:
        for spent in [n for n, until in _used.items() if until < now]:
            del _used[spent]
        if nonce in _used:
            raise ValueError("the nonce was already used")
        _used[nonce] = expires_at


def unseal(key: str, iv: str, data: str) -> dict[str, str]:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    oaep = padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None)
    try:
        aes_key = _key().decrypt(base64.b64decode(key), oaep)
        fields = json.loads(AESGCM(aes_key).decrypt(base64.b64decode(iv), base64.b64decode(data), None))
    except (InvalidTag, ValueError, TypeError, RecursionError) as exc:
        raise ValueError("the envelope does not open") from exc
    if not isinstance(fields, dict) or not all(isinstance(v, str) for v in fields.values()):
        raise ValueError("the envelope does not hold string fields")
    _spend_nonce(fields.pop("nonce", ""))
    return fields


# ---------------------------------------------------------------- password (stored as a hash only)

def hash_password(password: str, iterations: int = PBKDF2_ITERATIONS) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iterations, salt, digest = stored.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        got = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), base64.b64decode(salt), int(iterations))
        return hmac.compare_digest(got, base64.b64decode(digest))
    except (ValueError, TypeError):
        return False


def check_login(user: str, password: str) -> bool:
    if not settings.SATARK_PASSWORD_HASH:
        logger.error("Satark login refused: SATARK_PASSWORD_HASH is not set (py tools/field_password.py)")
        return False
    same_user = hmac.compare_digest((user or "").encode(), settings.SATARK_USERNAME.encode())
    return verify_password(password or "", settings.SATARK_PASSWORD_HASH) and same_user


# ---------------------------------------------------------------- the client behind every call

async def satark_client() -> ApiClient:
    client = await ApiClient.filter(name__iexact=settings.SATARK_CLIENT_NAME, deleted_at=None).first()
    if client is None or not client.enabled or "publish" not in (client.capabilities or []):
        logger.error("Satark adapter: API client %r is missing, disabled or lacks the publish capability",
                     settings.SATARK_CLIENT_NAME)
        raise HTTPException(503, f"The Satark API client '{settings.SATARK_CLIENT_NAME}' is not set up")
    return client


def session_token(client: ApiClient) -> tuple[str, int]:
    return media.make(f"a:{client.id}", "satark", "*", settings.SATARK_SESSION_HOURS * 3600)


def _cookie_token(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    if header[:7].lower() == "bearer ":
        return header[7:].strip() or None
    return request.cookies.get(COOKIE)


async def require(request: Request) -> ApiClient:
    """Dependency of every Satark route except login: 404 when the adapter is off, 401 without a valid session."""
    if not rt.on("SATARK_COMPAT_ENABLED"):
        raise HTTPException(404, "Not Found")
    ip = request.client.host if request.client else None
    if settings.SATARK_AUTH_MODE == "lan":
        allowed = rt.satark_allowed()
        if not allowed or not keys.ip_allowed(ip, allowed):  # P5 / assessment M4: an empty list allows nobody
            raise HTTPException(403, "This address may not call the Satark API" if allowed else
                                "Satark LAN mode has no allowed IPs (SATARK_ALLOWED_IPS): every call is refused")
        client = await satark_client()
    else:
        token = _cookie_token(request)
        try:
            payload = media.verify(token or "")
        except Exception:
            raise HTTPException(401, "Unauthorized", headers={"WWW-Authenticate": "Bearer"}) from None
        if payload.get("k") != "satark":
            raise HTTPException(401, "Unauthorized")
        if request.method not in ("GET", "HEAD", "OPTIONS") and not request.headers.get("x-csrf-token"):
            raise HTTPException(403, "Missing CSRF header")
        client = await satark_client()
        if payload.get("s") != f"a:{client.id}":
            raise HTTPException(401, "Unauthorized")
    principal = client_principal(client)
    set_current(principal)
    request.state.principal = principal
    return client
