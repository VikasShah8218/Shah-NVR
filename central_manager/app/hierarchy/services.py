"""Camera location hierarchy (docs/ESSI-Service-doc/20_HIERARCHY_PLAN.md): schema rules (D2), the node tree with
path upkeep, camera placement and the flat `CameraNodeIndex` that makes every location filter one indexed lookup."""

from collections.abc import Iterable, Sequence
from typing import Any

import yaml
from fastapi import HTTPException, status
from pydantic import TypeAdapter, ValidationError
from tortoise.expressions import Q, Subquery
from tortoise.functions import Count
from tortoise.transactions import in_transaction

from app.cameras.models import Camera
from app.hierarchy.models import (
    DEFAULT_HIERARCHY,
    CameraNodeIndex,
    CameraPlacement,
    HierarchyLevel,
    HierarchyNode,
    path_ids,
)
from app.hierarchy.schemas import (
    MAX_LEVELS,
    LevelField,
    LevelIn,
    LevelOut,
    LocationDetail,
    LocationOut,
    LocationRef,
    PlacementIn,
    PlacementOut,
    SchemaIn,
    SchemaOut,
    SchemaPlan,
)

SEPARATOR = " › "
BATCH = 1000
UNPROCESSABLE = status.HTTP_422_UNPROCESSABLE_CONTENT


def _err(code: int, message: str) -> HTTPException:
    return HTTPException(code, message)


# ================================================================== schema (levels)
async def get_levels() -> list[HierarchyLevel]:
    return await HierarchyLevel.filter(hierarchy=DEFAULT_HIERARCHY).order_by("depth")


def level_fields(level: HierarchyLevel) -> list[LevelField]:
    return [LevelField(**f) for f in (level.field_defs or [])]


def parse_levels(raw: Any) -> list[LevelIn]:
    """Levels from a parsed YAML / JSON document: `{levels: [...]}` or the bare list."""
    raw = raw.get("levels") if isinstance(raw, dict) else raw
    if not isinstance(raw, list):
        raise _err(UNPROCESSABLE, "The file needs a 'levels' list")
    if len(raw) > MAX_LEVELS:
        raise _err(UNPROCESSABLE, f"At most {MAX_LEVELS} levels")
    try:
        return TypeAdapter(list[LevelIn]).validate_python(raw)
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        raise _err(UNPROCESSABLE, f"levels.{where}: {first['msg']}") from e


def parse_schema(body: SchemaIn) -> list[LevelIn]:
    if body.levels is not None:
        return body.levels
    try:
        data = yaml.safe_load(body.text or "")
    except yaml.YAMLError as e:
        raise _err(UNPROCESSABLE, f"Not a valid YAML / JSON file: {e}") from e
    return parse_levels(data)


async def _node_counts_by_level() -> dict[int, int]:
    return dict(await HierarchyNode.all().annotate(n=Count("id")).group_by("level_id").values_list("level_id", "n"))


async def plan_schema(new: list[LevelIn]) -> tuple[list[str], list[str]]:
    """(changes, errors). D2: a level that has nodes keeps its key and position; anything else may change."""
    errors: list[str] = []
    if not new:
        errors.append("At least one level is needed")
    keys = [lv.key for lv in new]
    if len(keys) != len(set(keys)):
        errors.append("Level keys must be unique")
    for lv in new:
        clash = sorted(f.key for f in lv.fields if f.key in set(keys))
        if clash:
            errors.append(f"Level '{lv.key}': field keys {', '.join(clash)} are also level keys")
    old = await get_levels()
    counts = await _node_counts_by_level()
    changes: list[str] = []
    for i in range(max(len(old), len(new))):
        o = old[i] if i < len(old) else None
        n = new[i] if i < len(new) else None
        used = counts.get(o.id, 0) if o else 0
        if o is not None and used and (n is None or n.key != o.key):
            errors.append(f"Level '{o.name}' has {used} locations: it must stay at position {i + 1} with key "
                          f"'{o.key}'. Restructure through CSV export / import instead.")
        elif o is None and n is not None:
            changes.append(f"Add level {i + 1}: {n.name} ({n.key})")
        elif n is None and o is not None:
            changes.append(f"Remove level {i + 1}: {o.name} ({o.key})")
        elif o is not None and n is not None and o.key != n.key:
            changes.append(f"Replace level {i + 1}: {o.name} ({o.key}) with {n.name} ({n.key})")
        elif o is not None and n is not None:
            if o.name != n.name:
                changes.append(f"Rename level {i + 1}: {o.name} -> {n.name}")
            if o.has_geo != n.has_geo:
                changes.append(f"Level {n.name}: geo point {'on' if n.has_geo else 'off'}"
                               + (" (locations keep their saved points)" if used and not n.has_geo else ""))
            if [f.model_dump() for f in level_fields(o)] != [f.model_dump() for f in n.fields]:
                changes.append(f"Level {n.name}: fields changed"
                               + (" (new required fields apply on the next edit of a location)" if used else ""))
    return changes, errors


