"""The license key: payload, signature and the text form people paste (docs/LICENSING_PLAN.md §2).

Text form: Crockford Base32 of (payload 23 bytes + Ed25519 signature 64 bytes) = 140 characters, plus 2 check
characters (first 10 bits of SHA-256 of the bytes) that catch typing mistakes before the signature is checked.
Case does not matter; dashes, spaces and line breaks are ignored; O reads as 0, I and L as 1.
"""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_VALUE = {c: i for i, c in enumerate(ALPHABET)}
_VALUE.update({"O": 0, "I": 1, "L": 1})

FORMAT_VERSION = 1
PRODUCT_NVR = 1
EPOCH = date(2026, 1, 1)
PAYLOAD = struct.Struct(">BBBIHHIHBIB")  # 23 bytes, see §2.1
SIG_LEN = 64
RAW_LEN = PAYLOAD.size + SIG_LEN  # 87
BODY_CHARS = (RAW_LEN * 8 + 4) // 5  # 140
CHECK_CHARS = 2
KEY_CHARS = BODY_CHARS + CHECK_CHARS  # 142
PREFIXES = ("SNVR", "VYOM")
GROUP = 5
NODES_UNLIMITED = 255


class LicenseError(ValueError):
    """A key that can't be used; `code` for clients, the message for people."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Payload:
    tier: int
    serial: int
    issued: date
    valid_days: int  # 0 = never expires
    extra_features: int = 0
    cameras: int = 0  # 0 = tier default
    nodes: int = 0  # 0 = tier default, 255 = unlimited
    machine: bytes = b"\0\0\0\0"  # 4 bytes; zeros = not bound
    product: int = PRODUCT_NVR
    version: int = FORMAT_VERSION

    @property
    def expires_at(self) -> datetime | None:
        if not self.valid_days:
            return None
        return datetime.combine(self.issued + timedelta(days=self.valid_days), time(), tzinfo=timezone.utc)

    @property
    def bound(self) -> bool:
        return self.machine != b"\0\0\0\0"

    def pack(self) -> bytes:
        if len(self.machine) != 4:
            raise ValueError("machine must be 4 bytes")
        return PAYLOAD.pack(self.version, self.product, self.tier, self.serial, (self.issued - EPOCH).days,
                            self.valid_days, self.extra_features, self.cameras, self.nodes,
                            int.from_bytes(self.machine, "big"), 0)

    @classmethod
    def unpack(cls, raw: bytes) -> "Payload":
        version, product, tier, serial, issued, valid, extra, cams, nodes, machine, _ = PAYLOAD.unpack(raw)
        return cls(tier=tier, serial=serial, issued=EPOCH + timedelta(days=issued), valid_days=valid,
                   extra_features=extra, cameras=cams, nodes=nodes, machine=machine.to_bytes(4, "big"),
                   product=product, version=version)


# ---------------------------------------------------------------- text form

def _check(raw: bytes) -> str:
    v = int.from_bytes(hashlib.sha256(raw).digest()[:2], "big") >> 6  # 10 bits
    return ALPHABET[v >> 5] + ALPHABET[v & 31]


def encode(raw: bytes) -> str:
    n = int.from_bytes(raw, "big")
    chars = []
    for _ in range(BODY_CHARS):
        chars.append(ALPHABET[n & 31])
        n >>= 5
    text = "".join(reversed(chars)) + _check(raw)
    return "-".join(text[i:i + GROUP] for i in range(0, len(text), GROUP))


def normalize(text: str) -> str:
    s = "".join(ch for ch in (text or "").upper() if not ch.isspace() and ch not in "-_.")
    if len(s) == KEY_CHARS + 4 and s[:4] in PREFIXES:
        s = s[4:]
    return s


def decode(text: str) -> bytes:
    s = normalize(text)
    if not s:
        raise LicenseError("empty", "Enter a license key")
    if len(s) != KEY_CHARS:
        raise LicenseError("bad_length", f"A license key has {KEY_CHARS} characters; this one has {len(s)}. "
                                         "Check that the whole key was pasted")
    try:
        values = [_VALUE[c] for c in s]
    except KeyError:
        bad = next(c for c in s if c not in _VALUE)
        raise LicenseError("bad_character", f"The key contains '{bad}', which is not used in license keys") from None
    n = 0
    for v in values[:BODY_CHARS]:
        n = (n << 5) | v
    if n >> (RAW_LEN * 8):
        raise LicenseError("typo", "Typing mistake in the key: check it and try again")
    raw = n.to_bytes(RAW_LEN, "big")
    if _check(raw) != "".join(ALPHABET[v] for v in values[BODY_CHARS:]):
        raise LicenseError("typo", "Typing mistake in the key: check it and try again")
    return raw


# ---------------------------------------------------------------- sign / verify

def sign(payload: Payload, private_key: Ed25519PrivateKey) -> str:
    body = payload.pack()
    return encode(body + private_key.sign(body))


def verify(text: str, public_key: Ed25519PublicKey) -> Payload:
    raw = decode(text)
    body, sig = raw[:PAYLOAD.size], raw[PAYLOAD.size:]
    version, product = body[0], body[1]
    if version != FORMAT_VERSION or product != PRODUCT_NVR:
        raise LicenseError("wrong_product", "This is not a license key for this product or version")
    try:
        public_key.verify(sig, body)
    except InvalidSignature:
        raise LicenseError("invalid", "This license key is not valid") from None
    return Payload.unpack(body)
