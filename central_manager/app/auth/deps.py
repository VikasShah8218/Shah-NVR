"""The request guard: runs before every API endpoint (registered on the FastAPI app in main.py).

1. Finds the route's rule (app/auth/policy.py); a route without a rule is refused.
2. Works out the caller: the built-in local admin when AUTH_ENABLED is off, otherwise the verified Auth Server
   user (Bearer header, or `?access_token=` where the rule allows it).
3. Checks the permission numbers, then the camera scope for routes with a `{camera_id}` (404 when hidden).
4. Marks the request for the audit log; `audit_middleware` writes the event with the real response status.
"""

from __future__ import annotations

import logging

from fastapi import HTTPException, Request
from starlette.types import ASGIApp, Receive, Scope, Send

from app.audit.services import record
from app.auth import web
from app.auth.policy import allows, change_action, rule_for
from app.auth.principal import Principal, local_admin, set_current
from app.auth.provider import get_provider
from app.auth.scope import camera_visible
from app.auth.verify import AuthError
from settings.settings import settings

logger = logging.getLogger("central.auth")

ANONYMOUS = Principal(user_id="", username="anonymous")


def bearer_token(request: Request, allow_query: bool) -> str | None:
    header = request.headers.get("authorization", "")
    if header[:7].lower() == "bearer ":
        return header[7:].strip() or None
    if allow_query:
        return request.query_params.get("access_token") or None
    return None


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


async def authenticate(request: Request, allow_query: bool = False) -> Principal:
    """The verified caller of this request (raises 401 / 503)."""
    if not settings.AUTH_ENABLED:
        return local_admin()
    token = bearer_token(request, allow_query)
    provider = get_provider()
    web_sid = None
    if not token and getattr(provider, "web", None) is not None:
        web_sid = request.cookies.get(web.COOKIE)  # server-side web sign-in (app/auth/web.py)
    if not token and not web_sid:
        raise HTTPException(401, "Sign in required", headers={"WWW-Authenticate": "Bearer", "X-Auth-Error": "missing"})
    if provider is None:
        raise HTTPException(503, "Authentication is not running")
    if web_sid and request.method.upper() in web.UNSAFE and not request.headers.get(web.CSRF_HEADER):
        # a cookie is sent by the browser on its own: writes must prove they come from our app (CSRF)
        raise HTTPException(403, "Missing X-Requested-With header", headers={"X-Auth-Error": "csrf"})
    try:
        principal = await (provider.verify_web_session(web_sid) if web_sid else provider.verify(token))
    except AuthError as exc:
        headers = {"X-Auth-Error": exc.code}
        if exc.status == 401:
            headers["WWW-Authenticate"] = "Bearer"
        raise HTTPException(exc.status, exc.detail, headers=headers) from exc
    if provider.new_session(principal):  # oidc: sign-in happened on the Auth Server; note its first use here
        await record(principal, "auth.session", method=request.method, path=request.url.path,
                     detail={"sid": principal.sid}, ip=client_ip(request))
    return principal


async def guard(request: Request) -> None:
    route = request.scope.get("route")
    path = getattr(route, "path", request.url.path)
    method = request.method.upper()
    rule = rule_for(method, path)
    if rule is None:
        logger.error("No access rule for %s %s: refused", method, path)
        raise HTTPException(403, "No access rule for this endpoint")
    if rule.internal:  # node -> central: signed with the node's own key (docs/NODE_AUTH_PLAN.md)
        from app.nodeauth.service import check_internal

        request.state.node_id = await check_internal(request)
        set_current(local_admin())
        return
    _check_license(method, path)
    if rule.external:  # outside application (40_EXTERNAL_STREAM_API_PLAN.md): its API key, whatever AUTH_ENABLED says
        from app.extapi.services import authenticate_api_client

        principal = await authenticate_api_client(request)
        set_current(principal)
        request.state.principal = principal
        return
    if rule.public:
        principal = local_admin() if not settings.AUTH_ENABLED else ANONYMOUS
        set_current(principal)
        request.state.principal = principal
        return

    principal = await authenticate(request, rule.query_token)
    set_current(principal)
    request.state.principal = principal
    camera_id = _camera_id(request)
    audit = rule.audit if method == "GET" else (change_action(method, path) if rule.audit_changes else None)

    if not allows(rule, principal.perms, principal.is_admin):
        _mark(request, principal, audit or f"denied.{method.lower()}", camera_id, "denied")
        raise HTTPException(403, "You do not have permission for this action", headers={"X-Auth-Error": "forbidden"})
    if camera_id is not None and not await camera_visible(camera_id, principal):
        raise HTTPException(404, "Camera not found")
    if audit:
        _mark(request, principal, audit, camera_id, None)


def _check_license(method: str, path: str) -> None:
    """docs/LICENSING_PLAN.md L2: the route's licensed feature, and no changes while restricted. Runs with sign-in on
    and off and for external callers too; node calls (internal) are never blocked."""
    from app.license import features, service

    feature = features.feature_for(method, path)
    if feature is not None:
        service.check_feature(feature)
    service.check_restricted(method, path)


def _camera_id(request: Request) -> int | None:
    raw = request.path_params.get("camera_id")
    try:
        return int(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def _mark(request: Request, principal: Principal, action: str, camera_id: int | None, status: str | None) -> None:
    request.state.audit = {"principal": principal, "action": action, "camera_id": camera_id, "status": status}


def audit_note(request: Request, **detail) -> None:
    """Extra facts for this request's audit event (e.g. a stream's old and new host). Never secrets."""
    mark = getattr(request.state, "audit", None)
    if isinstance(mark, dict):
        mark.setdefault("detail", {}).update(detail)


class AuditMiddleware:
    """Writes the audit event marked by the guard, with the outcome (ok / denied / failed + HTTP status)."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        status_holder = {"code": 500}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status_holder["code"] = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            mark = (scope.get("state") or {}).get("audit")
            if mark:
                code = status_holder["code"]
                status = mark["status"] or ("ok" if code < 400 else "failed")
                client = scope.get("client")
                await record(mark["principal"], mark["action"], method=scope["method"], path=scope["path"],
                             camera_id=mark["camera_id"], status=status,
                             detail={**(mark.get("detail") or {}), **({"http_status": code} if code >= 400 else {})}
                             or None,
                             ip=client[0] if client else None)
