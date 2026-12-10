"""Camera location hierarchy API (docs/ESSI-Service-doc/20_HIERARCHY_PLAN.md §6).

The schema (levels) and the tree are readable by every signed-in user; changes need camera management. Node camera
counts follow the caller's camera scope. The cameras under a node come from GET /api/v1/cameras?location_node_id=.
"""

from pathlib import Path

import yaml
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.auth import scope
from app.cameras.models import Camera
from app.hierarchy import csv_io, services
from app.hierarchy.schemas import (
    LocationAssignIn,
    LocationAssignOut,
    LocationDeleteOut,
    CsvImportIn,
    CsvImportOut,
    LocationCreate,
    LocationDetail,
    LocationOut,
    LocationUpdate,
    PlacementIn,
    PlacementOut,
    SchemaIn,
    SchemaOut,
    SchemaPlan,
    TemplateOut,
)
from utilities.pagination import Page, PageParams, paginate

router = APIRouter(tags=["Location hierarchy"])
P = "/api/v1/hierarchy"
TEMPLATES = Path(__file__).parent / "templates"


def _csv(text: str, name: str) -> Response:
    return Response(content=text.encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ------------------------------------------------------------------ schema
@router.get(f"{P}/schema", response_model=SchemaOut, summary="The levels of the location hierarchy")
async def get_schema():
    return await services.schema_out(await scope.camera_q())


@router.put(f"{P}/schema", response_model=SchemaPlan,
            summary="Upload / replace the levels (dry_run=true: only report the changes)")
async def put_schema(body: SchemaIn, dry_run: bool = Query(default=False)):
    plan = await services.apply_schema(services.parse_schema(body), dry_run)
    if plan.errors and not dry_run:
        raise HTTPException(status.HTTP_409_CONFLICT, " ".join(plan.errors))
    return plan


@router.get(f"{P}/templates", response_model=list[TemplateOut], summary="Shipped schema templates")
async def list_templates():
    out = []
    for f in sorted(TEMPLATES.glob("*.yaml")):
        text = f.read_text(encoding="utf-8")
        data = yaml.safe_load(text)
        out.append(TemplateOut(key=f.stem, name=data.get("name", f.stem), description=data.get("description"),
                               levels=services.parse_levels(data), text=text))
    return out


# ------------------------------------------------------------------ nodes
@router.get(f"{P}/nodes", response_model=Page[LocationOut], summary="Children of a location, or the top level (paged)")
async def list_nodes(page: PageParams = Depends(),
                     parent_id: int | None = Query(default=None, description="Omit for the top level")):
    if parent_id is not None:
        await services.get_node(parent_id)
    cameras = await scope.camera_q()
    return await paginate(services.children_query(parent_id), page, lambda rows: services.nodes_out(rows, cameras))


@router.get(f"{P}/nodes/search", response_model=Page[LocationOut],
            summary="Locations whose name contains `q` (or whose code is `q`), on one level or all")
async def search_nodes(page: PageParams = Depends(), q: str | None = Query(default=None, max_length=128),
                       level: str | None = Query(default=None, description="Level key, e.g. district")):
    cameras = await scope.camera_q()
    return await paginate(await services.search_query(q, level), page, lambda rows: services.nodes_out(rows, cameras))


@router.get(f"{P}/nodes/export", summary="Every location as CSV (one column pair per level)")
async def export_nodes():
    return _csv(await csv_io.export_nodes(), "locations.csv")


@router.post(f"{P}/nodes/import", response_model=CsvImportOut,
             summary="Create / update locations from CSV (dry_run defaults to true)")
async def import_nodes(body: CsvImportIn):
    return await csv_io.import_nodes(body.csv, body.dry_run)


@router.post(f"{P}/nodes", response_model=LocationDetail, status_code=status.HTTP_201_CREATED)
async def create_node(body: LocationCreate):
    node = await services.create_node(body.parent_id, body.name, body.code, body.lat, body.lon, body.attrs)
    return await services.node_detail(node)


@router.get(f"{P}/nodes/{{node_id}}", response_model=LocationDetail)
async def get_node(node_id: int):
    return await services.node_detail(await services.get_node(node_id), await scope.camera_q())


@router.patch(f"{P}/nodes/{{node_id}}", response_model=LocationDetail,
              summary="Rename / code / geo / fields, or move (parent_id: another location of the parent's level)")
async def update_node(node_id: int, body: LocationUpdate):
    data = body.model_dump(exclude_unset=True)
    if data.get("name") is None:
        data.pop("name", None)  # name: null = unchanged
    node = await services.update_node(await services.get_node(node_id), data)
    return await services.node_detail(node)


@router.delete(f"{P}/nodes/{{node_id}}", response_model=LocationDeleteOut,
               summary="Delete a location (409 when it has locations below, unless subtree=true). "
                       "Its cameras move up to the parent location; cameras are never deleted.")
async def delete_node(node_id: int, subtree: bool = Query(default=False)):
    nodes, moved = await services.delete_node(await services.get_node(node_id), subtree)
    return LocationDeleteOut(nodes=nodes, cameras_moved=moved)


# ------------------------------------------------------------------ placements
@router.post(f"{P}/placements/assign", response_model=LocationAssignOut,
             summary="Put cameras on a location (node_id null = take them off the tree)")
async def assign(body: LocationAssignIn):
    ids = await scope.visible_camera_ids(body.camera_ids)  # P4: never place cameras the caller cannot see
    return LocationAssignOut(updated=await services.assign(ids, body.node_id))


@router.get(f"{P}/placements/export", summary="Every camera with its location as CSV")
async def export_placements():
    return _csv(await csv_io.export_placements(), "camera_locations.csv")


@router.post(f"{P}/placements/import", response_model=CsvImportOut,
             summary="Place cameras from CSV: camera (id or name) + level columns (dry_run defaults to true)")
async def import_placements(body: CsvImportIn):
    return await csv_io.import_placements(body.csv, body.dry_run)


@router.post(f"{P}/reindex", summary="Rebuild the camera location index (repair tool)")
async def reindex():
    return {"rows": await services.rebuild_index()}


async def _camera_id(camera_id: int) -> int:
    visible = await scope.camera_q()
    qs = Camera.filter(id=camera_id) if visible is None else Camera.filter(visible, id=camera_id)
    if not await qs.exists():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Camera not found")
    return camera_id


@router.get("/api/v1/cameras/{camera_id}/placement", response_model=PlacementOut | None, tags=["Cameras"],
            summary="Where a camera is (null = not placed)")
async def get_placement(camera_id: int):
    return (await services.placements_out([await _camera_id(camera_id)])).get(camera_id)


@router.put("/api/v1/cameras/{camera_id}/placement", response_model=PlacementOut | None, tags=["Cameras"],
            summary="Place a camera: node + optional own lat/lon/heading (all empty = remove)")
async def put_placement(camera_id: int, body: PlacementIn):
    await services.set_placement(await _camera_id(camera_id), body)
    return (await services.placements_out([camera_id])).get(camera_id)