async def apply_schema(new: list[LevelIn], dry_run: bool) -> SchemaPlan:
    async with in_transaction():
        changes, errors = await plan_schema(new)
        if errors or dry_run:
            return SchemaPlan(applied=False, changes=changes, errors=errors, levels=new)
        keep: dict[int, HierarchyLevel] = {}
        for lv in await get_levels():
            if lv.depth < len(new) and new[lv.depth].key == lv.key:
                keep[lv.depth] = lv
            else:
                await lv.delete()  # has no nodes (plan_schema refused otherwise)
        for depth, n in enumerate(new):
            data = {"name": n.name, "has_geo": n.has_geo, "field_defs": [f.model_dump() for f in n.fields]}
            if depth in keep:
                await keep[depth].update_from_dict(data).save()
            else:
                await HierarchyLevel.create(hierarchy=DEFAULT_HIERARCHY, key=n.key, depth=depth, **data)
    return SchemaPlan(applied=True, changes=changes, errors=[], levels=new)


async def schema_out(scope_cameras: Q | None = None) -> SchemaOut:
    levels = await get_levels()
    counts = await _node_counts_by_level()
    placed = _scoped(CameraPlacement.filter(node_id__isnull=False), scope_cameras)
    return SchemaOut(
        levels=[LevelOut(id=lv.id, key=lv.key, name=lv.name, depth=lv.depth, has_geo=lv.has_geo,
                         fields=level_fields(lv), nodes=counts.get(lv.id, 0)) for lv in levels],
        nodes=sum(counts.values()),
        placed_cameras=await placed.count(),
    )


# ================================================================== nodes
async def get_node(node_id: int) -> HierarchyNode:
    node = await HierarchyNode.get_or_none(id=node_id)
    if node is None:
        raise _err(status.HTTP_404_NOT_FOUND, "Location not found")
    return node


async def level_at(depth: int) -> HierarchyLevel:
    level = await HierarchyLevel.get_or_none(hierarchy=DEFAULT_HIERARCHY, depth=depth)
    if level is None:
        if depth == 0:
            raise _err(status.HTTP_409_CONFLICT, "Define the location hierarchy (its levels) first")
        raise _err(UNPROCESSABLE, "There is no level below this one")
    return level


def check_attrs(level: HierarchyLevel, attrs: dict[str, Any] | None) -> dict[str, Any] | None:
    """Node attrs against the level's fields: known keys, types, select options, required ones. Empty = dropped."""
    defs = {f.key: f for f in level_fields(level)}
    out: dict[str, Any] = {}
    for key, value in (attrs or {}).items():
        f = defs.get(key)
        if f is None:
            raise _err(UNPROCESSABLE, f"{level.name} has no field '{key}'")
        if value is None or value == "":
            continue
        if f.type == "number":
            try:
                value = float(value)
            except (TypeError, ValueError):
                raise _err(UNPROCESSABLE, f"{f.label} must be a number") from None
        else:
            value = str(value).strip()
            if f.type == "select" and value not in (f.options or []):
                raise _err(UNPROCESSABLE, f"{f.label} must be one of {', '.join(f.options or [])}")
        out[key] = value
    missing = [f.label for f in defs.values() if f.required and f.key not in out]
    if missing:
        raise _err(UNPROCESSABLE, f"Required: {', '.join(missing)}")
    return out or None


def check_geo(level: HierarchyLevel, lat: float | None, lon: float | None) -> None:
    if (lat is None) != (lon is None):
        raise _err(UNPROCESSABLE, "Send lat and lon together")
    if lat is not None and not level.has_geo:
        raise _err(UNPROCESSABLE, f"{level.name} has no geo point")
    if lat is not None and not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise _err(UNPROCESSABLE, "lat must be -90..90 and lon -180..180")


def children_of(parent_id: int | None):
    return HierarchyNode.filter(parent_id__isnull=True) if parent_id is None else HierarchyNode.filter(
        parent_id=parent_id)


