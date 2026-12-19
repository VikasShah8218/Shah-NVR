"""The node reports the product version (docs/VERSIONING_PLAN.md V1); the reader itself is tested in central_manager."""

import asyncio

from app.node import services
from app.node.models import KeyValue
from app.nodeauth import service as nodeauth
from app.onvif_server import soap
from utilities.version import BUILD


def test_register_sends_version_and_commit(monkeypatch):
    sent = {}

    async def register(payload):
        sent.update(payload)
        return {"node_id": 7, "state": "READY"}

    async def nothing(*args, **kwargs):
        return None

    monkeypatch.setattr(services.central, "register", register)
    monkeypatch.setattr(KeyValue, "set_value", nothing)
    monkeypatch.setattr(nodeauth, "drop_key", nothing)
    monkeypatch.setattr(services.runtime, "node_id", None)
    assert asyncio.run(services.register())
    assert sent["version"] == BUILD.full and len(sent["version"]) <= 64  # central's column


def test_onvif_firmware_version():
    reply = soap._device("GetDeviceInformation")
    assert reply.findtext(f"{{{soap.TDS}}}FirmwareVersion") == BUILD.version


def test_api_docs_version():
    import main

    assert main.app.version == BUILD.version
