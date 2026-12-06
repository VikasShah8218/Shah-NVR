"""Signed media tokens (docs/ESSI-Service-doc/40_EXTERNAL_STREAM_API_PLAN.md §5).

SHARED FILE: an identical copy lives in media_node/app/mediaauth/tokens.py (central signs, the nodes check).
Keep the two the same.

Format: "v1.<base64url(payload JSON)>.<base64url(HMAC-SHA256(secret, 'v1.' + payload))>". The payload is short:
  s    subject: "a:<api client id>" (outside application) or "u:<user id>" (our own user)
  c    camera id, a list of camera ids, or "*"
  p    profile or "*"
  k    kind: "live" (MediaMTX paths), "rec" (node recorded media), "vod" (central playlist), "clip" (export file),
       "xv" (External Video Store file, docs/ESSI-Service-doc/30_EXTERNAL_VIDEO_STORE_PLAN.md),
       "pub" (publish to one MediaMTX path), "fu" (clip upload to a node) (51_FIELD_STREAMS_PLAN.md)
  iat  issued at, exp  expires at (epoch seconds)
  r    vod only: [start epoch ms, end epoch ms, flags]
  x    clip: export id; xv: external video id; pub: field session id; fu: upload id
  fu also: v (external video id), n (total bytes, 0 = unknown), f (file name), d (YYYY-MM-DD folder)
Checking needs no database: signature, expiry, then the caller compares camera / kind and the revoked list.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

VERSION = "v1"
KINDS = ("live", "rec", "vod", "clip", "xv", "pub", "fu")


class TokenError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code  # malformed | bad_signature | expired


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _mac(secret: str, body: str) -> str:
    return _b64e(hmac.new(secret.encode("utf-8"), f"{VERSION}.{body}".encode("ascii"), hashlib.sha256).digest())


def sign(secret: str, payload: dict) -> str:
    body = _b64e(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    return f"{VERSION}.{body}.{_mac(secret, body)}"


def make(secret: str, subject: str, kind: str, camera: int | list[int] | str, ttl_seconds: int,
         profile: str = "*", now: float | None = None, **extra) -> tuple[str, int]:
    """A token and its expiry (epoch seconds)."""
    iat = int(now if now is not None else time.time())
    exp = iat + int(ttl_seconds)
    payload = {"s": subject, "k": kind, "c": camera, "p": profile, "iat": iat, "exp": exp, **extra}
    return sign(secret, payload), exp


def verify(token: str, secrets: list[str], now: float | None = None) -> dict:
    """The payload of a valid, unexpired token signed with one of `secrets` (current first, then the old one)."""
    parts = (token or "").split(".")
    if len(parts) != 3 or parts[0] != VERSION or not parts[1] or not parts[2]:
        raise TokenError("malformed")
    if not any(s and hmac.compare_digest(_mac(s, parts[1]), parts[2]) for s in secrets):
        raise TokenError("bad_signature")
    try:
        payload = json.loads(_b64d(parts[1]))
    except (ValueError, UnicodeDecodeError) as exc:
        raise TokenError("malformed") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("exp"), int):
        raise TokenError("malformed")
    if payload["exp"] <= (now if now is not None else time.time()):
        raise TokenError("expired")
    return payload


def allows_camera(payload: dict, camera_id: int) -> bool:
    c = payload.get("c")
    return c == "*" or c == camera_id or (isinstance(c, list) and camera_id in c)


def allows_profile(payload: dict, profile: str) -> bool:
    return payload.get("p", "*") in ("*", profile)


def fingerprint(secret: str) -> str:
    """Short public check value: central and a node compare it to find a mismatched MEDIA_TOKEN_SECRET."""
    return hashlib.sha256(("fp:" + secret).encode("utf-8")).hexdigest()[:8] if secret else ""
