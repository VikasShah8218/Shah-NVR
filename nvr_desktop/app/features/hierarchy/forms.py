"""Pure helpers of the location hierarchy forms (docs/ESSI-Service-doc/21_HIERARCHY_DESKTOP_PLAN.md). No Qt here.

`level` is a schema level as QML gets it ({key, name, has_geo, fields: [{key, label, type, options, required}]});
`form` is what the dialog collected (strings, as typed).
"""

from __future__ import annotations


def _num(text) -> float | None:
    text = str(text if text is not None else "").strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _filled(text) -> bool:
    return str(text if text is not None else "").strip() != ""


def validate_geo(lat, lon) -> list[str]:
    """The lat / lon pair: both or neither, numbers, in range."""
    if _filled(lat) != _filled(lon):
        return ["Enter latitude and longitude together."]
    if not _filled(lat):
        return []
    la, lo = _num(lat), _num(lon)
    if la is None or lo is None or not -90 <= la <= 90 or not -180 <= lo <= 180:
        return ["Latitude must be -90..90 and longitude -180..180."]
    return []


def validate_location(level: dict, form: dict) -> list[str]:
    errors = []
    if not _filled(form.get("name")):
        errors.append("Name is required.")
    if level.get("has_geo"):
        errors += validate_geo(form.get("lat"), form.get("lon"))
    attrs = form.get("attrs") or {}
    for f in level.get("fields") or []:
        value = attrs.get(f["key"])
        if f.get("required") and not _filled(value):
            errors.append(f'{f["label"]} is required.')
        elif f.get("type") == "number" and _filled(value) and _num(value) is None:
            errors.append(f'{f["label"]} must be a number.')
        elif f.get("type") == "select" and _filled(value) and str(value) not in (f.get("options") or []):
            errors.append(f'{f["label"]} must be one of {", ".join(f.get("options") or [])}.')
    return errors


def location_body(level: dict, form: dict, parent_id: int | None = None, creating: bool = True) -> dict:
    """The POST / PATCH body: name, code (empty = none), lat / lon when the level has a point, attrs by field type
    (empty values dropped, numbers as numbers)."""
    body: dict = {"name": " ".join(str(form.get("name") or "").split()), "code": str(form.get("code") or "").strip() or None}
    if creating:
        body["parent_id"] = parent_id
    if level.get("has_geo"):
        body["lat"], body["lon"] = _num(form.get("lat")), _num(form.get("lon"))
    types = {f["key"]: f.get("type", "text") for f in level.get("fields") or []}
    attrs = {}
    for key, value in (form.get("attrs") or {}).items():
        if key not in types or not _filled(value):
            continue
        attrs[key] = _num(value) if types[key] == "number" else str(value).strip()
    body["attrs"] = attrs
    return body


def validate_placement(lat, lon, heading) -> list[str]:
    errors = [f"Location: {e[0].lower()}{e[1:]}" for e in validate_geo(lat, lon)]
    if _filled(heading):
        h = _num(heading)
        if h is None or not 0 <= h < 360:
            errors.append("Location: heading must be 0..359 degrees.")
    return errors


def placement_body(node_id: int, lat, lon, heading) -> dict:
    """PUT /cameras/{id}/placement body from the camera form (node id 0 = no location)."""
    return {"node_id": int(node_id) if node_id and int(node_id) > 0 else None, "lat": _num(lat), "lon": _num(lon),
            "heading": _num(heading)}


def placement_changed(original: dict | None, body: dict) -> bool:
    """Send the placement only when the form changed it (a camera with no placement = all empty)."""
    before = {k: (original or {}).get(k) for k in ("node_id", "lat", "lon", "heading")}
    return before != {k: body.get(k) for k in ("node_id", "lat", "lon", "heading")}
