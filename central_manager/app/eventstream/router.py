"""Real-time event links for API clients (docs/ESSI-Service-doc/42_EXTERNAL_EVENTS_SSE_PLAN.md §2).

GET  /api/ext/v1/sse/{events|status|system|integrations|all}   Server-Sent Events, one group per link (or all allowed)
POST /api/ext/v1/sse/ticket                                    one-use 60 s ticket for browsers (EventSource)
GET  /api/ext/v1/events                                        history (paged) for gaps longer than the replay

The SSE links are PUBLIC for the guard and check the caller here: `X-API-Key` (servers) or `?ticket=` (browsers),
so the key never has to sit in a URL. The other two routes use the guard's normal X-API-Key check.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from datetime import datetime, timezone
from enum import Enum

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.audit.services import record
from app.auth import scope as access
from app.auth.principal import current
from app.cameras.models import Camera
from app.eventstream import bus
from app.eventstream.models import EventLog
from app.extapi import keys, media
from app.extapi.models import ApiClient
from app.extapi.schemas import EVENT_CAPABILITIES
from app.extapi.services import ExtError, authenticate_api_client, client_principal, parse_time
from app.extapi.tokens import TokenError
from settings.settings import settings
from utilities.common import utcnow

logger = logging.getLogger("central.eventstream")

router = APIRouter(prefix="/api/ext/v1", tags=["External API: real-time events"])

CHECK_SECONDS = 5  # re-check the key (disabled / deleted / expired / permission removed) this often
SCOPE_SECONDS = 60  # refresh the camera scope this often
RETRY_MS = 3000
HISTORY_MAX = 1000

_open: dict[int, int] = {}  # client id -> open SSE connections
_used_tickets: dict[str, float] = {}  # nonce -> expiry (epoch)


class Link(str, Enum):
    events = "events"
    status = "status"
    system = "system"
    integrations = "integrations"
    all = "all"


class TicketOut(BaseModel):
    ticket: str
    expires_at: datetime


class EventItem(BaseModel):
    id: int
    group: str
    type: str
    time: str
    camera: dict | None
    state: str | None
    event_id: int | None
    severity: str
    data: dict


class EventPage(BaseModel):
    items: list[EventItem]
    next_since_id: int | None  # pass as since_id for the next page; None = no more


# ---------------------------------------------------------------- helpers

def _enabled() -> None:
    if not settings.SSE_ENABLED:
        raise ExtError(404, "not_found", "Real-time events are switched off on this server")


def _allowed(client: ApiClient) -> set[str]:
    return {c for c in (client.capabilities or []) if c in EVENT_CAPABILITIES}


def _key_problem(client: ApiClient | None) -> str | None:
    if client is None or client.deleted_at is not None:
        return "client_deleted"
    if not client.enabled:
        return "client_disabled"
    if client.expires_at is not None and client.expires_at <= utcnow():
        return "client_expired"
    return None


async def _caller(request: Request, ticket: str | None) -> ApiClient:
    if request.headers.get("x-api-key"):
        principal = await authenticate_api_client(request)
        return principal.api_client  # type: ignore[return-value]
    if not ticket:
        raise ExtError(401, "invalid_key", "Send the X-API-Key header, or ?ticket= from POST /api/ext/v1/sse/ticket")
    try:
        payload = media.verify(ticket)
    except TokenError as exc:
        raise ExtError(401, "invalid_ticket", f"Ticket not accepted ({exc})") from exc
    nonce, subject = payload.get("n"), str(payload.get("s", ""))
    if payload.get("k") != "sse" or not nonce or not subject.startswith("a:"):
        raise ExtError(401, "invalid_ticket", "Not an events ticket")
    now = time.time()
    for n, exp in list(_used_tickets.items()):
        if exp <= now:
            _used_tickets.pop(n, None)
    if nonce in _used_tickets:
        raise ExtError(401, "invalid_ticket", "This ticket was already used; ask for a new one")
    _used_tickets[nonce] = float(payload["exp"])
    try:
        client = await ApiClient.get_or_none(id=int(subject[2:]))
    except ValueError:
        client = None
    problem = _key_problem(client)
    if problem:
        raise ExtError(401, problem, "This API client cannot open event links")
    ip = request.client.host if request.client else None
    if not keys.ip_allowed(ip, client.allowed_ips or []):  # type: ignore[union-attr]
        raise ExtError(403, "ip_not_allowed", f"Requests from {ip} are not allowed for this API client")
    return client  # type: ignore[return-value]


async def _scope(client: ApiClient) -> set[int] | None:
    q = await access.camera_q(client_principal(client))
    return None if q is None else set(await Camera.filter(q).values_list("id", flat=True))


async def _camera_filter(raw: str | None, scope: set[int] | None) -> set[int] | None:
    """?cameras= ids or ESSI names (comma list), only inside the client's scope; unknown ones answer 404."""
    if not raw:
        return None
    wanted, missing = set(), []
    for ref in (r.strip() for r in raw.split(",")):
        if not ref:
            continue
        ids = [int(ref)] if ref.isdigit() else await Camera.filter(name__iexact=ref).values_list("id", flat=True)
        ids = [i for i in ids if scope is None or i in scope]
        if ref.isdigit() and ids and not await Camera.filter(id=ids[0]).exists():
            ids = []
        if not ids:
            missing.append(ref)
        wanted.update(ids)
    if missing:
        raise ExtError(404, "camera_not_found", "Unknown camera(s) in ?cameras=", {"cameras": missing})
    return wanted


