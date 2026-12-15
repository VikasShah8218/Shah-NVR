"""Refuse text that can't be stored or sent back (docs/TEST_REPORT_FIX_PLAN.md A, test report F-045 / F-063).

A lone UTF-16 surrogate (U+D800..U+DFFF, e.g. JSON "\\ud800") passes pydantic as a normal str. Saved into a camera it
made every camera/node reply fail to encode (500 on the whole camera API until the value was removed). NUL (U+0000) is
refused by Postgres (500). This app-wide dependency checks path, query and JSON body before any route code runs, so
nothing is saved, and answers the normal 422 (400 on the external API, via main.py's handler).

Valid surrogate *pairs* in JSON ("\\ud83d\\ude00" = an emoji) arrive as one normal code point and pass.
"""

import json

from fastapi import Request
from fastapi.exceptions import RequestValidationError

MESSAGE = "Text contains an invalid character (a lone surrogate or NUL)"
_SKIP_TYPES = ("multipart/", "application/x-www-form-urlencoded", "application/octet-stream", "video/", "image/",
               "audio/")
MAX_DEPTH = 64


def _bad_str(s: str) -> bool:
    return any(c == "\x00" or "\ud800" <= c <= "\udfff" for c in s)


def _safe(part):
    """A location part the error reply can encode: a bad key itself is in the location (U+FFFD in its place)."""
    if isinstance(part, str) and _bad_str(part):
        return "".join("\ufffd" if c == "\x00" or "\ud800" <= c <= "\udfff" else c for c in part)
    return part


def bad_text(value) -> tuple | None:
    """The location of the first bad string in a JSON value (dict keys included), else None. Safe to send back."""
    hit = _find(value, (), 0)
    return None if hit is None else tuple(_safe(p) for p in hit)


def _find(value, path: tuple, depth: int) -> tuple | None:
    if isinstance(value, str):
        return path if _bad_str(value) else None
    if depth > MAX_DEPTH:
        return None
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(k, str) and _bad_str(k):
                return path + (k,)
            hit = _find(v, path + (k,), depth + 1)
            if hit is not None:
                return hit
    elif isinstance(value, list):
        for i, v in enumerate(value):
            hit = _find(v, path + (i,), depth + 1)
            if hit is not None:
                return hit
    return None


def _refuse(loc: tuple) -> None:
    raise RequestValidationError([{"type": "string_bad_character", "loc": list(loc), "msg": MESSAGE, "input": None}])


async def refuse_bad_text(request: Request) -> None:
    for name, value in request.path_params.items():
        if isinstance(value, str) and _bad_str(value):
            _refuse(("path", name))
    for name, value in request.query_params.multi_items():
        if _bad_str(name) or _bad_str(value):
            _refuse(("query", _safe(name)))
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return
    ctype = (request.headers.get("content-type") or "").lower()
    if ctype.startswith(_SKIP_TYPES):
        return
    body = await request.body()  # Starlette keeps it, so the route still gets the same body
    if not body:
        return
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return  # not JSON: FastAPI answers it as before
    hit = bad_text(data)
    if hit is not None:
        _refuse(("body",) + hit)
