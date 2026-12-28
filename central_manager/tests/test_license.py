"""Licensing (docs/LICENSING_PLAN.md): key format, states, limits, feature gates."""

import asyncio
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import HTTPException
from tortoise import Tortoise

from app.auth import deps
from app.cameras.models import Camera
from app.cameras.services import create_camera_with_streams
from app.license import codec, features as F, machine, public_key, service
from app.license.models import License
from app.nodes.models import MediaNode
from database.config import APP_MODELS
from utilities.common import utcnow

pytestmark = pytest.mark.real_license

VENDOR = Ed25519PrivateKey.generate()  # a test vendor key: the real private key is never in the repo


@pytest.fixture(autouse=True)
def _test_vendor(monkeypatch):
    monkeypatch.setattr(public_key, "_override", VENDOR.public_key())
    yield


def run(coro_fn):
    async def wrapper():
        await Tortoise.init(db_url="sqlite://:memory:", modules={"models": APP_MODELS})
        await Tortoise.generate_schemas()
        try:
            await coro_fn()
        finally:
            await Tortoise.close_connections()
    asyncio.run(wrapper())


def key(tier=2, days=365, issued=None, signer=VENDOR, **kw) -> str:
    p = codec.Payload(tier=tier, serial=kw.pop("serial", 4242), issued=issued or date.today(), valid_days=days, **kw)
    return codec.sign(p, signer)


# ---------------------------------------------------------------- key format

def test_key_round_trip_and_shape():
    text = key(extra_features=F.to_bits([F.ESSI]), cameras=64, nodes=codec.NODES_UNLIMITED)
    groups = text.split("-")
    assert len(text.replace("-", "")) == codec.KEY_CHARS == 142
    assert all(len(g) == 5 for g in groups[:-1])
    p = codec.verify(text, VENDOR.public_key())
    assert (p.tier, p.serial, p.valid_days, p.cameras, p.nodes) == (2, 4242, 365, 64, 255)
    assert F.from_bits(p.extra_features) == {F.ESSI}


def test_case_dashes_spaces_and_lookalikes_do_not_matter():
    text = key()
    assert "0" in text or "1" in text
    messy = " ".join(text.replace("-", "").lower()[i:i + 7] for i in range(0, 142, 7))
    messy = messy.replace("0", "o").replace("1", "l")
    assert codec.verify(messy, VENDOR.public_key()).serial == 4242
    assert codec.verify("snvr-" + text, VENDOR.public_key()).serial == 4242
    assert codec.verify("VYOM" + text.replace("-", "\n"), VENDOR.public_key()).serial == 4242


def test_typing_mistake_forgery_and_wrong_product():
    text = key()
    body = text.replace("-", "")
    swapped = body[:20] + ("A" if body[20] != "A" else "B") + body[21:]
    with pytest.raises(codec.LicenseError) as e:
        codec.verify(swapped, VENDOR.public_key())
    assert e.value.code in ("typo", "invalid")
    with pytest.raises(codec.LicenseError) as e:
        codec.verify(body[:-3], VENDOR.public_key())
    assert e.value.code == "bad_length"
    with pytest.raises(codec.LicenseError) as e:
        codec.verify(body[:10] + "U" + body[11:], VENDOR.public_key())
    assert e.value.code == "bad_character"
    with pytest.raises(codec.LicenseError) as e:  # signed by someone else
        codec.verify(key(signer=Ed25519PrivateKey.generate()), VENDOR.public_key())
    assert e.value.code == "invalid"
    other = codec.Payload(tier=2, serial=1, issued=date.today(), valid_days=0, product=9)
    with pytest.raises(codec.LicenseError) as e:
        codec.verify(codec.sign(other, VENDOR), VENDOR.public_key())
    assert e.value.code == "wrong_product"


def test_real_vendor_key_is_built_in_and_tool_inspects(capsys, monkeypatch):
    monkeypatch.setattr(public_key, "_override", None)
    assert public_key.public_key() is not None
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
    import license_issue

    with pytest.raises(SystemExit) as e:  # a test key is not valid against the real vendor key
        license_issue.main(["inspect", key()])
    assert "NOT VALID" in str(e.value)


