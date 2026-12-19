"""Evidence package signing (docs/EVIDENCE_EXPORT_PLAN.md E2).

Central keeps one Ed25519 key (`EVIDENCE_SIGNING_KEY_FILE`, default data/evidence_key.pem; created on first use, never
sent to nodes). Each package's manifest is signed in its canonical form (sorted keys, no spaces, UTF-8: the same
`canonical()` as tools/verify_export.py), so a pretty-printed manifest.json still verifies.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import threading
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from settings.settings import BASE_DIR, settings

logger = logging.getLogger(__name__)
ALGORITHM = "Ed25519"
_lock = threading.Lock()
_key: Ed25519PrivateKey | None = None
_key_path: Path | None = None


def canonical(manifest: dict) -> bytes:
    """Keep identical to tools/verify_export.py canonical() (tests check it)."""
    return json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def key_path() -> Path:
    configured = settings.EVIDENCE_SIGNING_KEY_FILE.strip()
    path = Path(configured) if configured else BASE_DIR / "data" / "evidence_key.pem"
    return path if path.is_absolute() else BASE_DIR / path


def _load() -> Ed25519PrivateKey:
    global _key, _key_path
    path = key_path()
    with _lock:
        if _key is not None and _key_path == path:
            return _key
        if path.exists():
            key = serialization.load_pem_private_key(path.read_bytes(), password=None)
            if not isinstance(key, Ed25519PrivateKey):
                raise RuntimeError(f"{path} is not an Ed25519 private key")
        else:
            key = Ed25519PrivateKey.generate()
            path.parent.mkdir(parents=True, exist_ok=True)
            pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption())
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # never overwrite an existing key
            with os.fdopen(fd, "wb") as f:
                f.write(pem)
            logger.warning("Created the evidence signing key %s: keep a backup of it", path)
        _key, _key_path = key, path
        return key


def public_key_pem() -> str:
    return _load().public_key().public_bytes(serialization.Encoding.PEM,
                                             serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def fingerprint() -> str:
    """SHA-256 of the raw public key, 16 groups of 4 hex digits (same as verify_export.fingerprint)."""
    raw = _load().public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    digest = hashlib.sha256(raw).hexdigest().upper()
    return " ".join(digest[i:i + 4] for i in range(0, 64, 4))


def sign(manifest: dict) -> str:
    """Base64 Ed25519 signature of the canonical manifest."""
    return base64.b64encode(_load().sign(canonical(manifest))).decode()


def reset_for_tests() -> None:
    global _key, _key_path
    with _lock:
        _key, _key_path = None, None
