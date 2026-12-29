"""Build the map's India state outlines from a boundary file (docs/MAP_M2D_PLAN.md §2).

    py tools/build_boundaries.py <states.shp | .geojson | .zip> [--name-field ST_NM] [--states 36]
                                 [--out central_manager/data/map] [--detail 500]

The input must show India as per the Government of India map: the whole of Jammu & Kashmir and Ladakh
(Gilgit, Skardu, Muzaffarabad, Aksai Chin) inside India. The build FAILS otherwise, so a wrong border never reaches
the map. Use the official Survey of India state boundary.

Steps (mapshaper, run through npx, keeps shared borders shared so neighbours never show gaps or double lines):
  1. reproject to WGS84 (when the input says its projection), keep one `name` field;
  2. simplify (Visvalingam, `--detail` metres, every state kept);
  3. national outline (dissolve), internal state borders once (innerlines), one label point per state;
  4. checks (below), then write `india_boundaries.json` (+ `.meta.json`). Central serves it at the boundaries endpoint.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

MAPSHAPER = "mapshaper@0.8.38"
NAME_FIELDS = ("ST_NM", "STATE", "STATE_NAME", "State_Name", "st_nm", "NAME_1", "state", "State", "NAME", "name", "Name")

# (name, lat, lon): must be inside the national outline (the Government of India map)
MUST_BE_IN = [
    ("Srinagar", 34.083, 74.797),
    ("Leh", 34.152, 77.577),
    ("Gilgit", 35.920, 74.308),
    ("Skardu", 35.297, 75.633),
    ("Muzaffarabad", 34.370, 73.471),
    ("Siachen", 35.420, 77.100),
    ("Aksai Chin", 35.250, 79.300),
]
# must be outside: a world / South Asia file is not an India file
MUST_BE_OUT = [
    ("Islamabad", 33.693, 73.064),
    ("Lahore", 31.549, 74.344),
    ("Kathmandu", 27.717, 85.324),
    ("Dhaka", 23.810, 90.413),
]


class BuildError(Exception):
    pass


# ---------------------------------------------------------------- geometry checks (pure: tests/test_boundaries.py)
def _rings(geom: dict) -> list[list[list[list[float]]]]:
    """Polygons of a Polygon / MultiPolygon as [outer, hole, ...] ring lists."""
    if geom["type"] == "Polygon":
        return [geom["coordinates"]]
    if geom["type"] == "MultiPolygon":
        return geom["coordinates"]
    return []


def _in_ring(lon: float, lat: float, ring: list[list[float]]) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def contains(geoms: list[dict], lat: float, lon: float) -> bool:
    for g in geoms:
        for poly in _rings(g):
            if poly and _in_ring(lon, lat, poly[0]) and not any(_in_ring(lon, lat, h) for h in poly[1:]):
                return True
    return False


def _coords(geom: dict):
    def walk(c):
        if c and isinstance(c[0], (int, float)):
            yield c
        else:
            for x in c:
                yield from walk(x)
    yield from walk(geom.get("coordinates") or [])


def check(states: dict, outline: dict, expect_states: int) -> list[str]:
    """Every reason the build must stop (empty list = good)."""
    errors = []
    feats = [f for f in states.get("features", []) if f.get("geometry")]
    names = [str((f.get("properties") or {}).get("state") or "").strip() for f in feats]
    if len(feats) != expect_states:
        errors.append(f"{len(feats)} states / UTs, expected {expect_states} (use --states N if that is right)")
    if any(not n for n in names):
        errors.append("a state has no name (choose the field with --name-field)")
    dup = sorted({n for n in names if n and names.count(n) > 1})
    if dup:
        errors.append(f"names used twice: {', '.join(dup)}")
    geoms = [f["geometry"] for f in outline.get("features", []) if f.get("geometry")]
    for g in [f["geometry"] for f in feats] + geoms:
        for lon, lat, *_ in _coords(g):
            if not (60 <= lon <= 100 and 5 <= lat <= 40):
                errors.append(f"a point at {lat:.3f}, {lon:.3f} is outside India's area: wrong projection?")
                break
        else:
            continue
        break
    for name, lat, lon in MUST_BE_IN:
        if not contains(geoms, lat, lon):
            errors.append(f"{name} ({lat}, {lon}) is not inside the outline: not the Government of India map")
    for name, lat, lon in MUST_BE_OUT:
        if contains(geoms, lat, lon):
            errors.append(f"{name} ({lat}, {lon}) is inside the outline: not an India boundary file")
    return errors


def assemble(outline: dict, lines: dict, labels: dict, states: dict) -> dict:
    """One FeatureCollection; `layer` = outline | state_line | state_label."""
    out = []
    for f in outline.get("features", []):
        if f.get("geometry"):
            out.append({"type": "Feature", "properties": {"layer": "outline"}, "geometry": f["geometry"]})
    for f in lines.get("features", []):
        if f.get("geometry"):
            out.append({"type": "Feature", "properties": {"layer": "state_line"}, "geometry": f["geometry"]})
    for f in labels.get("features", []):
        name = str((f.get("properties") or {}).get("state") or "").strip()
        if f.get("geometry") and name:
            out.append({"type": "Feature", "properties": {"layer": "state_label", "name": name}, "geometry": f["geometry"]})
    return {"type": "FeatureCollection", "states": len(states.get("features", [])), "features": out}


# ---------------------------------------------------------------- mapshaper
def _npx() -> str:
    exe = shutil.which("npx") or shutil.which("npx.cmd")
    if not exe:
        raise BuildError("npx (Node.js) is needed to run mapshaper")
    return exe


def _ms(*args: str) -> None:
    cmd = [_npx(), "--yes", MAPSHAPER, *args]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise BuildError(f"mapshaper failed: {(r.stderr or r.stdout).strip()[-800:]}")


def _input(path: Path, work: Path) -> Path:
    if path.suffix.lower() != ".zip":
        return path
    with zipfile.ZipFile(path) as z:
        for member in z.namelist():  # no paths outside the work folder
            target = (work / "in" / member).resolve()
            if not str(target).startswith(str((work / "in").resolve())):
                raise BuildError(f"bad path in the zip: {member}")
        z.extractall(work / "in")
    found = sorted((work / "in").rglob("*.shp")) or sorted((work / "in").rglob("*.geojson")) + sorted((work / "in").rglob("*.json"))
    if not found:
        raise BuildError("no .shp / .geojson in the zip")
    return found[0]


def _fields(src: Path, work: Path) -> list[str]:
    probe = work / "probe.json"
    _ms("-i", str(src), "-filter", "this.id === 0", "-o", str(probe), "format=geojson")
    feats = json.loads(probe.read_text(encoding="utf-8")).get("features", [])
    return list((feats[0].get("properties") or {}).keys()) if feats else []


def build(src: Path, out_dir: Path, name_field: str | None, expect_states: int, detail_m: int) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        src = _input(src, work)
        fields = _fields(src, work)
        field = name_field or next((f for f in NAME_FIELDS if f in fields), None)
        if not field or field not in fields:
            raise BuildError(f"no state name field found; fields are: {', '.join(fields)} (use --name-field)")
        if any(ch in field for ch in "'\"|&<>^%"):  # npx is a .cmd on Windows: cmd.exe would mangle these
            raise BuildError(f"unsupported characters in the field name {field!r}: rename the field first")
        has_prj = src.suffix.lower() == ".shp" and src.with_suffix(".prj").exists()
        states_p = work / "states.json"
        _ms("-i", str(src), *(["-proj", "wgs84"] if has_prj else []),
            "-each", f"state = (d['{field}'] == null ? '' : String(d['{field}'])).trim()", "-filter-fields", "state",
            "-dissolve", "state",  # one feature per state, even when the file has parts ("name" is a mapshaper keyword)
            "-simplify", "visvalingam", "weighted", f"interval={detail_m}", "keep-shapes",
            "-clean", "-o", str(states_p), "format=geojson", "geojson-type=FeatureCollection", "precision=0.00001")
        lines_p, outline_p, labels_p = work / "lines.json", work / "outline.json", work / "labels.json"
        _ms("-i", str(states_p), "-innerlines", "-o", str(lines_p), "format=geojson", "geojson-type=FeatureCollection")
        _ms("-i", str(states_p), "-dissolve", "-o", str(outline_p), "format=geojson", "geojson-type=FeatureCollection")
        _ms("-i", str(states_p), "-points", "inner", "-o", str(labels_p), "format=geojson", "geojson-type=FeatureCollection")
        load = lambda p: json.loads(p.read_text(encoding="utf-8"))  # noqa: E731
        states, outline = load(states_p), load(outline_p)
        errors = check(states, outline, expect_states)
        if errors:
            raise BuildError("the boundary file failed the checks:\n  - " + "\n  - ".join(errors))
        data = assemble(outline, load(lines_p), load(labels_p), states)
    body = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()
    version = hashlib.sha1(body).hexdigest()[:12]
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "india_boundaries.json").write_bytes(body)
    meta = {"version": version, "states": data["states"], "bytes": len(body), "source": src.name,
            "name_field": field, "detail_m": detail_m, "built_at": datetime.now(timezone.utc).isoformat()}
    (out_dir / "india_boundaries.meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", type=Path)
    ap.add_argument("--name-field", help="attribute with the state name (default: guessed)")
    ap.add_argument("--states", type=int, default=36, help="number of states + UTs expected (default 36)")
    ap.add_argument("--detail", type=int, default=500, help="simplification in metres (default 500)")
    ap.add_argument("--out", type=Path, default=Path(__file__).resolve().parents[1] / "central_manager" / "data" / "map")
    a = ap.parse_args()
    if not a.input.exists():
        print(f"not found: {a.input}", file=sys.stderr)
        return 2
    try:
        meta = build(a.input, a.out, a.name_field, a.states, a.detail)
    except BuildError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print(f"ok: {meta['states']} states, {meta['bytes'] / 1024:.0f} KB, version {meta['version']} -> {a.out}")
    print("restart is not needed: central picks the new file up on the next request")
    return 0


if __name__ == "__main__":
    sys.exit(main())