def test_tool_issues_a_key_the_product_accepts(tmp_path, capsys):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
    import license_issue

    vendor = tmp_path / "vendor.pem"
    license_issue.main(["keygen", "--key", str(vendor)])
    with pytest.raises(SystemExit):  # never overwrites the vendor key
        license_issue.main(["keygen", "--key", str(vendor)])
    capsys.readouterr()
    license_issue.main(["issue", "--tier", "small", "--days", "30", "--customer", "Test Co", "--machine",
                        machine.machine_code(), "--extra", "evidence", "--cameras", "40", "--key", str(vendor)])
    text = capsys.readouterr().out.strip().splitlines()[-1]
    p = codec.verify(text, license_issue.load_private(vendor).public_key())
    assert (p.tier, p.valid_days, p.cameras, p.machine) == (1, 30, 40, machine.machine_bytes())
    assert F.from_bits(p.extra_features) == {F.EVIDENCE}
    assert "Test Co" in (tmp_path / "issued_licenses.csv").read_text()


# ---------------------------------------------------------------- states

def test_fresh_install_starts_trial_then_restricted():
    async def body():
        await service.startup()
        ent = service.entitlements()
        assert (ent.state, ent.tier, ent.cameras, ent.nodes, ent.days_left) == ("trial", "Trial", 8, 1, 30)
        assert ent.features == F.ALL
        later = utcnow() + timedelta(days=31)
        await License.filter().update(last_seen=later)
        service._state.row["last_seen"] = later
        ent = service.entitlements(later)
        assert ent.state == "restricted" and not ent.features and ent.restricted
    run(body)


def test_big_existing_install_gets_legacy_grace():
    async def body():
        for i in range(12):
            await Camera.create(name=f"c{i}")
        for i in range(2):
            await MediaNode.create(name=f"n{i}", api_url=f"http://10.0.0.{i}:7100", media_host=f"10.0.0.{i}")
        await service.startup()
        ent = service.entitlements()
        assert (ent.state, ent.source, ent.cameras, ent.nodes) == ("grace", "legacy", 12, 2)
        assert ent.days_left == F.LEGACY_DAYS
    run(body)


def test_activate_applies_at_once_and_survives_restart():
    async def body():
        await service.startup()
        ent = await service.activate(key(tier=1, days=400).lower(), "admin")
        assert (ent.state, ent.tier, ent.cameras, ent.nodes) == ("active", "Small", 32, 1)
        assert F.EVIDENCE not in ent.features and F.EVENTS in ent.features
        service.reset_for_tests()
        await service.startup()  # key decoded and checked again from the table
        assert service.entitlements().tier == "Small"
        await service.remove("admin")
        assert service.entitlements().state == "trial"
    run(body)


def test_activate_refusals():
    async def body():
        await service.startup()
        for text, code in ((key(machine=b"\x01\x02\x03\x04"), "other_machine"),
                           (key(days=10, issued=date.today() - timedelta(days=20)), "expired"),
                           (key(signer=Ed25519PrivateKey.generate()), "invalid")):
            with pytest.raises(codec.LicenseError) as e:
                await service.activate(text, "admin")
            assert e.value.code == code
        ent = await service.activate(key(machine=machine.machine_bytes()), "admin")
        assert ent.bound
    run(body)


def test_expiring_grace_restricted_and_perpetual():
    async def body():
        await service.startup()
        await service.activate(key(days=40, issued=date.today() - timedelta(days=20)), "admin")
        assert service.entitlements().state == "expiring"
        end = service.entitlements().expires_at
        assert service.entitlements(end + timedelta(days=1)).state == "grace"
        late = service.entitlements(end + timedelta(days=F.GRACE_DAYS + 1))
        assert late.state == "restricted" and not late.features
        await service.activate(key(tier=3, days=0), "admin")
        ent = service.entitlements(utcnow() + timedelta(days=3650))
        assert (ent.state, ent.days_left, ent.nodes) == ("active", None, None)
    run(body)


def test_clock_moved_back_is_tampered():
    async def body():
        await service.startup()
        now = utcnow()
        service._state.row["last_seen"] = now + timedelta(days=2)
        ent = service.entitlements(now)
        assert ent.state == "tampered" and not ent.features
        assert service.entitlements(now + timedelta(days=2)).state == "trial"  # clock fixed
    run(body)


