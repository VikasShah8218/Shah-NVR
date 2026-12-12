"""Admin side of the external API (40_EXTERNAL_STREAM_API_PLAN.md §9): API clients, duplicate camera names, and the
media token our own apps add to node URLs they build themselves (§7)."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, HTTPException, Query, status
from tortoise.functions import Count, Lower
from tortoise.transactions import in_transaction

from app.audit.models import AuditEvent
from app.auth.principal import current
from app.cameras.models import Camera
from app.extapi import keys, media
from app.extapi.models import ApiClient, ApiClientScope
from app.extapi.schemas import (
    ApiClientEventOptions,
    ApiClientFieldOptions,
    ApiClientIn,
    ApiClientKeyOut,
    ApiClientOut,
    ApiClientScopeItem,
    ApiClientUpdate,
    ApiClientUsageRow,
    DuplicateNameOut,
    MediaTokenOut,
)
from app.groups.models import CameraGroup
from app.hierarchy.models import HierarchyNode
from settings.settings import settings
from utilities.common import utcnow

router = APIRouter(prefix="/api/v1/api-clients", tags=["API clients"])
names_router = APIRouter(prefix="/api/v1/camera-names", tags=["Cameras"])
media_router = APIRouter(prefix="/api/v1/media", tags=["Media"])


async def _get(client_id: int) -> ApiClient:
    client = await ApiClient.get_or_none(id=client_id, deleted_at=None)
    if client is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "API client not found")
    return client


async def _labels(items: list[tuple[str, int]]) -> dict[tuple[str, int], str]:
    out: dict[tuple[str, int], str] = {}
    by_kind: dict[str, list[int]] = {}
    for kind, ref in items:
        by_kind.setdefault(kind, []).append(ref)
    if by_kind.get("group"):
        for gid, name in await CameraGroup.filter(id__in=by_kind["group"]).values_list("id", "name"):
            out[("group", gid)] = name
    if by_kind.get("location"):
        for nid, name, code in await HierarchyNode.filter(id__in=by_kind["location"]).values_list("id", "name", "code"):
            out[("location", nid)] = f"{name} ({code})" if code else name
    if by_kind.get("camera"):
        for cid, name in await Camera.filter(id__in=by_kind["camera"]).values_list("id", "name"):
            out[("camera", cid)] = name
    return out


async def _out(clients: list[ApiClient]) -> list[ApiClientOut]:
    ids = [c.id for c in clients]
    rows = await ApiClientScope.filter(client_id__in=ids).order_by("kind", "ref_id").values_list(
        "client_id", "kind", "ref_id") if ids else []
    labels = await _labels([(k, r) for _, k, r in rows])
    scopes: dict[int, list[ApiClientScopeItem]] = {i: [] for i in ids}
    for cid, kind, ref in rows:
        scopes[cid].append(ApiClientScopeItem(kind=kind, ref_id=ref, label=labels.get((kind, ref))))
    return [ApiClientOut(
        id=c.id, name=c.name, description=c.description, key_prefix=c.key_prefix, enabled=c.enabled,
        expires_at=c.expires_at, all_cameras=c.all_cameras, scopes=scopes[c.id], protocols=c.protocols or [],
        allowed_ips=c.allowed_ips or [], link_ttl_seconds=c.link_ttl_seconds, access=c.access,
        max_streams=c.max_streams, capabilities=c.capabilities or ["view"],
        field_options=ApiClientFieldOptions(**(c.field_options or {})),
        event_options=ApiClientEventOptions(**(c.event_options or {})), links_not_before=c.links_not_before, last_used_at=c.last_used_at,
        last_ip=c.last_ip, request_count=c.request_count, created_by=c.created_by, created_at=c.created_at,
        updated_at=c.updated_at) for c in clients]


async def _check_name(name: str, own_id: int | None = None) -> None:
    clash = ApiClient.filter(name__iexact=name, deleted_at=None)
    if own_id is not None:
        clash = clash.exclude(id=own_id)
    if await clash.exists():
        raise HTTPException(status.HTTP_409_CONFLICT, f"An API client named {name!r} already exists")


async def _set_scopes(client: ApiClient, items: list[ApiClientScopeItem]) -> None:
    unique = {(i.kind, i.ref_id) for i in items}
    for kind, model in (("group", CameraGroup), ("location", HierarchyNode), ("camera", Camera)):
        wanted = {r for k, r in unique if k == kind}
        if wanted:
            found = set(await model.filter(id__in=wanted).values_list("id", flat=True))
            if missing := sorted(wanted - found):
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Unknown {kind} id(s): {missing[:20]}")
    await ApiClientScope.filter(client_id=client.id).delete()
    if unique:
        await ApiClientScope.bulk_create([ApiClientScope(client_id=client.id, kind=k, ref_id=r) for k, r in unique])


def _networks(values: list[str]) -> list[str]:
    try:
        return keys.check_networks(values)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


@router.get("", response_model=list[ApiClientOut], summary="API clients of the external stream API")
async def list_clients():
    return await _out(await ApiClient.filter(deleted_at=None).order_by("name"))


@router.post("", response_model=ApiClientKeyOut, status_code=status.HTTP_201_CREATED,
             summary="Create an API client (the response holds its key: shown only this once)")
async def create_client(body: ApiClientIn):
    await _check_name(body.name)
    key, prefix, key_hash = keys.new_key()
    async with in_transaction():
        client = await ApiClient.create(
            name=body.name, description=body.description, key_prefix=prefix, key_hash=key_hash, enabled=body.enabled,
            expires_at=body.expires_at, all_cameras=body.all_cameras, protocols=body.protocols,
            allowed_ips=_networks(body.allowed_ips), link_ttl_seconds=body.link_ttl_seconds, access=body.access,
            max_streams=body.max_streams, capabilities=body.capabilities,
            field_options=body.field_options.model_dump(),
            event_options=body.event_options.model_dump(), created_by=current().username[:128])
        await _set_scopes(client, [] if body.all_cameras else body.scopes)
    return ApiClientKeyOut(client=(await _out([client]))[0], api_key=key)


@router.get("/{client_id}", response_model=ApiClientOut)
async def get_client(client_id: int):
    return (await _out([await _get(client_id)]))[0]


@router.patch("/{client_id}", response_model=ApiClientOut)
async def update_client(client_id: int, body: ApiClientUpdate):
    client = await _get(client_id)
    data = body.model_dump(exclude_unset=True)
    scopes = data.pop("scopes", None)
    if "name" in data:
        data["name"] = data["name"].strip()
        await _check_name(data["name"], client.id)
    if "allowed_ips" in data:
        data["allowed_ips"] = _networks(data["allowed_ips"] or [])
    for field in ("enabled", "all_cameras", "protocols", "link_ttl_seconds", "access", "capabilities", "field_options",
                  "event_options"):
        if field in data and data[field] is None:
            data.pop(field)  # not nullable: null = leave unchanged
    async with in_transaction():
        if data:
            await client.update_from_dict(data).save()
        if client.all_cameras:
            await ApiClientScope.filter(client_id=client.id).delete()
        elif scopes is not None:
            await _set_scopes(client, [ApiClientScopeItem(**s) for s in scopes])
    return (await _out([client]))[0]


@router.post("/{client_id}/rotate", response_model=ApiClientKeyOut,
             summary="New key (shown once); the old key stops at once. Issued links keep working until they expire")
async def rotate_key(client_id: int):
    client = await _get(client_id)
    key, prefix, key_hash = keys.new_key()
    client.key_prefix, client.key_hash = prefix, key_hash
    await client.save(update_fields=["key_prefix", "key_hash", "updated_at"])
    return ApiClientKeyOut(client=(await _out([client]))[0], api_key=key)


@router.post("/{client_id}/revoke-links", response_model=ApiClientOut,
             summary="Every link issued to this client so far stops working for new viewers (nodes: within ~5 s)")
async def revoke_links(client_id: int):
    client = await _get(client_id)
    client.links_not_before = utcnow() + timedelta(seconds=1)  # tokens carry whole seconds
    await client.save(update_fields=["links_not_before", "updated_at"])
    return (await _out([client]))[0]


@router.delete("/{client_id}", status_code=status.HTTP_204_NO_CONTENT,
               summary="Delete: the key stops at once, issued links are refused by the nodes")
async def delete_client(client_id: int):
    client = await _get(client_id)
    # Kept as a disabled row for a while, so the nodes keep refusing its unexpired links (services.TOMBSTONE).
    client.deleted_at, client.enabled = utcnow(), False
    client.name = f"{client.name[:40]}#deleted-{client.id}"
    client.key_prefix = f"x{client.id}"[:16]
    await client.save()
    await ApiClientScope.filter(client_id=client.id).delete()


@router.get("/{client_id}/usage", response_model=list[ApiClientUsageRow], summary="Recent requests of this client")
async def client_usage(client_id: int, limit: int = Query(200, ge=1, le=1000)):
    client = await _get(client_id)
    rows = await AuditEvent.filter(auth_source="api", user_id=str(client.id)).order_by("-at", "-id").limit(limit)
    return [ApiClientUsageRow(at=r.at, action=r.action, camera_id=r.camera_id, status=r.status, ip=r.ip,
                              detail=r.detail) for r in rows]


# ---------------------------------------------------------------- duplicate camera names (D-E3: warn only)

@names_router.get("/duplicates", response_model=list[DuplicateNameOut],
                  summary="Camera names used by more than one camera (the external API answers 409 for them)")
async def duplicate_names():
    groups = await Camera.annotate(lname=Lower("name")).annotate(n=Count("id")).group_by("lname").filter(
        n__gt=1).values_list("lname", flat=True)
    if not groups:
        return []
    out: dict[str, list[int]] = {}
    for cid, name in await Camera.annotate(lname=Lower("name")).filter(lname__in=list(groups)).order_by(
            "id").values_list("id", "name"):
        out.setdefault(name.lower(), []).append(cid)
    return [DuplicateNameOut(name=n, camera_ids=ids) for n, ids in sorted(out.items())]


@names_router.get("/check", response_model=list[int], summary="Ids of other cameras with this name (case-insensitive)")
async def check_name(name: str = Query(min_length=1, max_length=128), exclude_id: int | None = None):
    qs = Camera.filter(name__iexact=name.strip())
    if exclude_id is not None:
        qs = qs.exclude(id=exclude_id)
    return await qs.order_by("id").limit(20).values_list("id", flat=True)


# ---------------------------------------------------------------- our own apps (MEDIA_AUTH)

@media_router.get("/token", response_model=MediaTokenOut,
                  summary="Token for node media URLs the app builds itself (thumbnails, keyframes); null when "
                          "MEDIA_AUTH is off")
async def media_token(camera_ids: str = Query(description="Comma-separated camera ids (max 200), or *")):
    from app.auth import scope as access

    principal = current()
    if camera_ids.strip() == "*":
        if await access.camera_q(principal) is not None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only users who see every camera may ask for '*'")
        camera: int | list[int] | str = "*"
    else:
        try:
            ids = sorted({int(x) for x in camera_ids.split(",") if x.strip()})
        except ValueError:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "camera_ids: comma-separated numbers or *")
        if not ids or len(ids) > 200:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "1 to 200 camera ids")
        if (visible := await access.camera_q(principal)) is not None:
            allowed = set(await Camera.filter(visible, id__in=ids).values_list("id", flat=True))
            ids = [i for i in ids if i in allowed]
        camera = ids
    if not settings.MEDIA_AUTH:
        return MediaTokenOut(token=None, expires_at=None)
    token, exp = media.make(media.user_subject(principal), "rec", camera, settings.MEDIA_TOKEN_TTL_SECONDS)
    from datetime import datetime, timezone

    return MediaTokenOut(token=token, expires_at=datetime.fromtimestamp(exp, tz=timezone.utc))
