"""API keys: "snx_<prefix>_<secret>". The prefix finds the row, the SHA-256 of the whole key is compared."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import secrets

KEY_TAG = "snx"


def new_key() -> tuple[str, str, str]:
    """(full key shown once, prefix, hash)."""
    prefix = secrets.token_hex(4)
    key = f"{KEY_TAG}_{prefix}_{secrets.token_urlsafe(32)}"
    return key, prefix, hash_key(key)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def prefix_of(key: str) -> str | None:
    parts = (key or "").strip().split("_", 2)
    if len(parts) != 3 or parts[0] != KEY_TAG or not parts[1] or not parts[2]:
        return None
    return parts[1]


def matches(key: str, stored_hash: str) -> bool:
    return hmac.compare_digest(hash_key(key.strip()), stored_hash)


def check_networks(values: list[str]) -> list[str]:
    """Normalised IPs / CIDRs; raises ValueError naming the bad entry."""
    out = []
    for raw in values:
        v = raw.strip()
        if not v:
            continue
        try:
            out.append(str(ipaddress.ip_network(v, strict=False)))
        except ValueError as exc:
            raise ValueError(f"Not an IP address or CIDR: {v}") from exc
    return out


def ip_allowed(ip: str | None, allowed: list[str]) -> bool:
    if not allowed:
        return True
    if not ip:
        return False
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in ipaddress.ip_network(n, strict=False) for n in allowed)
