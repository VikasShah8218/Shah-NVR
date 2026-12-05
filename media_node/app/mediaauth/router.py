"""MediaMTX auth hook (authMethod: http; 40_EXTERNAL_STREAM_API_PLAN.md §6.1). Only MediaMTX on this PC may call it."""

import logging

from fastapi import APIRouter, HTTPException, Request, Response

from app.mediaauth.service import is_loopback, mtx_decision, state

router = APIRouter(prefix="/internal/mtx", tags=["Internal: MediaMTX auth"], include_in_schema=False)
logger = logging.getLogger("node.mediaauth")


@router.post("/auth")
async def mtx_auth(request: Request):
    if not is_loopback(request.client.host if request.client else None):
        raise HTTPException(404)
    try:
        body = await request.json()
    except ValueError:
        body = {}
    ok, reason = mtx_decision(body if isinstance(body, dict) else {})
    if not ok:
        state.denials += 1
        logger.info("MediaMTX %s %s %s from %s refused: %s", body.get("protocol"), body.get("action"),
                    body.get("path"), body.get("ip"), reason)
        return Response(status_code=401)
    return Response(status_code=200)
