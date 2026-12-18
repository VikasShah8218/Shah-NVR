"""HTTP client for the central manager's internal API + the node's in-memory runtime state."""

from dataclasses import dataclass, field
from datetime import datetime

import httpx

from settings.settings import settings


class CentralError(Exception):
    def __init__(self, status_code: int | None, message: str):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class NodeRuntime:
    node_id: int | None = None
    # camera_id -> assignment dict from central: {camera_id, camera_name, generation, streams: [...]}
    assignments: dict[int, dict] = field(default_factory=dict)
    # Wall clock of the recording schedules (IANA name or "+05:30"), sent by central with the assignments
    site_timezone: str = "UTC"
    central_online: bool = False
    last_central_contact: datetime | None = None
    mediamtx_running: bool = False
    mediamtx_version: str | None = None
    # (camera_id, profile) -> end time of the latest indexed chunk
    last_segment_end: dict[tuple[int, str], datetime] = field(default_factory=dict)
    # path name -> time we first saw it "ready" in MediaMTX
    ready_since: dict[str, datetime] = field(default_factory=dict)
    # path name -> last time its recording schedule was seen off: the "no chunks yet" grace restarts from here
    schedule_off_at: dict[str, datetime] = field(default_factory=dict)
    # Desired H5 state supplied by central. Credentials are intentionally absent.
    onvif_server_config: dict = field(default_factory=lambda: {
        "enabled": False, "discovery_name": "Shah-NVR", "location": None,
    })
    # Supplied by central so MediaMTX offers both LAN and configured public ICE hosts.
    webrtc_additional_hosts: list[str] = field(default_factory=list)
    # Runtime settings from central's UI (docs/ESSI-Service-doc/60_RUNTIME_SETTINGS_PLAN.md): extra PEM certificates
    # trusted for ENS downloads, on top of EXTVIDEO_CA_FILE. Version 0 = nothing received yet.
    runtime_version: int = 0
    extvideo_ca_pems: list[str] = field(default_factory=list)

    def generation_for(self, camera_id: int) -> int:
        a = self.assignments.get(camera_id)
        return int(a["generation"]) if a else 0


runtime = NodeRuntime()


