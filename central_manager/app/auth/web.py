"""Server-side web sign-in (AUTH_WEB_LOGIN=server, docs/WEB_SERVER_LOGIN_PLAN.md).

The browser never talks to the Auth Server's API and never holds a token: auth_sdk's WebLogin does the
Authorization Code + PKCE exchange here, keeps the tokens in a server-side session and gives the browser one
HttpOnly cookie. Each request with that cookie gets the session's (refreshed) access token, which then goes
through the same check as a Bearer token (permission numbers, camera scope, audit). Desktop and API clients keep
sending Bearer tokens.

* Sessions live in PostgreSQL (`web_sessions`), so a central restart does not sign web users out. The row key is
  a SHA-256 of the session id (a database copy cannot be replayed as a cookie) and the value (access + refresh
  token, profile) is encrypted with Fernet (AUTH_WEB_SESSION_KEY, or a key derived from the server client secret).
* The web app runs on its own port (:5180) while central runs on :8001. The SDK only redirects to local paths, so
  sign-in starts at `/start?to=<web app URL>` (checked against the allowed web origins), which remembers where to
  go back to, and finishes at `/done`, which sends the browser there.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit

from cryptography.fernet import Fernet, InvalidToken
from tortoise import fields
from tortoise.models import Model

from settings.settings import settings

logger = logging.getLogger("central.auth")

BROWSER, SERVER = "browser", "server"
PREFIX = "/api/v1/auth/web"
COOKIE = "snvr_session"  # cookies ignore the port: a name of our own, other apps on the same host use theirs
RETURN_COOKIE = "snvr_return"
RETURN_SECONDS = 600
CSRF_HEADER = "x-requested-with"
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


class WebSession(Model):
    """One browser sign-in (server-side web login). Value encrypted; key = SHA-256 of the cookie value."""

    key = fields.CharField(max_length=80, primary_key=True)
    value = fields.TextField()
    expires_at = fields.DatetimeField(index=True)

    class Meta:
        table = "web_sessions"


def _fernet() -> Fernet:
    secret = settings.AUTH_WEB_SESSION_KEY or settings.AUTH_OIDC_CLIENT_SECRET
    if not secret:
        raise RuntimeError("AUTH_WEB_LOGIN=server needs AUTH_WEB_SESSION_KEY (or AUTH_OIDC_CLIENT_SECRET) in .env")
    digest = hashlib.sha256(b"shah-nvr web sessions|" + secret.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _row_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


class DbSessionStore:
    """auth_sdk SessionStore (get / set / delete) on the central database."""

    def __init__(self) -> None:
        self._fernet = _fernet()
        self._last_purge = 0.0

    async def get(self, key: str) -> dict | None:
        row = await WebSession.get_or_none(key=_row_key(key))
        if row is None:
            return None
        if row.expires_at <= datetime.now(timezone.utc):
            await row.delete()
            return None
        try:
            return json.loads(self._fernet.decrypt(row.value.encode()))
        except (InvalidToken, ValueError):
            logger.warning("Web session unreadable (key changed?): signed out")
            await row.delete()
            return None

    async def set(self, key: str, value: dict, ttl_seconds: int) -> None:
        expires = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
        token = self._fernet.encrypt(json.dumps(value).encode()).decode()
        await WebSession.update_or_create(defaults={"value": token, "expires_at": expires}, key=_row_key(key))
        await self._purge()

    async def delete(self, key: str) -> None:
        await WebSession.filter(key=_row_key(key)).delete()

    async def _purge(self) -> None:
        if time.monotonic() - self._last_purge < 3600:
            return
        self._last_purge = time.monotonic()
        await WebSession.filter(expires_at__lte=datetime.now(timezone.utc)).delete()


def enabled() -> bool:
    return settings.AUTH_ENABLED and settings.AUTH_PROVIDER == "oidc" and settings.AUTH_WEB_LOGIN == SERVER


def check_settings() -> None:
    if settings.AUTH_WEB_LOGIN not in (BROWSER, SERVER):
        raise RuntimeError(f"AUTH_WEB_LOGIN={settings.AUTH_WEB_LOGIN!r}: use browser or server")
    if enabled() and not settings.AUTH_WEB_REDIRECT_URI:
        raise RuntimeError("AUTH_WEB_LOGIN=server needs AUTH_WEB_REDIRECT_URI, e.g. "
                           "http://<central>:8001/api/v1/auth/web/callback (registered on the snvr-web client)")


def create(sdk):
    """The SDK's WebLogin for this central (only when AUTH_WEB_LOGIN=server)."""
    from auth_sdk.web import WebLogin

    return WebLogin(
        sdk, client_id=settings.AUTH_WEB_CLIENT_ID, redirect_uri=settings.AUTH_WEB_REDIRECT_URI,
        client_secret=settings.AUTH_WEB_CLIENT_SECRET or None, store=DbSessionStore(),
        scope=settings.AUTH_CLIENT_SCOPES, after_login=f"{PREFIX}/done", after_logout=f"{PREFIX}/done",
        cookie_name=COOKIE, session_days=settings.AUTH_WEB_SESSION_DAYS,
        csrf_header="X-Requested-With",
    )


def return_allowed(url: str, request_host: str | None) -> bool:
    """Where /done may send the browser: an http(s) URL on an allowed web origin (Settings → Integrations / .env
    CORS_ORIGINS), or on central's own host (the web app beside it on another port). Never any other site."""
    from app.runtime import service as runtime_settings

    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.hostname or "\\" in url:
        return False
    origin = f"{parts.scheme}://{parts.netloc}"
    if request_host and parts.hostname == request_host:
        return True
    return runtime_settings.cors_allows(origin)  # with sign-in on, "*" is never honoured: explicit origins only


def with_error(url: str, code: str | None) -> str:
    if not code:
        return url
    return f"{url}{'&' if '?' in url else '?'}{urlencode({'auth_error': code})}"


_sdk_app = None


def set_sdk_app(login) -> None:
    """The SDK's four routes for the running provider (None = off)."""
    global _sdk_app
    if login is None:
        _sdk_app = None
        return
    from fastapi import FastAPI

    sub = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    sub.include_router(login.router(prefix=""))
    _sdk_app = sub


class SdkMount:
    """ASGI app mounted at PREFIX: hands the request to the current SDK routes, 404 when web sign-in is off."""

    async def __call__(self, scope, receive, send):
        if _sdk_app is not None:
            await _sdk_app(scope, receive, send)
            return
        from starlette.responses import JSONResponse

        await JSONResponse({"detail": "Not Found"}, status_code=404)(scope, receive, send)
