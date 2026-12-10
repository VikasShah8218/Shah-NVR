"""Runtime settings: the UI part of the integration settings, added ON TOP of .env with no restart
(docs/ESSI-Service-doc/60_RUNTIME_SETTINGS_PLAN.md).

Merge rules (plan §2):
* list   (R2): effective = .env entries + UI entries, de-duplicated; the UI can never remove a .env entry;
* value  (R3): the UI value is used only when .env does not set the field (or sets it empty);
* switch (R4): .env on + UI not paused = on; .env off = off whatever the UI says (the UI can only pause);
* certs:       PEM certificates sent to every media node for ENS downloads (on top of the node's EXTVIDEO_CA_FILE).
Secrets are never here (R5). Readers are synchronous and read an in-memory cache, refreshed after every save and
every 30 s (refresh_tick), so a second central process picks changes up too.
"""

from __future__ import annotations

import hashlib
import ipaddress
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from settings.settings import settings

logger = logging.getLogger("central.runtime")


class SettingRejected(ValueError):
    """A value refused by the checks of plan §6; the message is safe to show."""


@dataclass(frozen=True)
class Spec:
    key: str
    kind: str  # list | value | switch | certs
    group: str  # ens | satark | web | gis | va | field
    label: str
    item: str = ""  # list item check: origin | ipnet;  value check: url | int | float | enum | text
    lo: float | None = None
    hi: float | None = None
    choices: tuple[str, ...] = ()
    help: str = ""


SPECS: tuple[Spec, ...] = (
    # ---- phase 1
    Spec("ENS_DOWNLOAD_ORIGINS", "list", "ens", "Allowed recording addresses", "origin",
         help="ENS servers the media node may download meeting recordings from (scheme://host:port)."),
    Spec("ENS_TRUSTED_CERTS", "certs", "ens", "Trusted certificates",
         help="Self-signed ENS certificates the media nodes trust for downloads (public certificate only)."),
    Spec("SATARK_ALLOWED_IPS", "list", "satark", "Allowed server IPs", "ipnet",
         help="Satark backend IPs / ranges allowed without login (only used when SATARK_AUTH_MODE=lan)."),
    Spec("CORS_ORIGINS", "list", "web", "Allowed browser origins", "origin",
         help="Web apps (browser origins) allowed to call this API."),
    # ---- phase 2: addresses
    Spec("GIS_BASE_URL", "value", "gis", "Server address", "url", help="GIS server (POST /api/v1/cameras)."),
    Spec("GIS_TIMEOUT_SECONDS", "value", "gis", "Timeout (seconds)", "float", 1, 120),
    Spec("VA_BASE_URL", "value", "va", "Server address", "url", help="Video Analytics (external-backfill)."),
    Spec("VA_AUTH_URL", "value", "va", "Login address", "url", help="Service-account login; empty = no login."),
    Spec("VA_POLL_SECONDS", "value", "va", "Poll every (seconds)", "int", 10, 3600),
    Spec("VA_LINK_ACCESS", "value", "va", "Clip link address", "enum", choices=("public", "lan"),
         help="Which node address VA fetches clips from."),
    Spec("VA_BACKFILL_TYPE", "value", "va", "Backfill type", "text"),
    # ---- phase 2: Field Streams timings
    Spec("FIELD_JOIN_SECONDS", "value", "field", "Reconnect joins within (seconds)", "int", 30, 600),
    Spec("FIELD_FIRST_MEDIA_SECONDS", "value", "field", "Wait for first video (seconds)", "int", 30, 600),
    Spec("FIELD_RECONNECT_GRACE_SECONDS", "value", "field", "Reconnect grace (seconds)", "int", 30, 900),
    Spec("FIELD_RETENTION_DAYS", "value", "field", "Keep clips (days)", "int", 1, 3650),
    Spec("FIELD_HEARTBEAT_LOST_SECONDS", "value", "field", "End when phone silent (seconds)", "int", 20, 600,
         help="Video gone and no heartbeat or new session this long: the live ends (app closed without the form)."),
    Spec("FIELD_RELEASE_REJOIN_SECONDS", "value", "field", "End after session deleted (seconds)", "int", 10, 300,
         help="Every session deleted and no new one this long: the live ends (a reconnect opens one sooner)."),
    # ---- phase 2: feature pauses
    Spec("EXTVIDEO_ENABLED", "switch", "ens", "ENS recordings",
         help="Paused: new ENS handoffs get 503 and no downloads start; stored files still play."),
    Spec("FIELD_ENABLED", "switch", "field", "Field Streams",
         help="Paused: no new broadcasts or uploads; running timers stop; stored clips still play."),
    Spec("FIELD_REUSE_CAMERAS", "switch", "field", "One camera per phone",
         help="On: a phone's next live reuses its camera (one Playback timeline). Paused: a new camera per live."),
    Spec("FIELD_STOP_ON_REPORT", "switch", "field", "Report ends the live",
         help="On: the report (sent when the officer presses Stop) ends the live at once and disables the camera. "
              "Paused: the live ends only by the timers."),
    Spec("SATARK_COMPAT_ENABLED", "switch", "satark", "Satark adapter",
         help="Paused: the Satark paths answer 404 (the app cannot log in or stream)."),
    Spec("GIS_ENABLED", "switch", "gis", "GIS registration", help="Paused: GIS jobs wait (failed, retry later)."),
    Spec("VA_ENABLED", "switch", "va", "Video Analytics", help="Paused: new analytics requests fail at once."),
)
BY_KEY = {s.key: s for s in SPECS}
MAX_LIST = 50
MAX_CERTS = 10
MAX_CERT_BYTES = 16 * 1024