class CentralClient:
    def __init__(self) -> None:
        self._client = httpx.AsyncClient(
            base_url=settings.CENTRAL_URL.rstrip("/"), timeout=settings.CENTRAL_TIMEOUT_SECONDS,
            event_hooks={"request": [self._sign]},
        )

    @staticmethod
    async def _sign(request: httpx.Request) -> None:
        """Every call to central is signed with this node's key (docs/NODE_AUTH_PLAN.md)."""
        from app.nodeauth import service as nodeauth

        nodeauth.sign_request(request, runtime.node_id)

    async def close(self) -> None:
        await self._client.aclose()

    async def _request(self, method: str, url: str, **kwargs):
        try:
            resp = await self._client.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            runtime.central_online = False
            raise CentralError(None, f"central unreachable: {exc!r}") from exc
        runtime.central_online = True
        if resp.status_code in (401, 403) and resp.headers.get("x-node-auth-error"):
            from app.nodeauth import service as nodeauth

            nodeauth.on_central_refused(resp.headers.get("x-node-auth-error"), resp.text)
        if resp.status_code >= 400:
            raise CentralError(resp.status_code, f"{method} {url} -> {resp.status_code}: {resp.text[:300]}")
        return resp.json() if resp.content else None

    async def register(self, payload: dict) -> dict:
        return await self._request("POST", "/internal/v1/nodes/register", json=payload)

    async def heartbeat(self, node_id: int, payload: dict) -> dict:
        return await self._request("POST", f"/internal/v1/nodes/{node_id}/heartbeat", json=payload)

    async def assignments(self, node_id: int) -> dict:
        return await self._request("GET", f"/internal/v1/nodes/{node_id}/assignments")

    async def stream_status(self, node_id: int, items: list[dict]) -> None:
        await self._request("POST", f"/internal/v1/nodes/{node_id}/stream-status", json={"items": items})

    async def upload_segments(self, node_id: int, items: list[dict]) -> dict:
        return await self._request("POST", "/internal/v1/recordings/segments", json={"node_id": node_id, "items": items})

    async def event_windows(self, node_id: int, since: str | None) -> dict:
        return await self._request("GET", f"/internal/v1/nodes/{node_id}/events",
                                   params={"since": since} if since else None)

    async def upload_events(self, node_id: int, items: list[dict]) -> dict:
        return await self._request("POST", f"/internal/v1/nodes/{node_id}/events", json={"items": items})

    async def pending_deletions(self, node_id: int, limit: int = 500) -> list[dict]:
        return await self._request("GET", f"/internal/v1/nodes/{node_id}/deletions", params={"limit": limit})

    async def confirm_deleted(self, node_id: int, ids: list[str]) -> None:
        await self._request("POST", f"/internal/v1/nodes/{node_id}/deleted", json={"ids": ids})

    async def claim_backfill(self, node_id: int) -> dict | None:
        return await self._request("POST", "/internal/v1/backfill/claim", json={"node_id": node_id})

    async def backfill_progress(self, job_id: str, node_id: int, state: str, progress: float) -> None:
        await self._request("POST", f"/internal/v1/backfill/{job_id}/progress",
                            json={"node_id": node_id, "state": state, "progress_percent": progress})

    async def backfill_complete(self, job_id: str, node_id: int, seconds: float, size: int, partial: bool) -> None:
        await self._request("POST", f"/internal/v1/backfill/{job_id}/complete", json={
            "node_id": node_id, "imported_seconds": seconds, "imported_bytes": size, "partial": partial,
        })

    async def backfill_fail(self, job_id: str, node_id: int, code: str, message: str) -> None:
        await self._request("POST", f"/internal/v1/backfill/{job_id}/fail",
                            json={"node_id": node_id, "code": code, "message": message[:512]})

    async def claim_export(self, node_id: int) -> dict | None:
        return await self._request("POST", "/internal/v1/exports/claim", json={"node_id": node_id})

    async def export_progress(self, job_id: str, node_id: int, state: str, progress: float) -> dict:
        return await self._request("POST", f"/internal/v1/exports/{job_id}/progress", json={
            "node_id": node_id, "state": state, "progress_percent": progress,
        })

    async def export_complete(self, job_id: str, node_id: int, size: int, sha256: str,
                              encoder: str, recorded_seconds: float) -> None:
        await self._request("POST", f"/internal/v1/exports/{job_id}/complete", json={
            "node_id": node_id, "size_bytes": size, "sha256": sha256,
            "encoder": encoder, "recorded_seconds": recorded_seconds,
        })

    async def export_fail(self, job_id: str, node_id: int, code: str, message: str) -> None:
        await self._request("POST", f"/internal/v1/exports/{job_id}/fail", json={
            "node_id": node_id, "code": code, "message": message[:512],
        })

    # ---------------------------------------------------------------- evidence export packages (E1)
    async def package_claim(self, node_id: int) -> dict | None:
        return await self._request("POST", "/internal/v1/export-packages/claim", json={"node_id": node_id})

    async def package_progress(self, package_id: str, node_id: int, progress: float) -> dict:
        return await self._request("POST", f"/internal/v1/export-packages/{package_id}/progress",
                                   json={"node_id": node_id, "progress_percent": progress})

    async def package_complete(self, package_id: str, node_id: int, size: int, sha256: str) -> None:
        await self._request("POST", f"/internal/v1/export-packages/{package_id}/complete",
                            json={"node_id": node_id, "size_bytes": size, "sha256": sha256})

    async def package_fail(self, package_id: str, node_id: int, message: str) -> None:
        await self._request("POST", f"/internal/v1/export-packages/{package_id}/fail",
                            json={"node_id": node_id, "message": message[:512]})

    # ---------------------------------------------------------------- External Video Store
    async def extvideo_claim(self, node_id: int, free_bytes: int | None) -> dict | None:
        return await self._request("POST", "/internal/v1/extvideo/claim", json={"node_id": node_id,
                                                                              "free_bytes": free_bytes})

    async def extvideo_progress(self, item_id: str, node_id: int, received_bytes: int) -> None:
        await self._request("POST", f"/internal/v1/extvideo/{item_id}/progress",
                            json={"node_id": node_id, "received_bytes": received_bytes})

    async def extvideo_complete(self, item_id: str, node_id: int, **fields) -> None:
        await self._request("POST", f"/internal/v1/extvideo/{item_id}/complete", json={"node_id": node_id, **fields})

    async def extvideo_fail(self, item_id: str, node_id: int, message: str, retryable: bool = True) -> dict:
        return await self._request("POST", f"/internal/v1/extvideo/{item_id}/fail",
                                   json={"node_id": node_id, "message": message[:255], "retryable": retryable})

    async def extvideo_deletions(self, node_id: int) -> list[dict]:
        return await self._request("GET", "/internal/v1/extvideo/deletions", params={"node_id": node_id}) or []

    async def extvideo_deleted(self, item_id: str, node_id: int) -> None:
        await self._request("POST", f"/internal/v1/extvideo/{item_id}/deleted", json={"node_id": node_id})

    # ---------------------------------------------------------------- Field Streams clip uploads
    async def field_received(self, upload_id: str, node_id: int, received_bytes: int) -> None:
        await self._request("POST", f"/internal/v1/field/uploads/{upload_id}/received",
                            json={"node_id": node_id, "received_bytes": received_bytes})

    async def field_complete(self, upload_id: str, node_id: int, **fields) -> None:
        await self._request("POST", f"/internal/v1/field/uploads/{upload_id}/complete",
                            json={"node_id": node_id, **fields})

    async def field_fail(self, upload_id: str, node_id: int, message: str) -> None:
        await self._request("POST", f"/internal/v1/field/uploads/{upload_id}/fail",
                            json={"node_id": node_id, "message": message[:255]})


central = CentralClient()