async def check_unique(parent_id: int | None, name: str, code: str | None, exclude_id: int | None = None) -> None:
    """Names (case-insensitive) and codes are unique among siblings. Checked in code: NULL parents defeat an index."""
    qs = children_of(parent_id)
    if exclude_id is not None:
        qs = qs.exclude(id=exclude_id)
    if await qs.filter(name_lc=name.lower()).exists():
        raise _err(status.HTTP_409_CONFLICT, f"'{name}' already exists here")
    if code and await qs.filter(code__iexact=code).exists():
        raise _err(status.HTTP_409_CONFLICT, f"Code '{code}' is already used here")


def own_path(parent: HierarchyNode | None, node_id: int) -> str:
    return f"{parent.path if parent else '/'}{node_id}/"


async def insert_node(parent: HierarchyNode | None, level: HierarchyLevel, name: str, code: str | None,
                      lat: float | None, lon: float | None, attrs: dict | None) -> HierarchyNode:
    """Write a node whose input is already checked (the caller holds the transaction)."""
    node = await HierarchyNode.create(level_id=level.id, parent_id=parent.id if parent else None, name=name,
                                      name_lc=name.lower(), code=code, depth=level.depth, lat=lat, lon=lon,
                                      attrs=attrs)
    node.path = own_path(parent, node.id)
    await node.save(update_fields=["path"])
    return node


async def create_node(parent_id: int | None, name: str, code: str | None = None, lat: float | None = None,
                      lon: float | None = None, attrs: dict | None = None) -> HierarchyNode:
    async with in_transaction():
        parent = await get_node(parent_id) if parent_id is not None else None
        level = await level_at(parent.depth + 1 if parent else 0)
        check_geo(level, lat, lon)
        attrs = check_attrs(level, attrs)
        await check_unique(parent_id, name, code)
        return await insert_node(parent, level, name, code, lat, lon, attrs)


async def update_node(node: HierarchyNode, data: dict) -> HierarchyNode:
    async with in_transaction():
        level = await HierarchyLevel.get(id=node.level_id)
        moving = "parent_id" in data and data["parent_id"] != node.parent_id
        target = data["parent_id"] if moving else node.parent_id
        name = data.get("name") or node.name
        code = data["code"] if "code" in data else node.code
        if moving or "name" in data or "code" in data:
            await check_unique(target, name, code, exclude_id=node.id)
        if "lat" in data or "lon" in data:
            check_geo(level, data.get("lat"), data.get("lon"))
            node.lat, node.lon = data.get("lat"), data.get("lon")
        if "attrs" in data:
            node.attrs = check_attrs(level, data["attrs"])
        if moving:
            await _move(node, target)
        node.name, node.name_lc, node.code = name, name.lower(), code
        await node.save()
    return node


async def _move(node: HierarchyNode, parent_id: int | None) -> None:
    """Re-parent within the same level (a pole moves to another landmark; it never becomes a landmark)."""
    parent = await get_node(parent_id) if parent_id is not None else None
    if parent is None or parent.depth != node.depth - 1:
        raise _err(UNPROCESSABLE, "A location can only move under another location of its parent's level")
    if parent.path.startswith(node.path):
        raise _err(status.HTTP_409_CONFLICT, "A location cannot move under itself")
    subtree = await HierarchyNode.filter(path__startswith=node.path).exclude(id=node.id)
    old_path, new_path = node.path, own_path(parent, node.id)
    for n in subtree:
        n.path = new_path + n.path[len(old_path):]
    if subtree:
        await HierarchyNode.bulk_update(subtree, fields=["path"])
    node.parent_id, node.path = parent_id, new_path
    await node.save(update_fields=["parent_id", "path"])
    moved = await CameraPlacement.filter(node_id__in=[node.id, *[n.id for n in subtree]]).values_list(
        "camera_id", flat=True)
    await rebuild_index(moved)


async def delete_node(node: HierarchyNode, subtree: bool) -> tuple[int, int]:
    """Delete a node (with `subtree`: everything below it too). Its cameras move up to the node's parent (D3); the
    cameras themselves are never touched. Returns (nodes deleted, cameras moved)."""
    async with in_transaction():
        nodes = await HierarchyNode.filter(path__startswith=node.path)
        if len(nodes) > 1 and not subtree:
            raise _err(status.HTTP_409_CONFLICT,
                       f"'{node.name}' has {len(nodes) - 1} locations below it. Delete them too, or move them first.")
        ids = [n.id for n in nodes]
        cameras = await CameraPlacement.filter(node_id__in=ids).values_list("camera_id", flat=True)
        if cameras:
            await CameraPlacement.filter(node_id__in=ids).update(node_id=node.parent_id)
            if node.parent_id is None:  # off the tree with no own point: nothing left to keep
                await CameraPlacement.filter(camera_id__in=cameras, node_id__isnull=True, lat__isnull=True,
                                             heading__isnull=True).delete()
        await CameraNodeIndex.filter(node_id__in=ids).delete()
        for depth in sorted({n.depth for n in nodes}, reverse=True):  # children first: the parent FK is RESTRICT
            await HierarchyNode.filter(id__in=[n.id for n in nodes if n.depth == depth]).delete()
        await rebuild_index(cameras)
    return len(nodes), len(cameras)


