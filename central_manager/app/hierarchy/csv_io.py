"""CSV import / export of the location tree and of camera placements (20_HIERARCHY_PLAN.md §5).

Nodes file: one column per level key (the name) plus optional `<key>_code`, then `lat`, `lon` and the deepest
level's field keys. Each row is a chain from the top level down; missing nodes are created, existing ones matched
by code (else by name, case-insensitive). Placements file: `camera` (id or exact name), the level columns down to
where the camera sits, optional `lat`, `lon`, `heading`. A dry run does the whole import in a transaction and
rolls it back, so its report is exactly what a real run would do.
"""

import csv
import io
from dataclasses import dataclass, field

from fastapi import HTTPException, status
from tortoise.transactions import in_transaction

from app.cameras.models import Camera
from app.hierarchy import services as s
from app.hierarchy.models import CameraPlacement, HierarchyLevel, HierarchyNode, path_ids
from app.hierarchy.schemas import CsvImportOut, CsvImportRowError

MAX_ROWS = 50_000
MAX_ERRORS = 200


class _DryRun(Exception):
    pass


@dataclass
class _Report:
    rows: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    errors: list[CsvImportRowError] = field(default_factory=list)

    def error(self, row: int, message: str) -> None:
        if len(self.errors) < MAX_ERRORS:
            self.errors.append(CsvImportRowError(row=row, message=message))

    def out(self, dry_run: bool) -> CsvImportOut:
        return CsvImportOut(dry_run=dry_run, rows=self.rows, created=self.created, updated=self.updated,
                         unchanged=self.unchanged, errors=self.errors)


def _rows(text: str) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.reader(io.StringIO(text.lstrip("﻿")))
    try:
        header = [h.strip().lower() for h in next(reader)]
    except StopIteration:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The file is empty") from None
    rows = [{h: (v or "").strip() for h, v in zip(header, line)} for line in reader]
    if len(rows) > MAX_ROWS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"At most {MAX_ROWS} rows per file")
    return header, rows


def _float(row: dict[str, str], key: str) -> float | None:
    raw = row.get(key, "")
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{key} '{raw}' is not a number") from None


def _chain(levels: list[HierarchyLevel], row: dict[str, str]) -> list[tuple[HierarchyLevel, str, str | None]]:
    """[(level, name, code)] from the top down to the deepest filled level; a gap is an error."""
    chain, ended = [], False
    for lv in levels:
        name, code = row.get(lv.key, ""), row.get(f"{lv.key}_code", "") or None
        if not name and not code:
            ended = True
            continue
        if ended:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                                f"'{lv.key}' is filled but a level above it is empty")
        chain.append((lv, " ".join((name or code or "").split())[:128], code[:64] if code else None))
    return chain


class _Tree:
    """Children per parent, loaded once per parent: an import touches each parent's children list once."""

    def __init__(self):
        self.kids: dict[int | None, list[HierarchyNode]] = {}

    async def children(self, parent_id: int | None) -> list[HierarchyNode]:
        if parent_id not in self.kids:
            self.kids[parent_id] = list(await s.children_of(parent_id))
        return self.kids[parent_id]

    def add(self, node: HierarchyNode) -> None:
        if node.parent_id in self.kids:  # not loaded yet: the lazy load will see it
            self.kids[node.parent_id].append(node)

    async def find(self, parent_id: int | None, name: str, code: str | None) -> HierarchyNode | None:
        kids = await self.children(parent_id)
        if code:
            hit = next((k for k in kids if k.code and k.code.lower() == code.lower()), None)
            if hit is not None:
                return hit
        hit = next((k for k in kids if k.name_lc == name.lower()), None)
        if hit is not None and code and hit.code:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"'{name}' already exists here with code '{hit.code}', not '{code}'")
        return hit


async def _need_levels() -> list[HierarchyLevel]:
    levels = await s.get_levels()
    if not levels:
        raise HTTPException(status.HTTP_409_CONFLICT, "Define the location hierarchy (its levels) first")
    return levels


