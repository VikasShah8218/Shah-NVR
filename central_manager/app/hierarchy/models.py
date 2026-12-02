"""Camera location hierarchy (docs/ESSI-Service-doc/20_HIERARCHY_PLAN.md).

The levels are data, not tables: a deployment defines its own levels (ESSI: region › district › landmark › pole,
a campus: building › floor › room › wall) and fills a tree of nodes. A node at tree depth d always belongs to the
level of depth d. Cameras are placed on a node through `CameraPlacement`, never through a column on `Camera`, so
the camera does not depend on the tree. `CameraNodeIndex` holds every camera's ancestors flat (one row per level)
so "cameras under node X" is one indexed lookup at any depth.
"""

from tortoise import fields
from tortoise.models import Model

DEFAULT_HIERARCHY = "location"


class HierarchyLevel(Model):
    id = fields.IntField(primary_key=True)
    hierarchy = fields.CharField(max_length=32, default=DEFAULT_HIERARCHY)  # one active today; room for more (D1)
    key = fields.CharField(max_length=48)  # slug, e.g. "district"; also the CSV column name
    name = fields.CharField(max_length=64)  # shown in the UI, e.g. "District"
    depth = fields.IntField()  # 0 = top
    has_geo = fields.BooleanField(default=False)  # nodes of this level carry lat/lon
    # Extra fields of this level's nodes: [{key, label, type: text|number|select, options?, required?}]
    field_defs = fields.JSONField(null=True)
    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "hierarchy_levels"
        unique_together = (("hierarchy", "key"), ("hierarchy", "depth"))
        ordering = ["depth"]


class HierarchyNode(Model):
    id = fields.IntField(primary_key=True)
    level: fields.ForeignKeyRelation[HierarchyLevel] = fields.ForeignKeyField(
        "models.HierarchyLevel", related_name="nodes", on_delete=fields.RESTRICT
    )
    parent: fields.ForeignKeyNullableRelation["HierarchyNode"] = fields.ForeignKeyField(
        "models.HierarchyNode", related_name="children", null=True, on_delete=fields.RESTRICT
    )
    code = fields.CharField(max_length=64, null=True)  # e.g. "AN", "P0134"; unique among siblings when set
    name = fields.CharField(max_length=128)
    name_lc = fields.CharField(max_length=128)  # lowercase copy for search (no functional index: SQLite tests)
    path = fields.CharField(max_length=255, default="")  # "/3/17/42/" ids from the top, ending with this node
    depth = fields.IntField(default=0)
    lat = fields.FloatField(null=True)
    lon = fields.FloatField(null=True)
    attrs = fields.JSONField(null=True)  # values of level.field_defs
    sort_order = fields.IntField(default=0)
    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)

    children: fields.ReverseRelation["HierarchyNode"]

    class Meta:
        table = "hierarchy_nodes"
        indexes = (("parent_id", "name_lc"), ("level_id", "name_lc"))
        ordering = ["id"]


class CameraPlacement(Model):
    """Where a camera is. Deleting the camera deletes this row; deleting a node moves the camera up (D3)."""

    id = fields.IntField(primary_key=True)
    camera = fields.OneToOneField("models.Camera", related_name="placement", on_delete=fields.CASCADE)
    node: fields.ForeignKeyNullableRelation[HierarchyNode] = fields.ForeignKeyField(
        "models.HierarchyNode", related_name="placements", null=True, on_delete=fields.SET_NULL
    )
    lat = fields.FloatField(null=True)  # the camera's own point; overrides the node's (D7)
    lon = fields.FloatField(null=True)
    heading = fields.FloatField(null=True)  # degrees, 0 = north
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "camera_placements"


class CameraNodeIndex(Model):
    """A camera's node and all its ancestors, one row per level. Written only by app/hierarchy/services.py."""

    id = fields.IntField(primary_key=True)
    camera = fields.ForeignKeyField("models.Camera", related_name="node_index", on_delete=fields.CASCADE)
    level = fields.ForeignKeyField("models.HierarchyLevel", related_name="camera_index", on_delete=fields.CASCADE)
    node = fields.ForeignKeyField("models.HierarchyNode", related_name="camera_index", on_delete=fields.CASCADE)

    class Meta:
        table = "camera_node_index"
        unique_together = (("camera_id", "level_id"),)
        indexes = (("node_id", "camera_id"),)


def path_ids(path: str) -> list[int]:
    return [int(p) for p in path.strip("/").split("/") if p]
