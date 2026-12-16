"""Evidence export packages (docs/EVIDENCE_EXPORT_PLAN.md E1)."""

import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException
from tortoise import Tortoise

from app.auth.principal import local_admin
from app.cameras.models import Camera, CameraStream
from app.exports import packages
from app.exports.package_router import (accept_package, cancel_package, claim_package, package_complete,
                                        retry_package)
from app.exports.package_schemas import PackageClaimIn, PackageCompleteIn
from app.exports.router import claim_export, export_complete, export_fail
from app.exports.schemas import ClaimIn, CompleteIn, FailIn
from app.nodes.models import MediaNode
from app.recordings.models import ExportJob, ExportMode, ExportPackage, ExportState, PackageState, RecordingSegment
from database.config import APP_MODELS
from settings.settings import settings


def run(coro_fn):
    async def wrapper():
        await Tortoise.init(db_url="sqlite://:memory:", modules={"models": APP_MODELS})
        await Tortoise.generate_schemas()
        try:
            await coro_fn()
        finally:
            await Tortoise.close_connections()
    asyncio.run(wrapper())


# an hour boundary in local time, 3 h ago, so hour-aligned parts are easy to check
BASE = datetime.now().astimezone().replace(minute=0, second=0, microsecond=0) - timedelta(hours=3)
BASE = BASE.astimezone(timezone.utc)


async def camera(name, node, start, end, codec="h264", signature="a", chunk=timedelta(minutes=10)):
    cam = await Camera.create(name=name)
    await CameraStream.create(camera=cam, profile="main", source_url="rtsp://x/main", record=True)
    t = start
    while t < end:
        await RecordingSegment.create(id=uuid4(), camera=cam, node=node, profile="main", start_time=t,
            end_time=t + chunk, duration_ms=int(chunk.total_seconds() * 1000), size_bytes=1000, codec=codec,
            config_signature=signature, file_path=f"{t.timestamp()}.mp4", parts=[60000] * int(chunk.seconds / 60))
        t += chunk
    return cam


def test_part_windows_cut_on_local_hours():
    start = BASE + timedelta(minutes=20)
    windows = packages.part_windows(start, BASE + timedelta(hours=2, minutes=30), 60)
    assert [(a - BASE, b - BASE) for a, b in windows] == [
        (timedelta(minutes=20), timedelta(hours=1)), (timedelta(hours=1), timedelta(hours=2)),
        (timedelta(hours=2), timedelta(hours=2, minutes=30))]
    assert packages.safe_name("Gate / North #2") == "Gate_North_2" and packages.safe_name("") == "camera"


def test_plan_parts_gaps_and_codec_split():
    async def body():
        node = await MediaNode.create(name="n1", api_url="http://n1:7100", media_host="n1", state="ACTIVE")
        a = await camera("Gate", node, BASE, BASE + timedelta(hours=2))
        b = await camera("Gate", node, BASE, BASE + timedelta(minutes=30))  # same name: another folder
        await RecordingSegment.create(id=uuid4(), camera=b, node=node, profile="main",
            start_time=BASE + timedelta(minutes=30), end_time=BASE + timedelta(minutes=40), duration_ms=600000,
            size_bytes=1000, codec="h265", config_signature="b", file_path="x.mp4", parts=[60000] * 10)
        planned = await packages.plan([a.id, b.id], "main", BASE, BASE + timedelta(hours=2), ExportMode.ORIGINAL)
        ca, cb = planned["cameras"]
        assert [p["path"].split("/")[0] for p in ca["parts"]] == ["Gate", "Gate"] and cb["folder"] == f"Gate_{b.id}"
        assert len(ca["parts"]) == 2 and ca["gaps"] == []
        # camera b: hour 1 split at the codec change, hour 2 has no recording -> no part, a gap
        assert len(cb["parts"]) == 2 and cb["parts"][1]["start"] == BASE + timedelta(minutes=30)
        assert cb["gaps"] and cb["gaps"][-1]["end"] == (BASE + timedelta(hours=2)).isoformat()
        compressed = await packages.plan([b.id], "main", BASE, BASE + timedelta(hours=2), ExportMode.COMPRESSED)
        assert len(compressed["cameras"][0]["parts"]) == 1  # re-encoding: no need to split
        with pytest.raises(HTTPException):
            await packages.plan([a.id], "main", BASE, BASE + timedelta(hours=settings.EXPORT_PACKAGE_MAX_HOURS + 1),
                                ExportMode.ORIGINAL)
    run(body)