def _types(raw: str | None, client: ApiClient) -> set[str] | None:
    asked = {t.strip() for t in (raw or "").split(",") if t.strip()}
    allowed = set((client.event_options or {}).get("types") or [])
    if allowed and asked:
        return asked & allowed or {"\0none"}
    return asked or allowed or None


def _groups(link: Link, client: ApiClient, raw: str | None) -> frozenset[str]:
    allowed = _allowed(client)
    if link != Link.all:
        if link.value not in allowed:
            raise ExtError(403, "permission_denied", f"This API key has no '{link.value}' permission (real-time events)")
        return frozenset({link.value})
    asked = {g.strip() for g in (raw or "").split(",") if g.strip()} or set(bus.GROUPS)
    unknown = asked - set(bus.GROUPS)
    if unknown:
        raise ExtError(400, "bad_request", f"Unknown group(s) {sorted(unknown)}; use {list(bus.GROUPS)}")
    groups = asked & allowed
    if not groups:
        raise ExtError(403, "permission_denied", "This API key has no events permission for these groups")
    return frozenset(groups)


def _last_id(request: Request, query: str | None) -> int | None:
    raw = request.headers.get("last-event-id") or query
    if raw in (None, ""):
        return None
    try:
        return max(0, int(str(raw).strip()))
    except ValueError as exc:
        raise ExtError(400, "bad_request", "Last-Event-ID must be a number (the id of the last event you got)") from exc


async def _audit(client: ApiClient, request: Request, action: str, detail: dict) -> None:
    try:
        await record(client_principal(client), action, method="GET", path=request.url.path, detail=detail,
                     ip=request.client.host if request.client else None)
    except Exception:  # noqa: BLE001 - audit must not break the stream
        logger.exception("Audit %s failed", action)


# ---------------------------------------------------------------- routes

@router.post("/sse/ticket", response_model=TicketOut,
             summary="One-use ticket (60 s) for a browser EventSource: GET /sse/{link}?ticket=...")
async def sse_ticket():
    _enabled()
    client = current().api_client
    assert client is not None
    if not _allowed(client):  # type: ignore[arg-type]
        raise ExtError(403, "permission_denied", "This API key has no events permission")
    if not media.secret():
        raise ExtError(503, "not_configured", "Tickets need MEDIA_TOKEN_SECRET on central; use the X-API-Key header")
    token, exp = media.make(client.subject, "sse", "*", settings.SSE_TICKET_TTL_SECONDS,  # type: ignore[union-attr]
                            n=secrets.token_hex(12))
    return TicketOut(ticket=token, expires_at=datetime.fromtimestamp(exp, tz=timezone.utc))


@router.get("/sse/{link}", summary="Real-time events (Server-Sent Events): one group per link, or all allowed",
            response_class=StreamingResponse)
async def sse(link: Link, request: Request,
              cameras: str | None = Query(None, description="Camera ids or ESSI names, comma list"),
              types: str | None = Query(None, description="Event types, comma list"),
              groups: str | None = Query(None, description="Only on /sse/all: groups, comma list"),
              ticket: str | None = Query(None, description="Browsers: ticket from POST /sse/ticket"),
              last_event_id: str | None = Query(None, description="Same as the Last-Event-ID header")):
    _enabled()
    client = await _caller(request, ticket)
    group_set = _groups(link, client, groups)
    after = _last_id(request, last_event_id)
    scope = await _scope(client)
    sub = bus.Subscriber(client_id=client.id, groups=group_set, scope=scope,
                         cameras=await _camera_filter(cameras, scope), types=_types(types, client))
    limit = (client.event_options or {}).get("max_connections") or settings.SSE_MAX_CONNECTIONS_DEFAULT
    if _open.get(client.id, 0) >= limit:
        raise ExtError(429, "too_many_connections", f"This API key already has {limit} open event link(s)",
                       headers={"Retry-After": "10"})
    _open[client.id] = _open.get(client.id, 0) + 1
    bus.subscribe(sub)  # before the replay, so nothing published meanwhile is missed (ids filter the overlap)
    opened, info = time.monotonic(), {"link": link.value, "groups": sorted(group_set)}
    await _audit(client, request, "ext.sse.open", {**info, "last_event_id": after})
    return StreamingResponse(_stream(sub, client, after, opened, request, info), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no",
                                      "Connection": "keep-alive"})


