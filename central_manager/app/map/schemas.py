"""Map view API shapes (docs/MAP_PLAN.md §3)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class MapLevel(BaseModel):
    id: int
    key: str
    name: str
    depth: int
    has_geo: bool  # geo levels are map layers; the others are filters (MAP_M2_PLAN.md §1.1)


class MapPlace(BaseModel):
    """A non-geo location above the caller's poles / cameras (ESSI: region, district, landmark), for the filter."""
    id: int
    level_id: int
    name: str
    code: str | None
    parent_id: int | None


class MapNode(BaseModel):
    """A location whose level has geo (ESSI: a pole)."""
    id: int
    level_id: int
    name: str
    code: str | None
    lat: float
    lon: float
    path: str  # "Jammu / Kathua / C9 / P0375"
    ancestors: list[int]  # ids from the top, without this node
    cameras: int  # cameras placed on this node that the caller may see


class MapCamera(BaseModel):
    id: int
    name: str
    lat: float
    lon: float
    heading: float | None
    source: Literal["own", "node"]  # own point of the placement, or the point of the node it is placed on
    node_id: int | None
    ancestors: list[int]  # the node and all its ancestors, from the top
    state: Literal["online", "offline", "disabled"]


class MapFeatures(BaseModel):
    levels: list[MapLevel]
    places: list[MapPlace]
    nodes: list[MapNode]
    cameras: list[MapCamera]
    unplaced: int  # cameras the caller may see that have no point (D4)
    bad_points: int  # of those: a point outside the earth or at 0,0
    generated_at: datetime


class MapStyle(BaseModel):
    key: str
    name: str
    kind: Literal["vector", "raster"]
    url: str  # vector: a MapLibre style URL; raster: an XYZ tile template
    labels_url: str | None = None  # raster: a vector style whose label layers are drawn on top
    attribution: str = ""


class MapBoundariesInfo(BaseModel):
    version: str  # changes with the file: the web refetches
    states: int


class MapConfig(BaseModel):
    styles: list[MapStyle]
    default_style: str
    bounds: list[float]  # [west, south, east, north]
    terrain_url: str = ""  # raster-dem tiles (terrarium encoding); empty = no 3D
    terrain_exaggeration: float = 1.3
    places: int = 0  # offline place-search entries installed (0 = not imported)
    places_online: bool = False  # the online lookup is switched on
    boundaries: MapBoundariesInfo | None = None  # India state outlines installed (None = not installed)


class MapGeoPlace(BaseModel):
    """A place-search hit (docs/MAP_M2D_PLAN.md §1.2)."""

    id: str  # GeoNames id, or "osm:..." from the online lookup
    name: str
    kind: str  # GeoNames feature code (offline) or the lookup's type
    kind_label: str  # "Village / town", "Police post", "District" ...
    sub: str  # "Anantnag, Jammu and Kashmir"
    lat: float
    lon: float
    source: Literal["offline", "online"]


class MapPlaces(BaseModel):
    items: list[MapGeoPlace]


class MapThumbsIn(BaseModel):
    camera_ids: list[int] = Field(min_length=1, max_length=50)


class MapThumb(BaseModel):
    """Where the camera's newest recorded picture is: the browser asks that node for the preview frame."""
    segment_id: str
    node_id: int
    node_url: str  # the node's API on the LAN
    node_public_url: str | None  # its public mapping, when the node has one (the browser picks, like playback)
    profile: str
    at_ms: int  # offset inside the chunk
    at: datetime  # wall-clock time of the picture


class MapThumbs(BaseModel):
    items: dict[str, MapThumb | None]  # camera id -> picture, or null (nothing recorded / not visible)


# ---------------------------------------------------------------- live status + events (docs/MAP_M2B_PLAN.md §2.1)
class MapStates(BaseModel):
    offline: list[int] = []
    disabled: list[int] = []  # every other visible camera is online


class MapStateChange(BaseModel):
    id: int
    state: Literal["online", "offline", "disabled"]
    since: datetime | None  # when its stream status last changed (None = not known, e.g. never reported)


class MapEvent(BaseModel):
    id: int
    camera_id: int
    type: str
    label: str | None
    start: datetime


class MapActivity(BaseModel):
    cursor: datetime  # send back as `since` on the next call
    states: MapStates
    changed: list[MapStateChange]  # no `since`: every camera that is not online; else the cameras changed since then
    events: list[MapEvent]  # started since `since` (none on the first call, none without the EVENTS licence)