# ---------------------------------------------------------------- enforcement

def test_route_features_and_restricted_rules():
    assert F.feature_for("GET", "/api/v1/export-packages") == F.EVIDENCE
    assert F.feature_for("GET", "/api/v1/export-packages/public-key") is None
    assert F.feature_for("POST", "/api/v1/cameras/{camera_id}/streams/{profile}/ptz/command") == F.PTZ
    assert F.feature_for("GET", "/api/v1/hierarchy/nodes") is None  # reads stay open
    assert F.feature_for("POST", "/api/v1/hierarchy/nodes") == F.HIERARCHY
    assert F.feature_for("GET", "/api/ext/v1/cameras") == F.EXTERNAL_API
    assert F.feature_for("POST", "/api/mobile_streams/sessions") == F.ESSI
    assert F.feature_for("GET", "/api/v1/map/features") == F.MAP
    assert F.MAP in F.TIERS[3].features and F.MAP not in F.TIERS[2].features  # Large only (70_MAP_PLAN D6)
    assert F.feature_for("GET", "/api/v1/eventsx") is None
    assert F.feature_for("GET", "/api/v1/exports") is None  # single clips are in every tier
    assert F.allowed_when_restricted("GET", "/api/v1/cameras")
    assert F.allowed_when_restricted("POST", "/api/v1/license")
    assert F.allowed_when_restricted("PATCH", "/api/v1/cameras/{camera_id}")
    assert not F.allowed_when_restricted("POST", "/api/v1/cameras")
    assert not F.allowed_when_restricted("PUT", "/api/v1/schedules/{schedule_id}")


def test_guard_blocks_unlicensed_feature_and_restricted_changes():
    async def body():
        await service.startup()
        await service.activate(key(tier=1), "admin")  # Small: no evidence, no ESSI
        with pytest.raises(HTTPException) as e:
            deps._check_license("POST", "/api/v1/export-packages")
        assert e.value.status_code == 403 and e.value.detail["code"] == "feature_not_licensed"
        assert e.value.detail["feature"] == F.EVIDENCE
        deps._check_license("POST", "/api/v1/cameras/{camera_id}/streams/{profile}/ptz")  # PTZ is in Small
        deps._check_license("POST", "/api/v1/cameras")
        service._state.payload = None
        service._state.row["trial_started"] = utcnow() - timedelta(days=40)
        with pytest.raises(HTTPException) as e:
            deps._check_license("POST", "/api/v1/cameras")
        assert e.value.detail["code"] == "license_restricted"
        deps._check_license("GET", "/api/v1/cameras")  # viewing keeps working
        deps._check_license("POST", "/api/v1/license")  # and installing a key
    run(body)


def test_camera_limit():
    async def body():
        await service.startup()  # trial: 8 cameras
        for i in range(8):
            await create_camera_with_streams({"name": f"c{i}"}, [])
        await create_camera_with_streams({"name": "off", "enabled": False}, [])  # switched off: no slot
        await create_camera_with_streams({"name": "phone", "kind": "mobile"}, [])  # Field Streams: no slot
        with pytest.raises(HTTPException) as e:
            await create_camera_with_streams({"name": "c9"}, [])
        assert e.value.status_code == 409
        assert e.value.detail == {"code": "license_limit_reached", "limit": "cameras", "max": 8, "used": 8,
                                  "message": e.value.detail["message"]}
        assert await Camera.filter(name="c9").count() == 0
    run(body)


def test_node_limit_and_failover_flag():
    async def body():
        await service.startup()  # trial: 1 node
        assert await service.node_slot_error() is None
        await MediaNode.create(name="n1", api_url="http://10.0.0.1:7100", media_host="10.0.0.1")
        assert "1 media node" in await service.node_slot_error()
        await service.activate(key(tier=1), "admin")
        assert not service.entitlements().has(F.FAILOVER)
        await service.activate(key(tier=2), "admin")
        assert service.entitlements().has(F.FAILOVER) and await service.node_slot_error() is None
    run(body)
