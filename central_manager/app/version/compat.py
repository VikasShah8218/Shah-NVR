"""Do the parts of one install fit together? (docs/V2_COMPAT_PLAN.md)

Every part reports its version (V1). Central compares each with its own:

    same MAJOR.MINOR (PATCH may differ)         ok           nothing shown
    other MINOR, same MAJOR                     recommended  yellow "Update recommended"
    other MAJOR, or below the minimum           needed       red "Update needed"; a NEW node is refused
    no version, 0.x (every part before V1)      unknown      yellow "Old version"; never refused

Numbers are compared, not text: 1.10.0 is newer than 1.9.0. A "+commit" suffix is ignored.
"""

from __future__ import annotations

import re
from enum import Enum

from utilities.version import BUILD

# Raise these in a release that really breaks older parts (docs/VERSIONING_PLAN.md V3 reminds).
MIN_NODE = "1.0.0"
MIN_DESKTOP = "1.0.0"

_SEMVER = re.compile(r"\s*v?(\d+)\.(\d+)\.(\d+)")


class VersionStatus(str, Enum):
    OK = "ok"
    RECOMMENDED = "recommended"
    NEEDED = "needed"
    UNKNOWN = "unknown"


def parse(version: str | None) -> tuple[int, int, int] | None:
    """`1.2.3`, `1.2.3+61c3017` or `v1.2.3` -> (1, 2, 3); anything else -> None."""
    match = _SEMVER.match(version or "")
    return tuple(int(x) for x in match.groups()) if match else None  # type: ignore[return-value]


def plain(version: str | None) -> str:
    """`1.2.3+61c3017` -> `1.2.3` (what people read); unknown -> `unknown`."""
    parsed = parse(version)
    return ".".join(map(str, parsed)) if parsed else "unknown"


def check(version: str | None, minimum: str, server: str | None = None) -> tuple[VersionStatus, str]:
    """Status of one part and a short sentence saying why (empty when OK)."""
    server = server or BUILD.version
    mine, ours, low = parse(version), parse(server), parse(minimum)
    if ours is None or ours[0] == 0:  # central does not know its own version (0.0.0): nothing to compare
        return VersionStatus.OK, ""
    if mine is None or mine[0] == 0:
        return VersionStatus.UNKNOWN, ("reports no version" if mine is None else f"version {plain(version)}") + \
            f", from before versioning; update it to {plain(server)}"
    if low is not None and mine < low:
        return VersionStatus.NEEDED, (f"version {plain(version)} is too old for this server (needs {minimum} or newer); "
                                      "update the node")
    if mine[0] < ours[0]:
        return VersionStatus.NEEDED, f"version {plain(version)} is older than server version {plain(server)}; update the node"
    if mine[0] > ours[0]:
        return VersionStatus.NEEDED, (f"version {plain(version)} is newer than server version {plain(server)}; "
                                      "update the server first")
    if mine[1] != ours[1]:
        newer = "newer" if mine > ours else "older"
        return VersionStatus.RECOMMENDED, f"version {plain(version)} is {newer} than the server ({plain(server)})"
    return VersionStatus.OK, ""


def node_status(version: str | None, server: str | None = None) -> tuple[VersionStatus, str]:
    return check(version, MIN_NODE, server)


def desktop_status(version: str | None, server: str | None = None) -> tuple[VersionStatus, str]:
    return check(version, MIN_DESKTOP, server)
