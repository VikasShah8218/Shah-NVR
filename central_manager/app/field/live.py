"""WHIP offers passed through central (docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md §4.6).

Only the SDP (a few KB) passes here; the video (RTP over UDP / TCP) goes from the phone straight to the node, whose
ICE candidates are in the answer (the node's webrtcAdditionalHosts = its LAN / public address).
A brand-new broadcast's path may reach the node a moment after the create call, so a 404 is retried briefly.
"""

from __future__ import annotations

import asyncio
import logging

import httpx
from fastapi import HTTPException
from fastapi.responses import Response

from app.field import services
from app.field.models import OPEN_STATES, FieldBroadcast, FieldSession

logger = logging.getLogger("central.field.live")

PATH_WAIT_SECONDS = 7.0  # the app gives the fallback WHIP target 10 s
_locations: dict[str, str] = {}  # session id -> the node's WHIP resource URL (trickle PATCH / DELETE)


async def forward_offer(b: FieldBroadcast, session: FieldSession, sdp: bytes) -> Response:
    if not sdp or len(sdp) > 64 * 1024:
        raise HTTPException(400, "An SDP offer is required")
    if b.state not in OPEN_STATES:  # plan 55: an ended live never takes video again (a new session = a new live)
        raise HTTPException(409, "This live has ended; start a new session")
    url = await services.node_whip_url(b)
    token = services.publish_token(b, session)
    headers = {"Content-Type": "application/sdp", "Authorization": f"Bearer {token}"}
    deadline = asyncio.get_running_loop().time() + PATH_WAIT_SECONDS
    async with httpx.AsyncClient(timeout=httpx.Timeout(10, connect=5)) as http:
        while True:
            try:
                r = await http.post(url, content=sdp, headers=headers)
            except httpx.HTTPError as exc:
                raise HTTPException(502, f"The media node did not answer ({type(exc).__name__})") from None
            if r.status_code != 404 or asyncio.get_running_loop().time() > deadline:
                break
            await asyncio.sleep(0.5)
    if r.status_code not in (200, 201):
        logger.warning("Field WHIP for %s refused by the node: HTTP %s", b.public_id, r.status_code)
        raise HTTPException(502 if r.status_code >= 500 else r.status_code, "The media node refused the stream")
    location = r.headers.get("location")
    if location:
        _locations[session.id] = httpx.URL(url).join(location).__str__()
        if len(_locations) > 5000:
            _locations.pop(next(iter(_locations)))
    logger.info("Field WHIP offer for %s (session %s) answered by the node", b.public_id, session.id)
    return Response(content=r.content, status_code=201, media_type="application/sdp",
                    headers={"Location": f"/api/field/v1/sessions/{session.id}/whip"})


async def forward_resource(b: FieldBroadcast, session: FieldSession, method: str, body: bytes,
                           content_type: str | None) -> Response:
    """Trickle ICE (PATCH) / hang-up (DELETE) on the node's WHIP resource."""
    location = _locations.get(session.id)
    if not location:
        raise HTTPException(404, "No WHIP resource for this session")
    headers = {"Authorization": f"Bearer {services.publish_token(b, session)}"}
    if content_type:
        headers["Content-Type"] = content_type
    try:
        async with httpx.AsyncClient(timeout=10) as http:
            r = await http.request(method, location, content=body or None, headers=headers)
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"The media node did not answer ({type(exc).__name__})") from None
    if method == "DELETE":
        _locations.pop(session.id, None)
    return Response(content=r.content, status_code=r.status_code,
                    media_type=r.headers.get("content-type") or None)
