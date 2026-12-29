"""Map view API (docs/MAP_PLAN.md §3). Licence feature MAP (Large tier, D6)."""

import hashlib
import json

import httpx
from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.encoders import jsonable_encoder

from app.map import services
from datetime import datetime

from app.map.schemas import MapActivity, MapConfig, MapFeatures, MapPlaces, MapThumbs, MapThumbsIn
from app.places import services as places
from settings.settings import settings

router = APIRouter(prefix="/api/v1/map", tags=["Map"])


@router.get("/config", response_model=MapConfig, summary="Map styles and the starting area")
async def map_config():
    styles = settings.MAP_STYLES
    keys = [s["key"] for s in styles]
    default = settings.MAP_DEFAULT_STYLE if settings.MAP_DEFAULT_STYLE in keys else (keys[0] if keys else "")
    return MapConfig(styles=styles, default_style=default, bounds=settings.MAP_DEFAULT_BOUNDS,
                     terrain_url=settings.MAP_TERRAIN_URL, terrain_exaggeration=settings.MAP_TERRAIN_EXAGGERATION,
                     places=await places.count(),
                     places_online=bool(settings.MAP_GEOCODER_ENABLED and settings.MAP_GEOCODER_URL),
                     boundaries={"version": b["version"], "states": b["states"]} if (b := services.boundaries()) else None)


@router.get("/places", response_model=MapPlaces, summary="Search places (towns, villages, landmarks) to fly to")
async def map_places(q: str = Query(min_length=2, max_length=100),
                     near: str | None = Query(None, description="lat,lon of the map centre: nearer places first"),
                     limit: int = Query(10, ge=1, le=25),
                     online: bool = Query(False, description="ask the online lookup (only when switched on)")):
    if online:
        if not (settings.MAP_GEOCODER_ENABLED and settings.MAP_GEOCODER_URL):
            raise HTTPException(409, "The online place lookup is switched off (MAP_GEOCODER_ENABLED)")
        try:
            return MapPlaces(items=await places.search_online(q, limit))
        except (httpx.HTTPError, ValueError) as exc:
            raise HTTPException(502, f"The online place lookup did not answer: {type(exc).__name__}") from exc
    point = None
    if near:
        try:
            lat, lon = (float(v) for v in near.split(","))
            point = (lat, lon) if -90 <= lat <= 90 and -180 <= lon <= 180 else None
        except ValueError:
            point = None
    return MapPlaces(items=await places.search(q, point, limit))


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


@router.get("/boundaries", summary="India state outlines (GeoJSON) from the official boundary file",
            responses={200: {"content": {"application/json": {}}}, 304: {}, 404: {"description": "Not installed"}})
async def map_boundaries(request: Request):
    """One GeoJSON FeatureCollection: `layer` = outline | state_line | state_label (+ `name`). Built by
    tools/build_boundaries.py; cached by the browser for a day, ETag = file version."""
    b = services.boundaries()
    if b is None:
        raise HTTPException(404, "State outlines are not installed (tools/build_boundaries.py)")
    etag = f'"{b["version"]}"'
    headers = {"ETag": etag, "Cache-Control": "private, max-age=86400", "Vary": "Accept-Encoding"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    if "gzip" in request.headers.get("accept-encoding", ""):
        return Response(b["gz"], media_type="application/json", headers={**headers, "Content-Encoding": "gzip"})
    return Response(b["body"], media_type="application/json", headers=headers)


@router.get("/activity", response_model=MapActivity, summary="Camera states and new events since the last call")
async def map_activity(since: datetime | None = Query(None, description="`cursor` of the previous answer")):
    """Polled every few seconds by an open map: which visible cameras are offline / disabled (the rest are online),
    which changed state since `since` (with the time), and camera events that started since then (EVENTS licence)."""
    return await services.activity(since)


@router.post("/thumbnails", response_model=MapThumbs, summary="Where each camera's newest recorded picture is")
async def map_thumbnails(body: MapThumbsIn):
    return MapThumbs(**await services.thumbnails(body.camera_ids))
