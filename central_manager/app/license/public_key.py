"""The vendor's license public key, built into the code (docs/LICENSING_PLAN.md §1).

Never read from .env or a file a customer can change: a swapped key would accept self-made licenses.
The private half is only on the vendor's machine (tools/license_issue.py keygen, made 2026-12-18).
"""

from __future__ import annotations

from functools import lru_cache

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key

VENDOR_PUBLIC_KEY_PEM = b"""-----BEGIN PUBLIC KEY-----
MCowBQYDK2VwAyEAx+uDGlmbX7aICwnMX27+gfEj1sEra5/HXD730BO8B4Q=
-----END PUBLIC KEY-----
"""

_override: Ed25519PublicKey | None = None  # tests only (tests/test_license.py)


@lru_cache(maxsize=1)
def _vendor() -> Ed25519PublicKey:
    key = load_pem_public_key(VENDOR_PUBLIC_KEY_PEM)
    assert isinstance(key, Ed25519PublicKey)
    return key


def public_key() -> Ed25519PublicKey:
    return _override or _vendor()
