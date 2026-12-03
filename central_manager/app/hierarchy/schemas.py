from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

MAX_LEVELS = 10  # D6
MAX_FIELDS = 20
MAX_ASSIGN = 500
KEY_PATTERN = r"^[a-z][a-z0-9_]{0,47}$"
# CSV columns of the import/export files; a level or field key may not take them
RESERVED_KEYS = {"lat", "lon", "heading", "camera", "camera_name", "code", "name"}


def _clean(v: str | None) -> str | None:
    if v is None:
        return v
    v = " ".join(v.split())
    if not v:
        raise ValueError("must not be empty")
    return v


def _clean_code(v: str | None) -> str | None:
    return (v.strip() or None) if v is not None else None


# ------------------------------------------------------------------ schema (levels)
class LevelField(BaseModel):
    """One extra field of a level's nodes, e.g. a pole's "junction box"."""

    key: str = Field(pattern=KEY_PATTERN)
    label: str = Field(min_length=1, max_length=64)
    type: Literal["text", "number", "select"] = "text"
    options: list[str] | None = Field(default=None, max_length=100)  # for select
    required: bool = False

    @model_validator(mode="after")
    def _check(self):
        if self.type == "select" and not self.options:
            raise ValueError(f"field '{self.key}': a select needs options")
        if self.key in RESERVED_KEYS or self.key.endswith("_code"):
            raise ValueError(f"field key '{self.key}' is reserved")
        return self


class LevelIn(BaseModel):
    key: str = Field(pattern=KEY_PATTERN, description="Slug, also the CSV column name")
    name: str = Field(min_length=1, max_length=64)
    has_geo: bool = False
    fields: list[LevelField] = Field(default_factory=list, max_length=MAX_FIELDS)

    @field_validator("name")
    @classmethod
    def _name(cls, v):
        return _clean(v)

    @model_validator(mode="after")
    def _check(self):
        keys = [f.key for f in self.fields]
        if len(keys) != len(set(keys)):
            raise ValueError(f"level '{self.key}': field keys must be unique")
        if self.key in RESERVED_KEYS or self.key.endswith("_code"):
            raise ValueError(f"level key '{self.key}' is reserved")
        return self


class SchemaIn(BaseModel):
    """Either `levels`, or `text`: the uploaded YAML / JSON file as it is (`{name?, levels: [...]}`)."""

    levels: list[LevelIn] | None = Field(default=None, max_length=MAX_LEVELS)
    text: str | None = Field(default=None, max_length=200_000)

    @model_validator(mode="after")
    def _one_source(self):
        if (self.levels is None) == (self.text is None):
            raise ValueError("send either levels or text")
        return self


class LevelOut(BaseModel):
    id: int
    key: str
    name: str
    depth: int
    has_geo: bool
    fields: list[LevelField]
    nodes: int  # a level with nodes keeps its key and position (D2)


class SchemaOut(BaseModel):
    levels: list[LevelOut]
    nodes: int
    placed_cameras: int


class SchemaPlan(BaseModel):
    """PUT /hierarchy/schema: what changes (or would, on a dry run) and why a change is refused."""

    applied: bool
    changes: list[str]
    errors: list[str]
    levels: list[LevelIn]


class TemplateOut(BaseModel):
    key: str
    name: str
    description: str | None = None
    levels: list[LevelIn]
    text: str  # the YAML file itself


# ------------------------------------------------------------------ nodes
class LocationCreate(BaseModel):
    """The level follows from the parent: a node under a district is a landmark (one level down)."""

    parent_id: int | None = None
    name: str = Field(min_length=1, max_length=128)
    code: str | None = Field(default=None, max_length=64)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    attrs: dict[str, Any] | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v):
        return _clean(v)

    @field_validator("code")
    @classmethod
    def _code(cls, v):
        return _clean_code(v)


class LocationUpdate(BaseModel):
    """Rename / re-code / geo / attrs, or move with `parent_id` (under another node of the parent's level)."""

    parent_id: int | None = None
    name: str | None = Field(default=None, min_length=1, max_length=128)
    code: str | None = Field(default=None, max_length=64)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    attrs: dict[str, Any] | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v):
        return _clean(v)

    @field_validator("code")
    @classmethod
    def _code(cls, v):
        return _clean_code(v)


class LocationRef(BaseModel):
    id: int
    name: str
    level_key: str


class LocationOut(BaseModel):
    id: int
    level_id: int
    level_key: str
    level_name: str
    parent_id: int | None
    depth: int
    code: str | None
    name: str
    path: str
    path_label: str  # "Kashmir › Anantnag › PP Sangam › P0130"
    lat: float | None
    lon: float | None
    attrs: dict[str, Any] | None
    child_nodes: int
    cameras_direct: int  # placed on this node itself
    cameras_total: int  # this node and everything below it
    is_leaf_level: bool  # no level below: the UI hides "add child"
    created_at: datetime
    updated_at: datetime


class LocationDetail(LocationOut):
    breadcrumb: list[LocationRef]


# ------------------------------------------------------------------ placements
class PlacementIn(BaseModel):
    node_id: int | None = None  # None = on no node (own lat/lon may still be set)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    heading: float | None = Field(default=None, ge=0, lt=360)

    @model_validator(mode="after")
    def _both_or_none(self):
        if (self.lat is None) != (self.lon is None):
            raise ValueError("send lat and lon together")
        return self


class PlacementOut(BaseModel):
    camera_id: int
    node_id: int | None
    path_label: str | None
    lat: float | None
    lon: float | None
    heading: float | None
    effective_lat: float | None  # own point, else the nearest node above with one (D7)
    effective_lon: float | None


class LocationAssignIn(BaseModel):
    camera_ids: list[int] = Field(min_length=1, max_length=MAX_ASSIGN)
    node_id: int | None  # None = take the cameras off the tree


class LocationAssignOut(BaseModel):
    updated: int


class LocationDeleteOut(BaseModel):
    nodes: int
    cameras_moved: int


# ------------------------------------------------------------------ CSV import
class CsvImportIn(BaseModel):
    csv: str = Field(min_length=1, max_length=20_000_000)
    dry_run: bool = True


class CsvImportRowError(BaseModel):
    row: int  # 1-based data row (the header is row 0)
    message: str


class CsvImportOut(BaseModel):
    dry_run: bool
    rows: int
    created: int
    updated: int
    unchanged: int
    errors: list[CsvImportRowError]
