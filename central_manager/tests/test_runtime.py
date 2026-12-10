"""Runtime settings from Settings → Integrations (docs/ESSI-Service-doc/60_RUNTIME_SETTINGS_PLAN.md): the UI part is
added on top of .env (lists merged, single values only where .env is empty, switches can only pause), checks of §6,
audit rows, the lock switch, CORS per request, ENS / Satark readers and the certificates sent to nodes."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

BASE = "/api/v1/settings/runtime"


def make_cert(cn="ENS LAN (test)", days=365, ip="192.168.1.103") -> str:
    import ipaddress

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=2))
            .not_valid_after(now + timedelta(days=days))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(ip))]), critical=False)
            .sign(key, hashes.SHA256()))
    return cert.public_bytes(serialization.Encoding.PEM).decode()


@pytest.fixture
def c(monkeypatch):
    import main
    from app.runtime import service as rt
    from settings.settings import settings

    for k, v in {"ENS_DOWNLOAD_ORIGINS": "http://192.168.1.103:18260", "SATARK_ALLOWED_IPS": "10.1.1.1",
                 "CORS_ORIGINS": "http://localhost:5180", "EXTVIDEO_ENABLED": True, "FIELD_ENABLED": True,
                 "SATARK_COMPAT_ENABLED": True, "SATARK_AUTH_MODE": "lan", "GIS_ENABLED": True, "GIS_BASE_URL": "",
                 "VA_ENABLED": False, "RUNTIME_SETTINGS_EDIT": True, "RUNTIME_ALLOW_LOOPBACK": False}.items():
        monkeypatch.setattr(settings, k, v)
    # independent of the developer's own .env: no runtime key counts as "set in .env" unless a test says so
    monkeypatch.setattr(settings, "__pydantic_fields_set__", set(settings.model_fields_set) - set(rt.BY_KEY))
    with TestClient(main.app) as client:
        yield client
    rt._cache.values, rt._cache.meta, rt._cache.version = {}, {}, 0


def entry(c, key):
    return next(e for e in c.get(BASE).json()["entries"] if e["key"] == key)


def test_list_merges_env_and_ui(c):
    from app.extvideo.policy import check_download_url
    from app.runtime import service as rt

    r = c.put(f"{BASE}/ENS_DOWNLOAD_ORIGINS", json={"value": ["https://192.168.1.103:8445/",
                                                             "http://192.168.1.103:18260"]})
    assert r.status_code == 200, r.text
    e = r.json()
    assert e["env"] == ["http://192.168.1.103:18260"]
    assert e["ui"] == ["https://192.168.1.103:8445"]  # .env entry not stored twice, trailing slash cleaned
    assert e["effective"] == ["http://192.168.1.103:18260", "https://192.168.1.103:8445"] and e["source"] == "merged"
    assert check_download_url("https://192.168.1.103:8445/rec/a.mp4?sig=1")  # the ENS policy sees it, no restart
    # removing the UI part keeps the .env part
    assert c.delete(f"{BASE}/ENS_DOWNLOAD_ORIGINS").json()["effective"] == ["http://192.168.1.103:18260"]
    assert rt.ens_origins() == ["http://192.168.1.103:18260"]


@pytest.mark.parametrize("bad", ["https://*.example.com", "http://169.254.169.254", "http://0.0.0.0:80",
                                 "ftp://host", "http://u:p@host", "http://host/path", "http://127.0.0.1:8000",
                                 "https://localhost"])
def test_origin_checks(c, bad):
    r = c.put(f"{BASE}/ENS_DOWNLOAD_ORIGINS", json={"value": [bad]})
    assert r.status_code == 422, bad
    assert entry(c, "ENS_DOWNLOAD_ORIGINS")["ui"] == []  # nothing half-saved


@pytest.mark.parametrize("bad", ["0.0.0.0/0", "10.0.0.0/8", "169.254.1.1", "not-an-ip", "::/0"])
def test_ip_checks(c, bad):
    assert c.put(f"{BASE}/SATARK_ALLOWED_IPS", json={"value": [bad]}).status_code == 422


def test_satark_lan_reads_merged_ips(c):
    from app.runtime import service as rt

    assert c.put(f"{BASE}/SATARK_ALLOWED_IPS", json={"value": ["192.168.1.0/24", "10.2.2.2"]}).status_code == 200
    assert rt.satark_allowed() == ["10.1.1.1", "192.168.1.0/24", "10.2.2.2"]


def test_value_only_where_env_is_empty(c, monkeypatch):
    from app.runtime import service as rt
    from settings.settings import settings

    r = c.put(f"{BASE}/GIS_BASE_URL", json={"value": "http://192.168.1.50:9000/"})
    assert r.status_code == 200 and r.json()["effective"] == "http://192.168.1.50:9000" and r.json()["source"] == "ui"
    assert rt.value("GIS_BASE_URL") == "http://192.168.1.50:9000"
    # .env sets it: .env wins and the UI field is locked
    monkeypatch.setattr(settings, "GIS_BASE_URL", "https://gis.env")
    monkeypatch.setattr(settings, "__pydantic_fields_set__", {*settings.model_fields_set, "GIS_BASE_URL"})
    assert rt.value("GIS_BASE_URL") == "https://gis.env"
    e = entry(c, "GIS_BASE_URL")
    assert e["editable"] is False and e["reason"] == "Set in .env" and e["source"] == "env"
    assert c.put(f"{BASE}/GIS_BASE_URL", json={"value": "http://other:1"}).status_code == 409


def test_numbers_and_enums_checked(c):
    from app.runtime import service as rt

    assert c.put(f"{BASE}/FIELD_JOIN_SECONDS", json={"value": 5}).status_code == 422
    assert c.put(f"{BASE}/FIELD_JOIN_SECONDS", json={"value": 180}).status_code == 200
    assert rt.value("FIELD_JOIN_SECONDS") == 180
    assert c.put(f"{BASE}/VA_LINK_ACCESS", json={"value": "internet"}).status_code == 422
    assert c.put(f"{BASE}/VA_LINK_ACCESS", json={"value": "lan"}).json()["effective"] == "lan"


def test_switch_can_only_pause(c):
    from app.runtime import service as rt

    assert c.put(f"{BASE}/EXTVIDEO_ENABLED", json={"value": "paused"}).json()["effective"] is False
    assert rt.on("EXTVIDEO_ENABLED") is False
    # ENS handoffs stop while paused
    r = c.post("/api/v1/integrations/ens/satark-alert-meetings/bridge-x/recordings", content=b"{}")
    assert r.status_code == 404
    assert c.put(f"{BASE}/EXTVIDEO_ENABLED", json={"value": "on"}).json()["effective"] is True
    # VA is off in .env: the UI cannot turn it on
    e = entry(c, "VA_ENABLED")
    assert e["editable"] is False and e["reason"] == "Switched off in .env"
    assert c.put(f"{BASE}/VA_ENABLED", json={"value": "on"}).status_code == 409


def test_lock_switch(c, monkeypatch):
    from settings.settings import settings

    monkeypatch.setattr(settings, "RUNTIME_SETTINGS_EDIT", False)
    body = c.get(BASE).json()
    assert body["edit_enabled"] is False and all(not e["editable"] for e in body["entries"])
    assert c.put(f"{BASE}/ENS_DOWNLOAD_ORIGINS", json={"value": ["https://a.example"]}).status_code == 409


def test_certificates_parse_store_and_reach_nodes(c):
    from app.runtime import service as rt

    pem = make_cert()
    parsed = c.post(f"{BASE}/certificates/parse", json={"pem": pem}).json()["certs"][0]
    assert parsed["subject"] == "ENS LAN (test)" and "192.168.1.103" in parsed["names"] and parsed["self_signed"]
    r = c.put(f"{BASE}/ENS_TRUSTED_CERTS", json={"value": [pem, pem]})
    assert r.status_code == 200 and r.json()["effective"] == 1 and r.json()["certs"][0]["days_left"] >= 364
    payload = rt.node_payload()
    assert payload["version"] >= 1 and payload["extvideo_ca_pems"][0].startswith("-----BEGIN CERTIFICATE-----")
    # a private key is refused, an expired certificate too
    assert c.post(f"{BASE}/certificates/parse",
                  json={"pem": "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----"}).status_code == 422
    assert c.put(f"{BASE}/ENS_TRUSTED_CERTS", json={"value": [make_cert(days=-1)]}).status_code == 422


def test_heartbeat_carries_runtime(c):
    from uuid import uuid4

    from app.runtime import service as rt

    c.put(f"{BASE}/ENS_TRUSTED_CERTS", json={"value": [make_cert()]})

    async def node():
        from app.nodes.models import MediaNode, NodeState
        return (await MediaNode.create(name=f"n{uuid4().hex[:6]}", api_url="http://10.0.0.5:7100",
                                       media_host="10.0.0.5", state=NodeState.READY)).id

    node_id = c.portal.call(node)
    r = c.post(f"/internal/v1/nodes/{node_id}/heartbeat", json={})
    assert r.status_code == 200, r.text
    assert r.json()["runtime"]["version"] == rt.version() and len(r.json()["runtime"]["extvideo_ca_pems"]) == 1


def test_audit_old_and_new(c):
    c.put(f"{BASE}/CORS_ORIGINS", json={"value": ["http://192.168.1.3:5180"]})
    c.put(f"{BASE}/CORS_ORIGINS", json={"value": ["http://192.168.1.3:5180", "http://192.168.1.4:5180"]})

    async def rows():
        from app.audit.models import AuditEvent
        return [r.detail for r in await AuditEvent.filter(action="settings.runtime.update").order_by("id")]

    details = c.portal.call(rows)
    assert details[-1] == {"key": "CORS_ORIGINS", "old": ["http://192.168.1.3:5180"],
                           "new": ["http://192.168.1.3:5180", "http://192.168.1.4:5180"]}
    assert len(details) == 2  # one row per change (the generic change audit is off)


def test_cors_per_request(c):
    origin = "http://192.168.1.3:5180"
    pre = {"Origin": origin, "Access-Control-Request-Method": "GET"}
    assert c.options("/api/v1/cameras", headers=pre).status_code == 400
    c.put(f"{BASE}/CORS_ORIGINS", json={"value": [origin]})
    r = c.options("/api/v1/cameras", headers=pre)
    assert r.status_code == 200 and r.headers["access-control-allow-origin"] == origin
    assert c.options("/api/v1/cameras", headers={**pre, "Origin": "http://localhost:5180"}).status_code == 200


def test_unknown_key_and_secrets_never_listed(c):
    assert c.put(f"{BASE}/ENS_HMAC_SECRET", json={"value": "x"}).status_code == 404
    keys = {e["key"] for e in c.get(BASE).json()["entries"]}
    assert not keys & {"ENS_HMAC_SECRET", "SATARK_PASSWORD_HASH", "GIS_API_KEY", "VA_PASSWORD", "MEDIA_TOKEN_SECRET"}