def _check_header(header: list[str], levels: list[HierarchyLevel]) -> None:
    if not any(lv.key in header or f"{lv.key}_code" in header for lv in levels):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"No level column found; expected some of: {', '.join(lv.key for lv in levels)}")


async def _run(dry_run: bool, work) -> CsvImportOut:
    report = _Report()
    try:
        async with in_transaction():
            await work(report)
            if dry_run:
                raise _DryRun
    except _DryRun:
        pass
    return report.out(dry_run)


# ================================================================== nodes
async def import_nodes(text: str, dry_run: bool) -> CsvImportOut:
    levels = await _need_levels()
    header, rows = _rows(text)
    _check_header(header, levels)

    async def work(report: _Report) -> None:
        tree = _Tree()
        for n, row in enumerate(rows, 1):
            if not any(row.values()):
                continue
            report.rows += 1
            try:
                state = await _import_node_row(tree, levels, row)
            except HTTPException as e:
                report.error(n, str(e.detail))
                continue
            setattr(report, state, getattr(report, state) + 1)

    return await _run(dry_run, work)


async def _import_node_row(tree: _Tree, levels: list[HierarchyLevel], row: dict[str, str]) -> str:
    chain = _chain(levels, row)
    if not chain:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "No location in this row")
    leaf = chain[-1][0]
    lat, lon = _float(row, "lat"), _float(row, "lon")
    if lat is not None or lon is not None:
        s.check_geo(leaf, lat, lon)
    given = {f.key: row[f.key] for f in s.level_fields(leaf) if row.get(f.key)}

    # 1. resolve without writing, so a bad row changes nothing
    plan, parent_id = [], None
    for lv, name, code in chain:
        node = None if parent_id == -1 else await tree.find(parent_id, name, code)
        plan.append((lv, name, code, node))
        if node is None:
            parent_id = -1  # everything below a new node is new
        else:
            parent_id = node.id
    leaf_node = plan[-1][3]
    attrs = s.check_attrs(leaf, {**((leaf_node.attrs or {}) if leaf_node else {}), **given})
    for lv, name, code, node in plan:  # a rename by code must not take a sibling's name
        if node is not None and code and node.code and name.lower() != node.name_lc:
            kids = await tree.children(node.parent_id)
            if any(k.name_lc == name.lower() and k.id != node.id for k in kids):
                raise HTTPException(status.HTTP_409_CONFLICT, f"'{name}' already exists next to '{node.name}'")

    # 2. write
    state, parent = "unchanged", None
    for i, (lv, name, code, node) in enumerate(plan):
        is_leaf = i == len(plan) - 1
        if node is None:
            node = await s.insert_node(parent, lv, name, code, lat if is_leaf else None, lon if is_leaf else None,
                                       attrs if is_leaf else None)
            tree.add(node)
            state = "created"
        else:
            changed = []
            if name.lower() != node.name_lc or name != node.name:
                node.name, node.name_lc = name, name.lower()
                changed += ["name", "name_lc"]
            if code and not node.code:
                node.code = code
                changed.append("code")
            if is_leaf and lat is not None and (node.lat, node.lon) != (lat, lon):
                node.lat, node.lon = lat, lon
                changed += ["lat", "lon"]
            if is_leaf and given and node.attrs != attrs:
                node.attrs = attrs
                changed.append("attrs")
            if changed:
                await node.save(update_fields=[*changed, "updated_at"])
                if state == "unchanged":
                    state = "updated"
        parent = node
    return state


async def export_nodes() -> str:
    levels = await s.get_levels()
    nodes = {n.id: n for n in await HierarchyNode.all()}
    field_keys: list[str] = []
    for lv in levels:
        field_keys += [f.key for f in s.level_fields(lv) if f.key not in field_keys]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow([c for lv in levels for c in (lv.key, f"{lv.key}_code")] + ["lat", "lon"] + field_keys)

    def chain(n: HierarchyNode) -> list[HierarchyNode]:
        return [nodes[i] for i in path_ids(n.path) if i in nodes]

    for n in sorted(nodes.values(), key=lambda n: [c.name_lc for c in chain(n)]):
        cols = []
        for i, _lv in enumerate(levels):
            c = chain(n)[i] if i < len(chain(n)) else None
            cols += [c.name, c.code or ""] if c else ["", ""]
        w.writerow(cols + ["" if n.lat is None else n.lat, "" if n.lon is None else n.lon]
                   + [(n.attrs or {}).get(k, "") for k in field_keys])
    return buf.getvalue()


