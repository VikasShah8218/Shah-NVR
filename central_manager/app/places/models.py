"""Offline place list for the map's place search (docs/MAP_M2D_PLAN.md §1), imported from GeoNames
(tools/import_geonames.py). Read-only for the app; a re-import replaces it."""
from tortoise import fields
from tortoise.models import Model


class GeoPlace(Model):
    id = fields.IntField(primary_key=True)  # the GeoNames id
    name = fields.CharField(max_length=200)
    kind = fields.CharField(max_length=10)  # GeoNames feature code: PPL, PPLA2, ADM2, PSTP, PK ...
    kind_class = fields.CharField(max_length=1)  # P populated, A area, S spot, T terrain, H water, L land
    state = fields.CharField(max_length=100, default="")
    district = fields.CharField(max_length=100, default="")
    lat = fields.FloatField()
    lon = fields.FloatField()
    population = fields.BigIntField(default=0)

    class Meta:
        table = "geo_places"


class GeoPlaceName(Model):
    """Every searchable spelling of a place, lower-case ASCII: its name, alternate names and the later words of a
    multi-word name ("chowk" for "Lal Chowk"). One indexed prefix search covers all of them."""

    id = fields.IntField(primary_key=True)
    place: fields.ForeignKeyRelation[GeoPlace] = fields.ForeignKeyField(
        "models.GeoPlace", related_name="names", on_delete=fields.CASCADE, db_constraint=False)
    search = fields.CharField(max_length=200)
    rank = fields.SmallIntField()  # 0 the name, 1 an alternate name, 2 a later word
    population = fields.BigIntField(default=0)  # copied from the place: big places first without a join

    class Meta:
        table = "geo_place_names"
