"""Map view API (docs/MAP_PLAN.md §3). Licence feature MAP (Large tier, D6)."""

import hashlib
import json

from fastapi import APIRouter, Request, Response
from fastapi.encoders import jsonable_encoder

from app.map import services
from app.map.schemas import MapConfig, MapFeatures, MapThumbs, MapThumbsIn
from settings.settings import settings

router = APIRouter(prefix="/api/v1/map", tags=["Map"])


@router.get("/config", response_model=MapConfig, summary="Map styles and the starting area")
async def map_config():
    styles = settings.MAP_STYLES
    keys = [s["key"] for s in styles]
    default = settings.MAP_DEFAULT_STYLE if settings.MAP_DEFAULT_STYLE in keys else (keys[0] if keys else "")
    return MapConfig(styles=styles, default_style=default, bounds=settings.MAP_DEFAULT_BOUNDS,
                     terrain_url=settings.MAP_TERRAIN_URL, terrain_exaggeration=settings.MAP_TERRAIN_EXAGGERATION)


@router.get("/features", response_model=MapFeatures, summary="Geo locations and placed cameras (caller's scope)")
async def map_features(request: Request):
    data = jsonable_encoder(MapFeatures(**await services.features()))
    # the ETag ignores the timestamp, so an unchanged map answers 304 on the next poll
    stable = {k: v for k, v in data.items() if k != "generated_at"}
    body = json.dumps(stable, separators=(",", ":"), sort_keys=True).encode()
    etag = '"' + hashlib.sha1(body).hexdigest()[:20] + '"'
    headers = {"ETag": etag, "Cache-Control": "no-cache"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return Response(json.dumps(data, separators=(",", ":")).encode(), media_type="application/json",
                    headers=headers)


@router.post("/thumbnails", response_model=MapThumbs, summary="Where each camera's newest recorded picture is")
async def map_thumbnails(body: MapThumbsIn):
    return MapThumbs(**await services.thumbnails(body.camera_ids))