# ---------------------------------------------------------------- cache

@dataclass
class _Cache:
    values: dict[str, Any] = field(default_factory=dict)
    meta: dict[str, dict] = field(default_factory=dict)
    version: int = 0


_cache = _Cache()


async def reload() -> None:
    from app.runtime.models import RuntimeSetting

    rows = await RuntimeSetting.all()
    _cache.values = {r.key: (r.value or {}).get("v") for r in rows if r.key in BY_KEY and isinstance(r.value, dict)}
    _cache.meta = {r.key: {"version": r.version, "updated_by": r.updated_by, "updated_ip": r.updated_ip,
                           "updated_at": r.updated_at} for r in rows if r.key in BY_KEY}
    _cache.version = sum(r.version for r in rows)


async def refresh_tick() -> None:
    try:
        await reload()
    except Exception:  # noqa: BLE001 - keep the last good cache
        logger.exception("Runtime settings reload failed; keeping the cached values")


def version() -> int:
    return _cache.version


def ui_value(key: str) -> Any:
    return _cache.values.get(key)


def meta(key: str) -> dict:
    return _cache.meta.get(key, {})


# ---------------------------------------------------------------- readers (used across central)

def _split(raw: str) -> list[str]:
    return [v.strip() for v in str(raw or "").split(",") if v.strip()]


def env_list(key: str) -> list[str]:
    return _split(getattr(settings, key, ""))


def effective_list(key: str) -> list[str]:
    ui = ui_value(key) if isinstance(ui_value(key), list) else []
    return list(dict.fromkeys([*env_list(key), *[str(v) for v in ui]]))


def env_sets(key: str) -> bool:
    """.env (or the environment) sets this field to a non-empty value."""
    return key in settings.model_fields_set and getattr(settings, key) not in ("", None)


def value(key: str) -> Any:
    if env_sets(key):
        return getattr(settings, key)
    ui = ui_value(key)
    return ui if ui not in (None, "") else getattr(settings, key)


def on(key: str) -> bool:
    return bool(getattr(settings, key)) and ui_value(key) != "paused"


def ens_origins() -> list[str]:
    return effective_list("ENS_DOWNLOAD_ORIGINS")


def satark_allowed() -> list[str]:
    return effective_list("SATARK_ALLOWED_IPS")


def cors_allows(origin: str) -> bool:
    if "*" in env_list("CORS_ORIGINS") and not settings.AUTH_ENABLED:  # P7: "*" only on an open (dev) site
        return True
    return origin in effective_list("CORS_ORIGINS")


def ca_pems() -> list[str]:
    v = ui_value("ENS_TRUSTED_CERTS")
    return [str(p) for p in v] if isinstance(v, list) else []


def node_payload() -> dict:
    """What every media node gets in its heartbeat answer (plan §4)."""
    return {"version": version(), "extvideo_ca_pems": ca_pems()}


# ---------------------------------------------------------------- checks (plan §6)

