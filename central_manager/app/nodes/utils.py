"""Storage volume helpers (pure functions, unit-tested)."""

from __future__ import annotations

import re

GIB = 1024**3

_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")  # D:\... or D:/...
_UNC = re.compile(r"^\\\\[^\\/]+\\[^\\/]+")  # \\host\share[\...]


def normalize_volume_path(value: str) -> str:
    r"""Validate and tidy a storage folder path as the node will use it.

    Accepted: a Windows folder on a drive (D:\ShahNVR\recordings), a network share given by its UNC path
    (\\192.168.1.9\nvr\recordings) or an absolute POSIX path (/mnt/nvr, for Linux nodes).
    Mapped drive letters of network shares are accepted as paths, but the node only sees them if they
    are mapped in its own Windows session; UNC paths always work.
    """
    path = value.strip().strip('"')
    if path.startswith("//"):  # //host/share -> \\host\share
        path = path.replace("/", "\\")
    if _WINDOWS_DRIVE.match(path) or _UNC.match(path):
        path = path.replace("/", "\\")
        path = re.sub(r"(?<!^)\\{2,}", r"\\", path)  # collapse doubled separators (keep the leading \\)
        if len(path) > 3:  # keep "D:\" as is
            path = path.rstrip("\\")
        return path
    if path.startswith("/"):
        return path.rstrip("/") or "/"
    raise ValueError(r"Use a full folder path: D:\ShahNVR\recordings, \\server\share\folder or /mnt/nvr")


def is_network_path(path: str) -> bool:
    return path.startswith(("\\\\", "//"))


def gb_to_bytes(gb: float | None) -> int | None:
    return int(gb * GIB) if gb is not None else None


def total_quota(quotas: list[int | None]) -> int | None:
    """Sum of the volume caps, or None when any volume may use its whole disk (or there are none)."""
    if not quotas or any(q is None for q in quotas):
        return None
    return sum(quotas)


# ---------------------------------------------------------------- node addresses (SECURITY_HARDENING_PLAN P3)


def _bad_ip(host: str, loopback_ok: bool) -> str | None:
    import ipaddress

    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        if host.lower() == "localhost":
            return None if loopback_ok else "localhost is only allowed for a node on central's own PC"
        import re

        return None if re.fullmatch(r"[A-Za-z0-9.-]{1,253}", host) else "host name has characters that are not allowed"
    if ip.is_unspecified or ip.is_multicast or ip.is_link_local:
        return f"{host} is not a usable node address (0.0.0.0, multicast, link-local / cloud metadata)"
    if ip.is_loopback and not loopback_ok:
        return "loopback addresses are only allowed for a node on central's own PC"
    return None


def check_node_address(api_url: str, media_host: str, loopback_ok: bool) -> str | None:
    """Why a registering node's address is refused (None = fine). Assessment H1: central calls api_url and reflects
    the answers, so it must be a plain http(s) base URL of a real host."""
    from urllib.parse import urlsplit

    parts = urlsplit(api_url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return "api_url must be http(s)://host:port"
    if parts.username or parts.password or parts.query or parts.fragment or any(c.isspace() for c in api_url):
        return "api_url must not carry user:password, a query, a fragment or spaces"
    try:
        parts.port
    except ValueError:
        return "api_url has a bad port"
    return _bad_ip(parts.hostname, loopback_ok) or (_bad_ip(media_host.strip(), loopback_ok) if media_host.strip()
                                                    else "media_host is missing")
