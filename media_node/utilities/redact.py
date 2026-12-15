"""Keep camera passwords off the node's own pages (docs/TEST_REPORT_FIX_PLAN.md B, test report F-028 / F-064).

The node needs the real credentials (MediaMTX pulls with them, ONVIF events log in with them), but nobody reading the
node API does: the web / desktop node pages, central, or a program on the node PC. They get `rtsp://***@host/...`.
"""

import copy
import re
from urllib.parse import urlsplit, urlunsplit

MASK = "***"
_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/@\s\"']+@")


def mask_url(url: str) -> str:
    """`rtsp://user:pass@host:554/p` -> `rtsp://***@host:554/p`; URLs without a login are returned unchanged."""
    if not isinstance(url, str) or "@" not in url:
        return url
    try:
        parts = urlsplit(url)
    except ValueError:
        return redact_line(url)
    if parts.username is None and parts.password is None:
        return url
    host = parts.netloc.rsplit("@", 1)[1]
    return urlunsplit((parts.scheme, f"{MASK}@{host}", parts.path, parts.query, parts.fragment))


def redact_line(line: str) -> str:
    """Every `scheme://user:pass@` in a free-text line (logs) becomes `scheme://***@`."""
    return _USERINFO.sub(lambda m: f"{m.group(1)}{MASK}@", line) if isinstance(line, str) else line


def mask_assignment(a: dict) -> dict:
    """A copy of one cached camera assignment without its secrets."""
    out = copy.deepcopy(a)
    for s in out.get("streams") or []:
        if isinstance(s, dict) and "source_url" in s:
            s["source_url"] = mask_url(s["source_url"])
    ev = out.get("onvif_events")
    if isinstance(ev, dict):
        for k in ("username", "password"):
            if ev.get(k):
                ev[k] = MASK
    return out
