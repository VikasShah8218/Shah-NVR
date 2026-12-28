"""Map view API shapes (docs/ESSI-Service-doc/70_MAP_PLAN.md §3)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class MapLevel(BaseModel):
    id: int
    key: str
    name: str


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


class MapConfig(BaseModel):
    styles: list[MapStyle]
    default_style: str
    bounds: list[float]  # [west, south, east, north]