async def _stream(sub: bus.Subscriber, client: ApiClient, after: int | None, opened: float, request: Request,
                  info: dict):
    reason = "client_gone"
    try:
        yield f"retry: {RETRY_MS}\n: connected to {info['link']} ({', '.join(info['groups'])})\n\n"
        last = after if after is not None else bus.latest_id()
        if after is not None:
            events, lost = await bus.replay(sub, after)
            if lost:
                yield 'event: reset\ndata: {"reason":"history_gap","history":"/api/ext/v1/events"}\n\n'
            for ev in events:
                last = ev["id"]
                sub.sent += 1
                yield bus.frame(ev)
        quiet, checked, scoped = time.monotonic(), time.monotonic(), time.monotonic()
        while True:
            if sub.overflow:
                reason = "overflow"
                yield ": too slow, closing; reconnect with Last-Event-ID\n\n"
                break
            try:
                ev = await asyncio.wait_for(sub.queue.get(), timeout=1.0)
            except TimeoutError:
                ev = None
            now = time.monotonic()
            if ev is not None and ev["id"] > last:
                last = ev["id"]
                sub.sent += 1
                quiet = now
                yield bus.frame(ev)
            if now - quiet >= settings.SSE_HEARTBEAT_SECONDS:
                quiet = now
                yield ": ping\n\n"
            if now - checked >= CHECK_SECONDS:
                checked = now
                fresh = await ApiClient.get_or_none(id=client.id)
                problem = _key_problem(fresh)
                if problem is None and not sub.groups & _allowed(fresh):  # type: ignore[arg-type]
                    problem = "permission_removed"
                if problem:
                    reason = problem
                    yield f'event: closed\ndata: {{"reason":"{problem}"}}\n\n'
                    break
                if now - scoped >= SCOPE_SECONDS:
                    scoped = now
                    sub.scope = await _scope(fresh)  # type: ignore[arg-type]
    finally:
        bus.unsubscribe(sub)
        _open[client.id] = max(0, _open.get(client.id, 1) - 1)
        await _audit(client, request, "ext.sse.close",
                     {**info, "seconds": round(time.monotonic() - opened), "sent": sub.sent, "reason": reason})


@router.get("/events", response_model=EventPage, summary="Event history (24 h): for gaps longer than the replay")
async def history(group: str | None = Query(None, description="events | status | system | integrations"),
                  since_id: int = Query(0, ge=0), start: str | None = Query(None, alias="from"),
                  end: str | None = Query(None, alias="to"), types: str | None = None, cameras: str | None = None,
                  limit: int = Query(200, ge=1, le=HISTORY_MAX)):
    _enabled()
    client = current().api_client
    assert client is not None
    allowed = _allowed(client)  # type: ignore[arg-type]
    if group is not None and group not in bus.GROUPS:
        raise ExtError(400, "bad_request", f"Unknown group {group!r}; use {list(bus.GROUPS)}")
    groups = ({group} if group else set(bus.GROUPS)) & allowed
    if not groups:
        raise ExtError(403, "permission_denied", "This API key has no events permission for this group")
    scope = await _scope(client)  # type: ignore[arg-type]
    sub = bus.Subscriber(client_id=client.id, groups=frozenset(groups), scope=scope,  # type: ignore[union-attr]
                         cameras=await _camera_filter(cameras, scope), types=_types(types, client))  # type: ignore[arg-type]
    qs = EventLog.filter(id__gt=since_id, group__in=sorted(groups))
    if (t := parse_time(start, "from")) is not None:
        qs = qs.filter(time__gte=t)
    if (t := parse_time(end, "to")) is not None:
        qs = qs.filter(time__lt=t)
    if sub.types:
        qs = qs.filter(type__in=sorted(sub.types))
    if sub.cameras is not None:
        qs = qs.filter(camera_id__in=sorted(sub.cameras))
    items, next_id = [], None
    while len(items) < limit:  # the scope is checked in Python: rows outside it are skipped, not counted
        rows = await qs.filter(id__gt=next_id or since_id).order_by("id").limit(limit)
        if not rows:
            next_id = None
            break
        for r in rows:
            next_id = r.id
            ev = {"id": r.id, **r.payload}
            if sub.wants(ev):
                items.append(EventItem(**ev))
                if len(items) >= limit:
                    break
        if len(rows) < limit and len(items) < limit:
            next_id = None
            break
    return EventPage(items=items, next_since_id=next_id if len(items) >= limit else None)