# ================================================================== placements
async def import_placements(text: str, dry_run: bool) -> CsvImportOut:
    levels = await _need_levels()
    header, rows = _rows(text)
    if "camera" not in header:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The file needs a 'camera' column (id or name)")

    async def work(report: _Report) -> None:
        by_name: dict[str, list[int]] = {}
        for cid, name in await Camera.all().values_list("id", "name"):
            by_name.setdefault(name.strip().lower(), []).append(cid)
        ids = {i for v in by_name.values() for i in v}
        current = {p.camera_id: p for p in await CameraPlacement.all()}
        tree, seen, touched = _Tree(), set(), []
        for n, row in enumerate(rows, 1):
            if not any(row.values()):
                continue
            report.rows += 1
            try:
                cid = _camera(row["camera"] if "camera" in row else "", by_name, ids)
                if cid in seen:
                    raise HTTPException(status.HTTP_409_CONFLICT, "This camera is already in an earlier row")
                seen.add(cid)
                node_id = None
                for lv, name, code in _chain(levels, row):
                    node = await tree.find(node_id, name, code)
                    if node is None:
                        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{lv.name} '{name}' not found here")
                    node_id = node.id
                lat, lon, heading = _float(row, "lat"), _float(row, "lon"), _float(row, "heading")
                if (lat is None) != (lon is None):
                    raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Send lat and lon together")
                if heading is not None and not 0 <= heading < 360:
                    raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "heading must be 0..359")
            except HTTPException as e:
                report.error(n, str(e.detail))
                continue
            want = (node_id, lat, lon, heading)
            row_now = current.get(cid)
            have = (row_now.node_id, row_now.lat, row_now.lon, row_now.heading) if row_now else (None,) * 4
            if want == have:
                report.unchanged += 1
                continue
            touched.append(cid)
            if row_now is None:
                await CameraPlacement.create(camera_id=cid, node_id=node_id, lat=lat, lon=lon, heading=heading)
                report.created += 1
            elif want == (None,) * 4:
                await row_now.delete()
                report.updated += 1
            else:
                await row_now.update_from_dict(dict(node_id=node_id, lat=lat, lon=lon, heading=heading)).save()
                report.updated += 1
        await s.rebuild_index(touched)

    return await _run(dry_run, work)


def _camera(raw: str, by_name: dict[str, list[int]], ids: set[int]) -> int:
    if not raw:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "camera is empty")
    if raw.isdigit() and int(raw) in ids:
        return int(raw)
    hits = by_name.get(raw.lower(), [])
    if len(hits) > 1:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{len(hits)} cameras are named '{raw}'; use the camera id")
    if not hits:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No camera '{raw}'")
    return hits[0]


async def export_placements() -> str:
    """Every camera, placed or not, so the file can be filled in and imported back."""
    levels = await s.get_levels()
    placements = {p.camera_id: p for p in await CameraPlacement.all()}
    nodes = {n.id: n for n in await HierarchyNode.all()}
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["camera", "camera_name"] + [c for lv in levels for c in (lv.key, f"{lv.key}_code")]
               + ["lat", "lon", "heading"])
    for cid, name in await Camera.all().order_by("name", "id").values_list("id", "name"):
        p = placements.get(cid)
        chain = [nodes[i] for i in path_ids(nodes[p.node_id].path)] if p and p.node_id in nodes else []
        cols = []
        for i in range(len(levels)):
            cols += [chain[i].name, chain[i].code or ""] if i < len(chain) else ["", ""]
        num = lambda v: "" if v is None else v  # noqa: E731
        w.writerow([cid, name] + cols + ([num(p.lat), num(p.lon), num(p.heading)] if p else ["", "", ""]))
    return buf.getvalue()
