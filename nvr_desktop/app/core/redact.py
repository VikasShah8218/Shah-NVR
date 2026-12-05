"""Hide sign-in and media tokens in anything that is logged or shown (docs/DESKTOP_AUTH_PLAN.md §6).

`access_token=` is the central sign-in token; `t=` is the node media token of MEDIA_AUTH links (live, playback,
external video files; docs/ESSI-Service-doc/32_EXTERNAL_VIDEO_DESKTOP_PLAN.md §4.3).
"""

import re

_TOKEN_RE = re.compile(r"((?:access_token|(?<=[?&])t)=)[^&\s#\"']+")


def redact(text: str) -> str:
    return _TOKEN_RE.sub(r"\g<1>***", text)
