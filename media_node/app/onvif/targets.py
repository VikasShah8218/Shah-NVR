"""Which hosts the ONVIF routes may contact (docs/SECURITY_HARDENING_PLAN.md P2).

The ONVIF API takes a device address from the caller (add-camera flow). Without a check the node becomes a proxy
into its own loopback services (MediaMTX API on 127.0.0.1:9997) and the LAN (assessment 2026-12-10, C4). Refused:
unspecified, multicast and link-local addresses; loopback on a secured node (MEDIA_AUTH on) unless ONVIF_ALLOW_LOOPBACK
(dev simulators on 127.0.0.x); any address
of this node (loopback included) on one of this node's own ports; and, when ONVIF_ALLOWED_NETS is set, anything
outside those networks.
"""

from __future__ import annotations

import ipaddress
import socket
from functools import lru_cache
from urllib.parse import urlsplit

from app.onvif.soap import OnvifError
from settings.settings import settings


class BadTarget(OnvifError):
    code = "bad_target"


def own_ports() -> set[int]:
    return {int(getattr(settings, k)) for k in type(settings).model_fields
        if (k == "PORT" or k.endswith("_PORT")) and isinstance(getattr(settings, k), int) and getattr(settings, k) > 0}


@lru_cache(maxsize=1)
def _own_ips() -> frozenset[str]:
    ips = {"127.0.0.1", "::1"}
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None):
            ips.add(info[4][0].split("%")[0])
    except OSError:
        pass
    return frozenset(ips)


def _allowed_nets() -> list[ipaddress._BaseNetwork]:
    out = []
    for part in (settings.ONVIF_ALLOWED_NETS or "").split(","):
        if part.strip():
            out.append(ipaddress.ip_network(part.strip(), strict=False))
    return out


def _resolve(host: str) -> list[ipaddress._BaseAddress]:
    try:
        return [ipaddress.ip_address(host.strip("[]").split("%")[0])]
    except ValueError:
        pass
    try:
        return [ipaddress.ip_address(i[4][0].split("%")[0]) for i in socket.getaddrinfo(host, None)]
    except OSError:
        return []  # unknown name: the ONVIF call itself will report "unreachable"


def check_target(host: str, port: int) -> None:
    ports, nets = own_ports(), _allowed_nets()
    for ip in _resolve(host):
        if ip.is_unspecified or ip.is_multicast or ip.is_link_local:
            raise BadTarget(f"{host} is not a camera address")
        if ip.is_loopback and settings.MEDIA_AUTH and not settings.ONVIF_ALLOW_LOOPBACK:
            raise BadTarget(f"{host} is this node itself (loopback); cameras are reached on their LAN address")
        if (ip.is_loopback or str(ip) in _own_ips()) and port in ports:
            raise BadTarget(f"port {port} on this node is a node service, not a camera")
        if nets and not any(ip in n for n in nets):
            raise BadTarget(f"{host} is outside ONVIF_ALLOWED_NETS")


def check_url(url: str, host: str) -> None:
    """A URL the caller passed for this device (xaddr): same host, http(s) only, port checked like the device's."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise BadTarget("device URL must be http(s)://host[:port]/...")
    if parts.hostname.lower() != host.strip("[]").lower():
        raise BadTarget("device URL is not on this device's host")
    check_target(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80))
