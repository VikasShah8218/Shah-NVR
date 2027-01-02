"""Server-side web sign-in (AUTH_WEB_LOGIN=server, docs/WEB_SERVER_LOGIN_PLAN.md): auth_sdk WebLogin on central.

The full browser round trip against the fake Auth Server of test_auth_oidc: /web/start -> SDK /login ->
(Auth Server page) -> /callback -> /done -> back to the web app; then the cookie works like a Bearer token
(permissions, CSRF header on writes), refresh on expiry, logout ends it. Sessions are stored encrypted."""

from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

auth_sdk = pytest.importorskip("auth_sdk")

from app.auth import web  # noqa: E402
from settings.settings import settings  # noqa: E402
from tests.test_auth_oidc import ADMIN_SUB, APP, GUARD_SUB, ISSUER, FakeAuthServer, SyncedProvider  # noqa: E402

WEB_APP = "http://testserver:5180"


class WebAuthServer(FakeAuthServer):
    """Adds the user side: code exchange, refresh, userinfo, logout."""

    def __init__(self):
        super().__init__()
        self.user = (ADMIN_SUB, ("*",), ("Admin",))
        self.logged_out = 0
        self.refreshes = 0
        self.lifetime = 600

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/oauth/token":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            if form.get("grant_type") in ("authorization_code", "refresh_token"):
                if form["grant_type"] == "refresh_token":
                    self.refreshes += 1
                    if form.get("refresh_token") == "dead":
                        return httpx.Response(400, json={"error": "invalid_grant"})
                sub, codes, roles = self.user
                return httpx.Response(200, json={"access_token": self.token(sub, codes, roles, lifetime=self.lifetime),
                                                 "refresh_token": f"r{self.refreshes}", "expires_in": self.lifetime})
        if path == "/oauth/userinfo":
            return httpx.Response(200, json={"sub": self.user[0], "name": "Vikas Shah"})
        if path == "/oauth/logout":
            self.logged_out += 1
            return httpx.Response(204)
        return super().handle(request)


@pytest.fixture
def weblogin(monkeypatch, tmp_path):
    import main

    fake = WebAuthServer()
    sdk = auth_sdk.AuthSDK(ISSUER, APP, "snvr-a", "secret", transport=httpx.MockTransport(fake.handle))
    provider = SyncedProvider(sdk, str(tmp_path / "auth-roles.json"))
    for key, value in {"AUTH_ENABLED": True, "AUTH_PROVIDER": "oidc", "AUTH_ISSUER": ISSUER,
                       "AUTH_WEB_LOGIN": "server", "AUTH_WEB_SESSION_KEY": "test-key",
                       "AUTH_WEB_REDIRECT_URI": "http://testserver/api/v1/auth/web/callback"}.items():
        monkeypatch.setattr(settings, key, value)
    provider.web = web.create(sdk)
    monkeypatch.setattr(main, "create_provider", lambda: provider)
    with TestClient(main.app, follow_redirects=False) as client:
        yield client, provider, fake


def sign_in(c, to=f"{WEB_APP}/cameras"):
    r = c.get("/api/v1/auth/web/start", params={"to": to})
    assert r.status_code == 302, r.text
    r = c.get(r.headers["location"])  # SDK /login
    assert r.status_code == 302 and r.headers["location"].startswith(f"{ISSUER}/oauth/authorize?")
    query = parse_qs(urlsplit(r.headers["location"]).query)
    assert query["client_id"] == ["snvr-web"] and query["code_challenge_method"] == ["S256"]
    # ... the user signs in on the Auth Server's page, which redirects back:
    r = c.get("/api/v1/auth/web/callback", params={"code": "abc", "state": query["state"][0]})
    assert r.status_code == 302 and r.headers["location"] == "/api/v1/auth/web/done", r.text
    return c.get(r.headers["location"])


def test_config_says_server(weblogin):
    c, _, _ = weblogin
    assert c.get("/api/v1/auth/config").json()["web_login"] == "server"


def test_round_trip_cookie_works_like_a_token(weblogin):
    c, _, _ = weblogin
    r = sign_in(c)
    assert r.status_code == 302 and r.headers["location"] == f"{WEB_APP}/cameras"
    assert web.COOKIE in c.cookies
    me = c.get("/api/v1/auth/me")
    assert me.status_code == 200 and (me.json()["id"], me.json()["username"]) == (ADMIN_SUB, "shah")
    body = {"name": "Gate", "streams": [{"profile": "main", "source_url": "rtsp://1.2.3.4/x", "record": True}]}
    no_header = c.post("/api/v1/cameras", json=body)
    assert no_header.status_code == 403 and no_header.headers["x-auth-error"] == "csrf"
    assert c.post("/api/v1/cameras", json=body, headers={"X-Requested-With": "fetch"}).status_code in (200, 201)


def test_permissions_come_from_the_session_user(weblogin):
    c, _, fake = weblogin
    fake.user = (GUARD_SUB, ("live.view",), ("Viewer",))
    sign_in(c)
    me = c.get("/api/v1/auth/me").json()
    assert me["username"] == "guard" and me["permissions"] == [1] and not me["is_admin"]
    assert c.get("/api/v1/auth/status").status_code == 403


def test_expired_access_token_is_refreshed_and_dead_session_is_401(weblogin):
    c, provider, fake = weblogin
    fake.lifetime = 1  # expires at once (the SDK keeps a margin)
    sign_in(c)
    assert c.get("/api/v1/auth/me").status_code == 200 and fake.refreshes >= 1
    sid = c.cookies[web.COOKIE]

    async def kill():
        session = await provider.web.store.get(sid)
        session.update(refresh="dead", exp=0)
        await provider.web.store.set(sid, session, 60)

    c.portal.call(kill)
    r = c.get("/api/v1/auth/me")
    assert r.status_code == 401 and r.headers["x-auth-error"] == "session_ended"


def test_logout_ends_the_login(weblogin):
    c, _, fake = weblogin
    sign_in(c)
    assert c.post("/api/v1/auth/logout", headers={"X-Requested-With": "fetch"}).status_code == 204
    assert fake.logged_out == 1
    assert c.get("/api/v1/auth/me").status_code == 401


def test_return_address_must_be_trusted(weblogin):
    c, _, _ = weblogin
    assert c.get("/api/v1/auth/web/start", params={"to": "http://evil.example/x"}).status_code == 400
    assert c.get("/api/v1/auth/web/start", params={"to": "javascript:alert(1)"}).status_code == 400
    # a failed sign-in comes back with the error for the web app
    c.get("/api/v1/auth/web/start", params={"to": f"{WEB_APP}/"})
    r = c.get("/api/v1/auth/web/done", params={"auth_error": "access_denied"})
    assert r.headers["location"] == f"{WEB_APP}/?auth_error=access_denied"


def test_sessions_are_stored_encrypted_under_a_hashed_key(weblogin):
    c, _, _ = weblogin
    sign_in(c)
    sid = c.cookies[web.COOKIE]

    async def rows():
        return [(r.key, r.value) for r in await web.WebSession.all()]

    stored = c.portal.call(rows)
    assert len(stored) == 1 and stored[0][0] != sid and len(stored[0][0]) == 64
    assert "access" not in stored[0][1] and ADMIN_SUB not in stored[0][1]


def test_off_by_default(monkeypatch):
    import main

    monkeypatch.setattr(settings, "AUTH_ENABLED", False)
    with TestClient(main.app) as c:
        assert c.get("/api/v1/auth/web/start", params={"to": f"{WEB_APP}/"}).status_code == 409
        assert c.get("/api/v1/auth/config").json()["web_login"] == "browser"