def _host_ok(host: str) -> None:
    if not host:
        raise SettingRejected("host is missing")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if host == "localhost" and not settings.RUNTIME_ALLOW_LOOPBACK:
            raise SettingRejected("localhost is not allowed") from None
        if not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", host):
            raise SettingRejected("host name has characters that are not allowed") from None
        return
    if ip.is_unspecified:
        raise SettingRejected("0.0.0.0 / :: is not allowed")
    if ip.is_link_local:
        raise SettingRejected("link-local addresses (169.254.x.x, cloud metadata) are not allowed")
    if ip.is_loopback and not settings.RUNTIME_ALLOW_LOOPBACK:
        raise SettingRejected("loopback addresses are not allowed")
    if ip.is_multicast:
        raise SettingRejected("multicast addresses are not allowed")


def check_resolved(url: str) -> None:
    """P9 / assessment L5: the saved host name must still not resolve to loopback / link-local / metadata (DNS
    rebinding) at the moment of the call. Raises SettingRejected."""
    import socket

    host = urlsplit(str(url)).hostname or ""
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return  # not resolvable: the call itself reports "not reachable"
    for info in infos:
        _host_ok(info[4][0].split("%")[0])


def check_origin(raw: str) -> str:
    v = str(raw or "").strip().rstrip("/")
    if not v or len(v) > 300 or any(c.isspace() for c in v) or "*" in v:
        raise SettingRejected(f"'{raw}': not an exact origin")
    parts = urlsplit(v)
    if parts.scheme not in ("http", "https"):
        raise SettingRejected(f"'{raw}': must start with http:// or https://")
    if parts.username or parts.password or "@" in parts.netloc:
        raise SettingRejected(f"'{raw}': user:password@ is not allowed")
    if parts.path or parts.query or parts.fragment:
        raise SettingRejected(f"'{raw}': only scheme://host[:port], no path or query")
    try:
        port = parts.port
    except ValueError:
        raise SettingRejected(f"'{raw}': bad port") from None
    try:
        _host_ok(parts.hostname or "")
    except SettingRejected as exc:
        raise SettingRejected(f"'{raw}': {exc}") from None
    host = parts.hostname or ""
    host = f"[{host}]" if ":" in host else host
    return f"{parts.scheme}://{host.lower()}" + (f":{port}" if port else "")


def check_ipnet(raw: str) -> str:
    v = str(raw or "").strip()
    try:
        net = ipaddress.ip_network(v, strict=False)
    except ValueError:
        raise SettingRejected(f"'{raw}': not an IP address or CIDR range") from None
    if net.prefixlen < (16 if net.version == 4 else 48):
        raise SettingRejected(f"'{raw}': range too wide (at most /16 for IPv4, /48 for IPv6)")
    first = net.network_address
    if first.is_link_local or first.is_unspecified or first.is_multicast:
        raise SettingRejected(f"'{raw}': this range is not allowed")
    if first.is_loopback and not settings.RUNTIME_ALLOW_LOOPBACK:
        raise SettingRejected(f"'{raw}': loopback is not allowed")
    return str(net.network_address) if net.num_addresses == 1 else str(net)


def check_url(raw: str) -> str:
    v = str(raw or "").strip()
    if not v:
        return ""
    parts = urlsplit(v)
    if parts.scheme not in ("http", "https"):
        raise SettingRejected("must start with http:// or https://")
    if parts.username or parts.password:
        raise SettingRejected("user:password@ is not allowed (secrets stay in .env)")
    if parts.query or parts.fragment or any(c.isspace() for c in v) or len(v) > 500:
        raise SettingRejected("no query, spaces or fragments")
    _host_ok(parts.hostname or "")
    return v.rstrip("/")


@dataclass
class CertInfo:
    pem: str
    subject: str
    issuer: str
    names: list[str]
    not_after: datetime
    fingerprint: str
    self_signed: bool

    def view(self) -> dict:
        days = (self.not_after - datetime.now(timezone.utc)).days
        return {"subject": self.subject, "issuer": self.issuer, "names": self.names,
                "not_after": self.not_after, "days_left": days, "fingerprint": self.fingerprint,
                "self_signed": self.self_signed}


def _info(cert, pem: str) -> CertInfo:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.x509.oid import ExtensionOID, NameOID

    names: list[str] = []
    try:
        san = cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value
        names = [str(n) for n in san.get_values_for_type(x509.DNSName)] + [
            str(n) for n in san.get_values_for_type(x509.IPAddress)]
    except x509.ExtensionNotFound:
        pass
    cn = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    return CertInfo(pem=pem, subject=str(cn[0].value) if cn else cert.subject.rfc4514_string(),
                    issuer=cert.issuer.rfc4514_string(), names=names, not_after=cert.not_valid_after_utc,
                    fingerprint=cert.fingerprint(hashes.SHA256()).hex(), self_signed=cert.issuer == cert.subject)