async def search_query(q: str | None, level_key: str | None):
    qs = HierarchyNode.all()
    if level_key:
        level = await HierarchyLevel.get_or_none(hierarchy=DEFAULT_HIERARCHY, key=level_key)
        if level is None:
            raise _err(status.HTTP_404_NOT_FOUND, f"No level '{level_key}'")
        qs = qs.filter(level_id=level.id)
    if q and q.strip():
        term = q.strip()
        # 1-2 characters: prefix match (a trigram index needs 3+); longer: contains (trigram index, migration 21)
        name = Q(name_lc__startswith=term.lower()) if len(term) < 3 else Q(name_lc__contains=term.lower())
        qs = qs.filter(name | Q(code__iexact=term))
    return qs.order_by("depth", "name_lc", "id")


def children_query(parent_id: int | None):
    return children_of(parent_id).order_by("sort_order", "name_lc", "id")


# ================================================================== labels / output
async def ancestry(paths: Iterable[str]) -> dict[int, HierarchyNode]:
    needed = {i for p in paths for i in path_ids(p)}
    return {n.id: n for n in await HierarchyNode.filter(id__in=needed)} if needed else {}


def label(path: str, nodes: dict[int, HierarchyNode]) -> str:
    return SEPARATOR.join(nodes[i].name if i in nodes else "?" for i in path_ids(path))


async def node_labels(node_ids: Iterable[int | None]) -> dict[int, str]:
    """{node id: "Kashmir › Anantnag › PP Sangam"} for a page of rows: 2 small queries."""
    ids = {i for i in node_ids if i is not None}
    if not ids:
        return {}
    paths = dict(await HierarchyNode.filter(id__in=ids).values_list("id", "path"))
    nodes = await ancestry(paths.values())
    return {i: label(p, nodes) for i, p in paths.items()}


def _scoped(qs, scope_cameras: Q | None):
    return qs if scope_cameras is None else qs.filter(camera_id__in=Subquery(Camera.filter(scope_cameras).values("id")))


async def nodes_out(nodes: Sequence[HierarchyNode], scope_cameras: Q | None = None) -> list[LocationOut]:
    """A page of nodes with labels and counts in a fixed number of queries (not per node)."""
    if not nodes:
        return []
    ids = [n.id for n in nodes]
    levels = {lv.id: lv for lv in await get_levels()}
    deepest = max((lv.depth for lv in levels.values()), default=0)
    children = dict(await HierarchyNode.filter(parent_id__in=ids).annotate(n=Count("id")).group_by("parent_id")
                    .values_list("parent_id", "n"))
    total = dict(await _scoped(CameraNodeIndex.filter(node_id__in=ids), scope_cameras).annotate(n=Count("id"))
                 .group_by("node_id").values_list("node_id", "n"))
    direct = dict(await _scoped(CameraPlacement.filter(node_id__in=ids), scope_cameras).annotate(n=Count("id"))
                  .group_by("node_id").values_list("node_id", "n"))
    up = await ancestry(n.path for n in nodes)
    out = []
    for n in nodes:
        lv = levels.get(n.level_id)
        out.append(LocationOut(
            id=n.id, level_id=n.level_id, level_key=lv.key if lv else "?", level_name=lv.name if lv else "?",
            parent_id=n.parent_id, depth=n.depth, code=n.code, name=n.name, path=n.path,
            path_label=label(n.path, up), lat=n.lat, lon=n.lon, attrs=n.attrs,
            child_nodes=children.get(n.id, 0), cameras_direct=direct.get(n.id, 0), cameras_total=total.get(n.id, 0),
            is_leaf_level=n.depth >= deepest, created_at=n.created_at, updated_at=n.updated_at,
        ))
    return out


async def node_detail(node: HierarchyNode, scope_cameras: Q | None = None) -> LocationDetail:
    (out,) = await nodes_out([node], scope_cameras)
    up = path_ids(node.path)[:-1]
    rows = {n.id: n for n in await HierarchyNode.filter(id__in=up)} if up else {}
    keys = {lv.id: lv.key for lv in await get_levels()}
    return LocationDetail(**out.model_dump(), breadcrumb=[
        LocationRef(id=i, name=rows[i].name, level_key=keys.get(rows[i].level_id, "?")) for i in up if i in rows])