def test_package_flow_parts_then_assembly(monkeypatch):
    monkeypatch.setattr(settings, "MEDIA_AUTH", True)
    monkeypatch.setattr(settings, "MEDIA_TOKEN_SECRET", "s" * 40, raising=False)

    async def body():
        n1 = await MediaNode.create(name="n1", api_url="http://n1:7100", media_host="n1", state="ACTIVE")
        n2 = await MediaNode.create(name="n2", api_url="http://n2:7100", media_host="n2", state="ACTIVE")
        a = await camera("Gate", n1, BASE, BASE + timedelta(hours=2))
        b = await camera("Lobby", n2, BASE, BASE + timedelta(hours=1))
        planned = await packages.plan([a.id, b.id], "main", BASE, BASE + timedelta(hours=2), ExportMode.ORIGINAL)
        pkg = await packages.create(planned, reference="SIA-K FIR 02/2026", principal=local_admin(), profile="main",
                                    start=BASE, end=BASE + timedelta(hours=2), mode=ExportMode.ORIGINAL, options={})
        assert pkg.state == PackageState.QUEUED and await ExportJob.filter(package_id=pkg.id).count() == 3
        # a single export queued later is still claimed first
        single = await ExportJob.create(id=uuid4(), camera=a, node=n1, profile="main", start_time=BASE,
                                        end_time=BASE + timedelta(minutes=5), mode="original", options={})
        first = await claim_export(ClaimIn(node_id=n1.id))
        assert first["id"] == single.id and first["package_id"] is None
        for node in (n1, n1, n2):
            job = await claim_export(ClaimIn(node_id=node.id))
            assert job["package_id"] == pkg.id
            if node is n2:
                await export_fail(job["id"], FailIn(node_id=node.id, code="x", message="boom"))
            else:
                await export_complete(job["id"], CompleteIn(node_id=node.id, size_bytes=500, sha256="a" * 64,
                                                            encoder="copy", recorded_seconds=3600))
        pkg = await ExportPackage.get(id=pkg.id)
        assert pkg.state == PackageState.PARTIAL
        assert all(j.expires_at is None for j in await ExportJob.filter(package_id=pkg.id, state="READY"))
        await retry_package(pkg.id)
        job = await claim_export(ClaimIn(node_id=n2.id))
        await export_complete(job["id"], CompleteIn(node_id=n2.id, size_bytes=900, sha256="b" * 64, encoder="copy",
                                                    recorded_seconds=3600))
        pkg = await ExportPackage.get(id=pkg.id)
        assert pkg.state == PackageState.ASSEMBLING and pkg.assembler_node_id == n1.id  # holds most bytes (1000)
        claim = await claim_package(PackageClaimIn(node_id=n1.id))
        local = [f for f in claim["files"] if f["local"]]
        remote = [f for f in claim["files"] if not f["local"]]
        assert len(local) == 2 and len(remote) == 1 and remote[0]["url"].startswith("http://n2:7100/api/v1/exports/")
        assert "t=" in remote[0]["url"] and remote[0]["path"].startswith("Lobby/")
        manifest = claim["manifest"]
        assert manifest["package"]["reference"] == "SIA-K FIR 02/2026" and len(manifest["files"]) == 3
        assert {c["name"] for c in manifest["cameras"]} == {"Gate", "Lobby"}
        assert await claim_package(PackageClaimIn(node_id=n1.id)) is None  # leased
        await package_complete(pkg.id, PackageCompleteIn(node_id=n1.id, size_bytes=2400, sha256="c" * 64))
        pkg = await ExportPackage.get(id=pkg.id)
        assert pkg.state == PackageState.READY and pkg.expires_at is not None
    run(body)


def test_accept_partial_and_cancel():
    async def body():
        n1 = await MediaNode.create(name="n1", api_url="http://n1:7100", media_host="n1", state="ACTIVE")
        a = await camera("Gate", n1, BASE, BASE + timedelta(hours=2))
        planned = await packages.plan([a.id], "main", BASE, BASE + timedelta(hours=2), ExportMode.ORIGINAL)
        pkg = await packages.create(planned, reference=None, principal=local_admin(), profile="main",
                                    start=BASE, end=BASE + timedelta(hours=2), mode=ExportMode.ORIGINAL, options={})
        j1 = await claim_export(ClaimIn(node_id=n1.id))
        await export_complete(j1["id"], CompleteIn(node_id=n1.id, size_bytes=5, sha256="a" * 64, encoder="copy",
                                                   recorded_seconds=1))
        j2 = await claim_export(ClaimIn(node_id=n1.id))
        await export_fail(j2["id"], FailIn(node_id=n1.id, code="x", message="boom"))
        assert (await ExportPackage.get(id=pkg.id)).state == PackageState.PARTIAL
        await accept_package(pkg.id)
        assert (await ExportPackage.get(id=pkg.id)).state == PackageState.ASSEMBLING
        claim = await claim_package(PackageClaimIn(node_id=n1.id))
        assert len(claim["files"]) == 1 and len(claim["manifest"]["missing_parts"]) == 1
        # cancel a second package while it runs: its queued parts are cancelled too
        pkg2 = await packages.create(planned, reference=None, principal=local_admin(), profile="main",
                                     start=BASE, end=BASE + timedelta(hours=2), mode=ExportMode.ORIGINAL, options={})
        await cancel_package(pkg2.id)
        assert (await ExportPackage.get(id=pkg2.id)).state == PackageState.CANCELLED
        assert await ExportJob.filter(package_id=pkg2.id, state=ExportState.QUEUED).count() == 0
    run(body)


def test_no_recording_is_refused():
    async def body():
        n1 = await MediaNode.create(name="n1", api_url="http://n1:7100", media_host="n1", state="ACTIVE")
        a = await camera("Gate", n1, BASE, BASE)  # no segments
        planned = await packages.plan([a.id], "main", BASE, BASE + timedelta(hours=1), ExportMode.ORIGINAL)
        with pytest.raises(HTTPException) as exc:
            await packages.create(planned, reference=None, principal=local_admin(), profile="main", start=BASE,
                                  end=BASE + timedelta(hours=1), mode=ExportMode.ORIGINAL, options={})
        assert exc.value.status_code == 409
    run(body)