def parse_certs(text: str) -> list[CertInfo]:
    """Every certificate in a PEM text. A private key is refused (only the public certificate is ever needed)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    raw = str(text or "")
    if "PRIVATE KEY" in raw:
        raise SettingRejected("This contains a private key. Send only the certificate (BEGIN CERTIFICATE).")
    blocks = re.findall(r"-----BEGIN CERTIFICATE-----[\s\S]+?-----END CERTIFICATE-----", raw)
    if not blocks:
        raise SettingRejected("No certificate found (expected -----BEGIN CERTIFICATE-----)")
    out = []
    for block in blocks:
        if len(block) > MAX_CERT_BYTES:
            raise SettingRejected("Certificate too large")
        try:
            cert = x509.load_pem_x509_certificate(block.encode("ascii"))
        except (ValueError, UnicodeEncodeError):
            raise SettingRejected("The certificate cannot be read (broken PEM)") from None
        if cert.not_valid_after_utc <= datetime.now(timezone.utc):
            raise SettingRejected(f"The certificate expired on {cert.not_valid_after_utc.date()}")
        out.append(_info(cert, cert.public_bytes(serialization.Encoding.PEM).decode("ascii")))
    return out


def check(spec: Spec, raw: Any) -> Any:
    """The clean value to store, or SettingRejected. Lists hold only the UI part (never the .env entries)."""
    if spec.kind == "list":
        if not isinstance(raw, list):
            raise SettingRejected("a list is expected")
        fn = check_origin if spec.item == "origin" else check_ipnet
        env = set(env_list(spec.key))
        items = [v for v in dict.fromkeys(fn(x) for x in raw) if v not in env]
        if len(items) > MAX_LIST:
            raise SettingRejected(f"at most {MAX_LIST} entries")
        return items
    if spec.kind == "certs":
        if not isinstance(raw, list):
            raise SettingRejected("a list of PEM certificates is expected")
        pems = list(dict.fromkeys(c.pem for text in raw for c in parse_certs(str(text))))
        if len(pems) > MAX_CERTS:
            raise SettingRejected(f"at most {MAX_CERTS} certificates")
        return pems
    if spec.kind == "switch":
        if raw not in ("on", "paused"):
            raise SettingRejected("'on' or 'paused' expected")
        return raw
    if spec.item == "url":
        return check_url(raw)
    if spec.item == "enum":
        if raw not in spec.choices:
            raise SettingRejected(f"one of: {', '.join(spec.choices)}")
        return raw
    if spec.item in ("int", "float"):
        try:
            n = int(raw) if spec.item == "int" else float(raw)
        except (TypeError, ValueError):
            raise SettingRejected("a number is expected") from None
        if (spec.lo is not None and n < spec.lo) or (spec.hi is not None and n > spec.hi):
            raise SettingRejected(f"allowed range {spec.lo:g} .. {spec.hi:g}")
        return n
    v = str(raw or "").strip()
    if len(v) > 64 or not re.fullmatch(r"[A-Za-z0-9_.-]*", v):
        raise SettingRejected("letters, digits, _ . - only (max 64)")
    return v


def editable(spec: Spec) -> tuple[bool, str | None]:
    """Whether the UI may change this key now, else the reason shown next to it."""
    if not settings.RUNTIME_SETTINGS_EDIT:
        return False, "Locked: RUNTIME_SETTINGS_EDIT=false in central .env"
    if spec.kind == "value" and env_sets(spec.key):
        return False, "Set in .env"
    if spec.kind == "switch" and not getattr(settings, spec.key):
        return False, "Switched off in .env"
    if spec.key == "CORS_ORIGINS" and "*" in env_list("CORS_ORIGINS") and not settings.AUTH_ENABLED:
        return False, "Any origin is allowed in .env (CORS_ORIGINS=*)"
    return True, None


def fingerprint(text: str, prefix: str) -> str:
    return hashlib.sha256((prefix + text).encode("utf-8")).hexdigest()[:8] if text else ""


def parse_certs_lenient(pem: str) -> list[CertInfo]:
    """A stored certificate for display / audit: an expired one is still shown (days_left < 0)."""
    from cryptography import x509

    try:
        return [_info(x509.load_pem_x509_certificate(str(pem).encode("ascii")), str(pem))]
    except (ValueError, UnicodeEncodeError):
        return []