# ================================================================== flat index
async def rebuild_index(camera_ids: Iterable[int] | None = None) -> int:
    """Rewrite `CameraNodeIndex` for these cameras (None = every camera); returns the rows written.
    Whatever changes the tree or a placement calls this in the same transaction."""
    if camera_ids is None:
        await CameraNodeIndex.all().delete()
        placements = await CameraPlacement.filter(node_id__isnull=False).values_list("camera_id", "node_id")
    else:
        ids = list(set(camera_ids))
        if not ids:
            return 0
        await CameraNodeIndex.filter(camera_id__in=ids).delete()
        placements = await CameraPlacement.filter(camera_id__in=ids, node_id__isnull=False).values_list(
            "camera_id", "node_id")
    if not placements:
        return 0
    paths = dict(await HierarchyNode.filter(id__in={n for _, n in placements}).values_list("id", "path"))
    chain = {i for p in paths.values() for i in path_ids(p)}
    level_of = dict(await HierarchyNode.filter(id__in=chain).values_list("id", "level_id"))
    rows = [CameraNodeIndex(camera_id=cam, level_id=level_of[i], node_id=i)
            for cam, node_id in placements for i in path_ids(paths.get(node_id, "")) if i in level_of]
    for start in range(0, len(rows), BATCH):
        await CameraNodeIndex.bulk_create(rows[start:start + BATCH])
    return len(rows)


# ================================================================== placements
async def location_scope(location_node_id: int | None, unplaced: bool, direct: bool = False) -> Q | None:
    """Camera-list filter: under a node (any level, everything below it; `direct`: on the node itself), or on
    no node at all."""
    if unplaced:
        return ~Q(id__in=Subquery(CameraPlacement.filter(node_id__isnull=False).values("camera_id")))
    if location_node_id is None:
        return None
    await get_node(location_node_id)
    if direct:
        return Q(id__in=Subquery(CameraPlacement.filter(node_id=location_node_id).values("camera_id")))
    return Q(id__in=Subquery(CameraNodeIndex.filter(node_id=location_node_id).values("camera_id")))


async def set_placement(camera_id: int, body: PlacementIn) -> None:
    async with in_transaction():
        if body.node_id is not None:
            await get_node(body.node_id)
        row = await CameraPlacement.get_or_none(camera_id=camera_id)
        if body.node_id is None and body.lat is None and body.heading is None:
            if row is not None:
                await row.delete()
        elif row is None:
            await CameraPlacement.create(camera_id=camera_id, **body.model_dump())
        else:
            await row.update_from_dict(body.model_dump()).save()
        await rebuild_index([camera_id])


async def assign(camera_ids: list[int], node_id: int | None) -> int:
    """Put cameras on a node (or take them off the tree); their own lat/lon/heading stay."""
    async with in_transaction():
        if node_id is not None:
            await get_node(node_id)
        ids = await Camera.filter(id__in=list(set(camera_ids))).values_list("id", flat=True)
        existing = set(await CameraPlacement.filter(camera_id__in=ids).values_list("camera_id", flat=True))
        if existing:
            await CameraPlacement.filter(camera_id__in=list(existing)).update(node_id=node_id)
        if node_id is not None:
            new = [CameraPlacement(camera_id=i, node_id=node_id) for i in ids if i not in existing]
            if new:
                await CameraPlacement.bulk_create(new)
        await rebuild_index(ids)
    return len(ids)


async def placements_out(camera_ids: Iterable[int]) -> dict[int, PlacementOut]:
    """{camera id: placement} with the path label and the effective point (D7), for a page of cameras."""
    rows = await CameraPlacement.filter(camera_id__in=list(camera_ids))
    if not rows:
        return {}
    paths = dict(await HierarchyNode.filter(id__in={r.node_id for r in rows if r.node_id}).values_list("id", "path"))
    nodes = await ancestry(paths.values())
    out = {}
    for r in rows:
        path = paths.get(r.node_id, "") if r.node_id else ""
        lat, lon = r.lat, r.lon
        if lat is None:
            for i in reversed(path_ids(path)):
                n = nodes.get(i)
                if n is not None and n.lat is not None:
                    lat, lon = n.lat, n.lon
                    break
        out[r.camera_id] = PlacementOut(camera_id=r.camera_id, node_id=r.node_id,
                                        path_label=label(path, nodes) if path else None, lat=r.lat, lon=r.lon,
                                        heading=r.heading, effective_lat=lat, effective_lon=lon)
    return out
