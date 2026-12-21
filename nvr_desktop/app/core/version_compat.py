"""Does this desktop app fit the server? (docs/V2_COMPAT_PLAN.md; same rules as central's app/version/compat.py)

    below the server's min_desktop, or other MAJOR    needed       red banner on every page
    other MINOR                                       recommended  yellow note in Settings -> About
    same MAJOR.MINOR, or a version is unknown         ok           nothing

The desktop is never refused by the server; this only tells people to update.
"""

from __future__ import annotations

import re

_SEMVER = re.compile(r"\s*v?(\d+)\.(\d+)\.(\d+)")


def parse(version: str | None) -> tuple[int, int, int] | None:
    match = _SEMVER.match(version or "")
    return tuple(int(x) for x in match.groups()) if match else None  # type: ignore[return-value]


def plain(version: str | None) -> str:
    parsed = parse(version)
    return ".".join(map(str, parsed)) if parsed else "unknown"


def desktop_status(mine: str | None, server: str | None, minimum: str | None) -> tuple[str, str]:
    """("ok" | "recommended" | "needed", sentence for people)."""
    me, them, low = parse(mine), parse(server), parse(minimum)
    if me is None or them is None or me[0] == 0 or them[0] == 0:
        return "ok", ""  # one side does not know its version: nothing sensible to say
    if low is not None and me < low:
        return "needed", (f"This app ({plain(mine)}) is too old for the server ({plain(server)}). "
                          f"Install version {minimum} or newer.")
    if me[0] < them[0]:
        return "needed", (f"This app ({plain(mine)}) is older than the server ({plain(server)}). "
                          f"Install version {plain(server)}.")
    if me[0] > them[0]:
        return "needed", (f"This app ({plain(mine)}) is newer than the server ({plain(server)}). "
                          "Ask the administrator to update the server.")
    if me[1] != them[1]:
        newer = "newer" if me > them else "older"
        return "recommended", f"This app ({plain(mine)}) is {newer} than the server ({plain(server)})."
    return "ok", ""
