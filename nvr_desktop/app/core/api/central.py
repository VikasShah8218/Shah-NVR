"""Central manager API client: one method per endpoint the desktop app uses.

Blocking (httpx) by design: stores call these through app/core/tasks.py::run_task, which runs them
on a worker thread, so the UI thread never waits on the network.
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Protocol
from urllib.parse import quote, urlencode

import httpx

from app.core.api.errors import ApiError, raise_for_response
from app.core.version import BUILD
from app.core.api.encoder_models import EncoderChange, EncoderHistory, EncoderState
from app.core.api.models import (
    Assignment,
    AssignmentHistory,
    BackfillConfig,
    BackfillJob,
    BackfillProbe,
    Bookmark,
    ExportJob,
    GroupDetail,
    Camera,
    CameraEventsProbe,
    CameraAlert,
    CameraGroup,
    CameraOption,
    ClusterHealth,
    CsvImportResult,
    HierarchySchema,
    HierarchyTemplate,
    LocationDetail,
    LocationNode,
    Placement,
    SchemaPlan,
    LiveInfo,
    MediaNode,
    NvrEvent,
    OnvifClock,
    OnvifDeviceState,
    OnvifDiscovered,
    OnvifProbe,
    OnvifServer,
    PtzResult,
    PtzState,
    RecordingSchedule,
    SiteTime,
    StorageVolume,
    Timeline,
)
from settings.settings import settings


def _page(body: dict, model) -> tuple[list, int]:
    """(rows of one page, total rows) from a paged list response `{items, total, limit, offset}`."""
    return [model.model_validate(row) for row in body["items"]], body["total"]


def _clean(params: dict) -> dict:
    """Drop empty filters so the server applies its defaults."""
    return {k: v for k, v in params.items() if v is not None and v != ""}


def _scope(group_id: int | None, ungrouped: bool, recursive: bool, location_node_id: int | None = None,
           location_direct: bool = False, unplaced: bool = False) -> dict:
    """Camera group filter (directly in a group, its whole subtree, no group) and location filter (at a location and
    everything below it, only on the location itself, on no location)."""
    return {"group_id": group_id, "ungrouped": True if ungrouped else None,
            "recursive": True if recursive and group_id is not None else None,
            "location_node_id": location_node_id,
            "location_direct": True if location_direct and location_node_id is not None else None,
            "unplaced": True if unplaced else None}


class TokenSource(Protocol):
    """The sign-in session (app/core/auth/session.py::AuthSession); None when the client has none."""

    def token(self) -> str | None: ...
    def valid_token(self) -> str | None: ...
    def refresh_after_expired(self, stale: str | None) -> str: ...
    def report(self, code: str | None) -> None: ...


class CentralApi:
    def __init__(self, base_url: str, auth: TokenSource | None = None):
        self.base_url = base_url.rstrip("/")
        self.auth = auth
        self._http = httpx.Client(base_url=self.base_url, timeout=settings.HTTP_TIMEOUT_SECONDS)

    def close(self) -> None:
        self._http.close()

    # H2: no automatic retries, especially after an uncertain camera write.
    @staticmethod
    def _encoder_path(camera_id: int, profile: str) -> str:
        return f"/api/v1/cameras/{camera_id}/streams/{quote(profile, safe='')}/encoder"

    def encoder(self, camera_id: int, profile: str) -> EncoderState:
        return EncoderState.model_validate(self._request("GET", self._encoder_path(camera_id, profile), timeout=75))

    def encoder_mapping(self, camera_id: int, profile: str, token: str) -> EncoderState:
        return EncoderState.model_validate(self._request("PUT", self._encoder_path(camera_id, profile) + "/mapping",
                                                       json={"profile_token": token}, timeout=75))

    def encoder_check(self, camera_id: int, profile: str, body: dict) -> EncoderState:
        return EncoderState.model_validate(self._request("POST", self._encoder_path(camera_id, profile) + "/check",
                                                       json=body, timeout=75))

    def encoder_apply(self, camera_id: int, profile: str, body: dict) -> EncoderChange:
        # Central performs a 60s preflight followed by a bounded 100s apply/readback.
        return EncoderChange.model_validate(self._request("PUT", self._encoder_path(camera_id, profile),
                                                        json=body, timeout=190))

    def encoder_history(self, camera_id: int, profile: str) -> EncoderHistory:
        return EncoderHistory.model_validate(self._request("GET", self._encoder_path(camera_id, profile) + "/history"))

    def encoder_recovery(self, camera_id: int, profile: str) -> dict:
        return self._request("GET", self._encoder_path(camera_id, profile) + "/recovery")

    def encoder_resolve(self, camera_id: int, profile: str) -> dict:
        return self._request("POST", self._encoder_path(camera_id, profile) + "/resolve", timeout=75)

    # ------------------------------------------------------------------ plumbing
    def _send(self, method: str, path: str, token: str | None, kwargs: dict) -> httpx.Response:
        headers = dict(kwargs.pop("headers", None) or {})
        headers.setdefault("X-Client-Version", BUILD.full)  # docs/V2_COMPAT_PLAN.md: central notes too-old apps
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            return self._http.request(method, path, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            raise ApiError(0, f"Central manager unreachable ({self.base_url})") from exc

    def _request(self, method: str, path: str, *, raw: bool = False, **kwargs):
        """One call. With a sign-in session: Bearer token; an expired token is refreshed once and the call repeated
        (safe for writes too: central's guard refuses before the handler runs); other 401s end the session."""
        response = self._exchange(method, path, **kwargs)
        raise_for_response(response)
        if raw:
            return response
        return response.json() if response.content else None

    def passthrough(self, method: str, path: str, content_type: str = "", body: str = "") -> tuple[int, str, str]:
        """A call for the embedded map page (docs/DESKTOP_MAP_PLAN.md D3): the page's own request, sent with this
        session; the answer as it is (status, content type, text), errors included. Status 0 = not reachable.
        Only central API paths."""
        if method not in ("GET", "POST", "PUT", "PATCH", "DELETE") or not path.startswith("/api/v1/") or ".." in path:
            return 400, "application/json", '{"detail": "Not allowed from the map page"}'
        kwargs: dict = {}
        if body and method != "GET":
            kwargs["content"] = body.encode("utf-8")
            kwargs["headers"] = {"Content-Type": content_type or "application/json"}
        try:
            response = self._exchange(method, path, **kwargs)
        except ApiError:
            return 0, "", ""
        return response.status_code, response.headers.get("Content-Type", ""), response.text

    def _exchange(self, method: str, path: str, **kwargs) -> httpx.Response:
        """Send with the session's token (refresh once on token_expired, report other 401s); no status check."""
        token = self.auth.token() if self.auth else None
        response = self._send(method, path, token, dict(kwargs))
        code = response.headers.get("X-Auth-Error")
        if response.status_code == 401 and self.auth:
            if code == "token_expired":
                token = self.auth.refresh_after_expired(token)
                response = self._send(method, path, token, dict(kwargs))
                code = response.headers.get("X-Auth-Error")
            if response.status_code == 401:
                self.auth.report(code)
        elif response.status_code == 503 and code == "auth_syncing":  # central just started: one short retry
            time.sleep(1.5)
            response = self._send(method, path, token, dict(kwargs))
        return response

    # ------------------------------------------------------------------ system
    def ping(self) -> dict:
        return self._request("GET", "/")

    def cluster_health(self) -> ClusterHealth:
        return ClusterHealth.model_validate(self._request("GET", "/api/v1/cluster/health"))

    # ------------------------------------------------------------------ cameras
    def cameras(self, *, q: str | None = None, enabled: bool | None = None, node_id: int | None = None,
                status: str | None = None, limit: int = 50, offset: int = 0, group_id: int | None = None,
                ungrouped: bool = False, recursive: bool = False, location_node_id: int | None = None,
                location_direct: bool = False, unplaced: bool = False) -> tuple[list[Camera], int]:
        """One page of full camera rows, ordered by name. Returns (cameras, total)."""
        params = _clean({"q": (q or "").strip(), "enabled": enabled, "node_id": node_id, "status": status,
                         "limit": limit, "offset": offset,
                         **_scope(group_id, ungrouped, recursive, location_node_id, location_direct, unplaced)})
        return _page(self._request("GET", "/api/v1/cameras", params=params), Camera)

    def cameras_by_ids(self, ids: list[int]) -> list[Camera]:
        """Full rows for just these cameras (live tiles, the picked playback camera). At most 200."""
        ids = sorted(set(ids))[:200]
        if not ids:
            return []
        return _page(self._request("GET", "/api/v1/cameras", params={"ids": ",".join(map(str, ids)),
                                                                     "limit": 200}), Camera)[0]

    def camera_options(self, *, q: str | None = None, enabled: bool | None = None, node_id: int | None = None,
                       limit: int = 50, offset: int = 0, group_id: int | None = None, ungrouped: bool = False,
                       recursive: bool = False, location_node_id: int | None = None, location_direct: bool = False,
                       unplaced: bool = False, ids: list[int] | None = None,
                       online: bool = False) -> tuple[list[CameraOption], int]:
        """Small searchable camera rows for pickers, the live sidebar and the group tree. Returns (rows, total).
        `ids`: only these cameras (max 200); `online`: only cameras with a stream that is up (camera tour)."""
        params = _clean({"q": (q or "").strip(), "enabled": enabled, "node_id": node_id, "limit": limit,
                         "offset": offset, "ids": ",".join(map(str, ids)) if ids else None,
                         "online": True if online else None,
                         **_scope(group_id, ungrouped, recursive, location_node_id, location_direct, unplaced)})
        return _page(self._request("GET", "/api/v1/cameras/options", params=params), CameraOption)

    # ------------------------------------------------------------------ location hierarchy (20_HIERARCHY_PLAN.md)
    def hierarchy_schema(self) -> HierarchySchema:
        return HierarchySchema.model_validate(self._request("GET", "/api/v1/hierarchy/schema"))

    def put_hierarchy_schema(self, text: str, dry_run: bool) -> SchemaPlan:
        """Upload the levels as the text of a YAML / JSON file. dry_run: only report the changes (and errors)."""
        return SchemaPlan.model_validate(self._request("PUT", "/api/v1/hierarchy/schema", params={"dry_run": dry_run},
                                                       json={"text": text}))

    def hierarchy_templates(self) -> list[HierarchyTemplate]:
        return [HierarchyTemplate.model_validate(t) for t in self._request("GET", "/api/v1/hierarchy/templates")]

    def locations(self, parent_id: int | None = None, limit: int = 50, offset: int = 0) -> tuple[list[LocationNode], int]:
        """Children of one location (None = the top level). Returns (rows, total)."""
        params = _clean({"parent_id": parent_id, "limit": limit, "offset": offset})
        return _page(self._request("GET", "/api/v1/hierarchy/nodes", params=params), LocationNode)

    def location(self, node_id: int) -> LocationDetail:
        return LocationDetail.model_validate(self._request("GET", f"/api/v1/hierarchy/nodes/{node_id}"))

    def location_search(self, q: str = "", level: str | None = None, limit: int = 20,
                        offset: int = 0) -> tuple[list[LocationNode], int]:
        """Locations whose name contains `q` (or whose code is `q`), on one level (key) or all."""
        params = _clean({"q": (q or "").strip(), "level": level, "limit": limit, "offset": offset})
        return _page(self._request("GET", "/api/v1/hierarchy/nodes/search", params=params), LocationNode)

    def create_location(self, body: dict) -> LocationDetail:
        """{parent_id, name, code, lat, lon, attrs}: the level follows from the parent."""
        return LocationDetail.model_validate(self._request("POST", "/api/v1/hierarchy/nodes", json=body))

    def update_location(self, node_id: int, body: dict) -> LocationDetail:
        return LocationDetail.model_validate(self._request("PATCH", f"/api/v1/hierarchy/nodes/{node_id}", json=body))

    def delete_location(self, node_id: int, subtree: bool = False) -> dict:
        """{nodes, cameras_moved}. Cameras move up to the parent location; they are never deleted."""
        return self._request("DELETE", f"/api/v1/hierarchy/nodes/{node_id}", params={"subtree": subtree})

    def assign_location(self, camera_ids: list[int], node_id: int | None) -> int:
        """Put cameras on a location (None = take them off the tree), at most 500. Returns how many."""
        body = {"camera_ids": sorted(set(camera_ids))[:500], "node_id": node_id}
        return self._request("POST", "/api/v1/hierarchy/placements/assign", json=body)["updated"]

    def set_placement(self, camera_id: int, body: dict) -> Placement | None:
        """{node_id, lat, lon, heading}; all empty = remove the placement."""
        result = self._request("PUT", f"/api/v1/cameras/{camera_id}/placement", json=body)
        return Placement.model_validate(result) if result else None

    def import_csv(self, kind: str, csv: str, dry_run: bool) -> CsvImportResult:
        """kind: nodes | placements. dry_run: the full import, rolled back, so the report is exact."""
        path = "/api/v1/hierarchy/nodes/import" if kind == "nodes" else "/api/v1/hierarchy/placements/import"
        return CsvImportResult.model_validate(self._request("POST", path, json={"csv": csv, "dry_run": dry_run},
                                                            timeout=300))

    def export_csv(self, kind: str) -> str:
        path = "/api/v1/hierarchy/nodes/export" if kind == "nodes" else "/api/v1/hierarchy/placements/export"
        return self._request("GET", path, raw=True, timeout=120).content.decode("utf-8-sig")

    # ------------------------------------------------------------------ camera groups (lazy tree)
    def groups(self, parent_id: int | None = None, limit: int = 50, offset: int = 0) -> tuple[list[CameraGroup], int]:
        """Direct sub-groups of one group (None = the top level). Returns (rows, total)."""
        params = _clean({"parent_id": parent_id, "limit": limit, "offset": offset})
        return _page(self._request("GET", "/api/v1/groups", params=params), CameraGroup)

    def group(self, group_id: int) -> GroupDetail:
        return GroupDetail.model_validate(self._request("GET", f"/api/v1/groups/{group_id}"))

    def group_search(self, q: str, limit: int = 20, offset: int = 0) -> tuple[list[CameraGroup], int]:
        params = {"q": q.strip(), "limit": limit, "offset": offset}
        return _page(self._request("GET", "/api/v1/groups/search", params=params), CameraGroup)

    def create_group(self, name: str, description: str | None = None, parent_id: int | None = None) -> GroupDetail:
        body = {"name": name, "description": description, "parent_id": parent_id}
        return GroupDetail.model_validate(self._request("POST", "/api/v1/groups", json=body))

    def update_group(self, group_id: int, body: dict) -> GroupDetail:
        """Send only the keys to change; `{"parent_id": None}` moves the group to the top level."""
        return GroupDetail.model_validate(self._request("PATCH", f"/api/v1/groups/{group_id}", json=body))

    def delete_group(self, group_id: int, move_children: bool = False) -> None:
        params = {"move_children": "parent"} if move_children else None
        self._request("DELETE", f"/api/v1/groups/{group_id}", params=params)

    def assign_cameras(self, camera_ids: list[int], group_id: int | None) -> int:
        """Move cameras into a group (None = out of every group), at most 500. Returns how many changed."""
        body = {"camera_ids": sorted(set(camera_ids))[:500], "group_id": group_id}
        return self._request("POST", "/api/v1/groups/assign", json=body)["updated"]

    # ------------------------------------------------------------------ recording schedules
    def schedules(self) -> list[RecordingSchedule]:
        return [RecordingSchedule.model_validate(x) for x in self._request("GET", "/api/v1/schedules")]

    def site_time(self) -> SiteTime:
        return SiteTime.model_validate(self._request("GET", "/api/v1/schedules/site-time"))

    def create_schedule(self, body: dict) -> RecordingSchedule:
        return RecordingSchedule.model_validate(self._request("POST", "/api/v1/schedules", json=body))

    def update_schedule(self, schedule_id: int, body: dict) -> RecordingSchedule:
        return RecordingSchedule.model_validate(self._request("PUT", f"/api/v1/schedules/{schedule_id}", json=body))

    def delete_schedule(self, schedule_id: int) -> None:
        self._request("DELETE", f"/api/v1/schedules/{schedule_id}")

    def apply_schedule(self, mode: str, schedule_id: int | None = None, camera_ids: list[int] | None = None,
                       group_id: int | None = None, include_subgroups: bool = True, events: dict | None = None) -> int:
        """Set the recording mode of listed cameras and/or a whole group. Returns how many cameras changed.
        `events` = {pre, post, marking} sets the event settings too (left out = unchanged)."""
        body = {"mode": mode, "schedule_id": schedule_id if mode == "schedule" else None,
                "camera_ids": sorted(set(camera_ids or [])), "group_id": group_id, "include_subgroups": include_subgroups}
        if events:
            body.update(event_pre_seconds=int(events["pre"]), event_post_seconds=int(events["post"]),
                        event_marking=bool(events["marking"]))
        return self._request("POST", "/api/v1/schedules/apply", json=body)["updated"]

    def alerts(self, *, level: str | None = None, limit: int = 10, offset: int = 0) -> tuple[list[CameraAlert], int, dict]:
        """Camera alerts built by central, danger first. Returns (rows, total, {"danger": n, "warning": n})."""
        body = self._request("GET", "/api/v1/cluster/alerts", params=_clean({"level": level, "limit": limit,
                                                                              "offset": offset}))
        rows, total = _page(body, CameraAlert)
        return rows, total, body["counts"]

    def camera(self, camera_id: int) -> Camera:
        return Camera.model_validate(self._request("GET", f"/api/v1/cameras/{camera_id}"))

    def create_camera(self, body: dict) -> Camera:
        return Camera.model_validate(self._request("POST", "/api/v1/cameras", json=body))

    def update_camera(self, camera_id: int, body: dict) -> Camera:
        return Camera.model_validate(self._request("PATCH", f"/api/v1/cameras/{camera_id}", json=body))

    def delete_camera(self, camera_id: int) -> None:
        self._request("DELETE", f"/api/v1/cameras/{camera_id}")

    def add_stream(self, camera_id: int, body: dict) -> None:
        self._request("POST", f"/api/v1/cameras/{camera_id}/streams", json=body)

    def update_stream(self, camera_id: int, profile: str, body: dict) -> None:
        self._request("PATCH", f"/api/v1/cameras/{camera_id}/streams/{profile}", json=body)

    def delete_stream(self, camera_id: int, profile: str) -> None:
        self._request("DELETE", f"/api/v1/cameras/{camera_id}/streams/{profile}")

    def live(self, camera_id: int, access: str = "lan") -> LiveInfo:
        return LiveInfo.model_validate(self._request(
            "GET", f"/api/v1/cameras/{camera_id}/live", params={"access": access},
        ))

    def media_token(self, camera_ids: list[int] | str) -> str | None:
        """Signed token for node URLs the app builds itself (thumbnails, chunk downloads); None while the server's
        MEDIA_AUTH is off (40_EXTERNAL_STREAM_API_PLAN.md §7)."""
        ids = camera_ids if isinstance(camera_ids, str) else ",".join(str(i) for i in sorted(set(camera_ids)))
        return self._request("GET", "/api/v1/media/token", params={"camera_ids": ids}).get("token")

    def timeline(self, camera_id: int, profile: str, start: datetime, end: datetime) -> Timeline:
        params = {"profile": profile, "start": start.isoformat(), "end": end.isoformat()}
        return Timeline.model_validate(self._request("GET", f"/api/v1/cameras/{camera_id}/recordings", params=params))

    def playlist_url(self, camera_id: int, profile: str, start: datetime, end: datetime,
                     access: str = "lan", audio: bool = False, trick: bool = False, fill_gaps: bool = False) -> str:
        """`fill_gaps`: for our libmpv player (playlist time = real time, so seeks past a recording gap land right);
        not for VLC links. `trick`: keyframes only (fast playback / scrubbing)."""
        params = {"profile": profile, "start": start.isoformat(), "end": end.isoformat(), "access": access}
        if trick:
            params["trick"] = "true"
        if fill_gaps:
            params["fill_gaps"] = "true"
        query = urlencode(params)
        media = "audio.m3u8" if audio else "index.m3u8"
        return f"{self.base_url}/api/v1/playback/{camera_id}/{media}?{query}"

    # ------------------------------------------------------------------ H3 PTZ
    def ptz_open(self, camera_id: int, profile: str) -> PtzState:
        path = f"/api/v1/cameras/{camera_id}/streams/{quote(profile, safe='')}/ptz"
        return PtzState.model_validate(self._request("POST", path, timeout=60))

    def ptz_command(self, camera_id: int, profile: str, body: dict) -> PtzResult:
        path = f"/api/v1/cameras/{camera_id}/streams/{quote(profile, safe='')}/ptz/command"
        return PtzResult.model_validate(self._request("POST", path, json=body, timeout=60))

    def ptz_session(self, camera_id: int, profile: str, access: str = "lan") -> dict:
        """Mint a direct-to-node PTZ WebSocket session. Returns the PtzState fields plus ws_url."""
        path = f"/api/v1/cameras/{camera_id}/streams/{quote(profile, safe='')}/ptz/session"
        return self._request("POST", path, params={"access": access}, timeout=60)

    # ------------------------------------------------------------------ L3 backfill
    def backfill(self, camera_id: int) -> BackfillConfig:
        return BackfillConfig.model_validate(self._request("GET", f"/api/v1/cameras/{camera_id}/backfill"))

    def backfill_probe(self, camera_id: int) -> BackfillProbe:
        return BackfillProbe.model_validate(self._request(
            "POST", f"/api/v1/cameras/{camera_id}/backfill/probe", timeout=60,
        ))

    def update_backfill(self, camera_id: int, body: dict) -> BackfillConfig:
        return BackfillConfig.model_validate(self._request(
            "PATCH", f"/api/v1/cameras/{camera_id}/backfill", json=body,
        ))

    def backfill_jobs(self, camera_id: int, limit: int = 10, offset: int = 0) -> tuple[list[BackfillJob], int]:
        body = self._request("GET", f"/api/v1/cameras/{camera_id}/backfill/jobs",
                             params={"limit": limit, "offset": offset})
        return _page(body, BackfillJob)

    def create_backfill_job(self, camera_id: int, body: dict) -> BackfillJob:
        return BackfillJob.model_validate(self._request(
            "POST", f"/api/v1/cameras/{camera_id}/backfill/jobs", json=body,
        ))

    # ------------------------------------------------------------------ recording exports
    def exports(self, camera_id: int, limit: int = 5, offset: int = 0) -> tuple[list[ExportJob], int]:
        body = self._request("GET", "/api/v1/exports", params={"camera_id": camera_id, "limit": limit, "offset": offset})
        return _page(body, ExportJob)

    def create_export(self, body: dict) -> ExportJob:
        return ExportJob.model_validate(self._request("POST", "/api/v1/exports", json=body))

    def cancel_export(self, export_id: str) -> ExportJob:
        return ExportJob.model_validate(self._request("POST", f"/api/v1/exports/{export_id}/cancel"))

    def export_download_url(self, export_id: str, access: str = "lan") -> str:
        return f"{self.base_url}/api/v1/exports/{export_id}/download?{urlencode({'access': access})}"

    # ------------------------------------------------------------------ evidence export packages (EVIDENCE_EXPORT_PLAN E1)
    def export_packages(self, limit: int = 25, offset: int = 0) -> tuple[list[dict], int]:
        body = self._request("GET", "/api/v1/export-packages", params={"limit": limit, "offset": offset})
        return body["items"], body["total"]

    def export_package(self, package_id: str) -> dict:
        return self._request("GET", f"/api/v1/export-packages/{quote(package_id, safe='')}")

    def export_package_estimate(self, body: dict) -> dict:
        return self._request("POST", "/api/v1/export-packages/estimate", json=body)

    def export_package_create(self, body: dict) -> dict:
        return self._request("POST", "/api/v1/export-packages", json=body)

    def export_package_action(self, package_id: str, action: str) -> dict:
        if action not in ("cancel", "retry", "accept"):
            raise ValueError(action)
        return self._request("POST", f"/api/v1/export-packages/{quote(package_id, safe='')}/{action}")

    def evidence_public_key(self) -> dict:
        """{algorithm, public_key_pem, fingerprint}: the key central signs evidence packages with (E2)."""
        return self._request("GET", "/api/v1/export-packages/public-key")

    # ------------------------------------------------------------------ license (docs/LICENSING_PLAN.md L5)
    def version(self) -> dict:
        """Version, commit and start time of the running central manager."""
        return self._request("GET", "/api/v1/version")

    def license(self) -> dict:
        """State, tier, limits + usage, features, machine code of this install."""
        return self._request("GET", "/api/v1/license")

    def license_activate(self, key: str) -> dict:
        return self._request("POST", "/api/v1/license", json={"key": key})

    def license_remove(self) -> dict:
        return self._request("DELETE", "/api/v1/license")

    def export_package_download_url(self, package_id: str, access: str = "lan") -> str:
        return (f"{self.base_url}/api/v1/export-packages/{quote(package_id, safe='')}/download?"
                f"{urlencode({'access': access})}")

    def auth_headers(self) -> dict:
        """Authorization header for a download made outside this client (worker thread: may refresh first)."""
        token = self.auth.valid_token() if self.auth else None
        return {"Authorization": f"Bearer {token}"} if token else {}

    # ------------------------------------------------------------------ events
    def events(self, *, camera_id: int | None = None, types: list[str] | None = None, start: datetime | None = None,
               end: datetime | None = None, order: str = "desc", limit: int = 200,
               offset: int = 0, group: str | None = None, q: str | None = None) -> tuple[list[NvrEvent], int]:
        """Events overlapping [start, end) (open ones too), newest first by default. Returns (events, total)."""
        params: dict = {"order": order, "limit": limit}
        if offset:
            params["offset"] = offset
        if camera_id:
            params["camera_id"] = camera_id
        if types:
            params["type"] = ",".join(types)
        if group:
            params["group"] = group  # camera | analytics | operator
        if q:
            params["q"] = q[:64]  # label contains (rule, object)
        if start is not None:
            params["start"] = start.isoformat()
        if end is not None:
            params["end"] = end.isoformat()
        return _page(self._request("GET", "/api/v1/events", params=params), NvrEvent)

    def create_event(self, camera_id: int, body: dict) -> NvrEvent:
        return NvrEvent.model_validate(self._request("POST", f"/api/v1/cameras/{camera_id}/events", json=body))

    def end_event(self, event_id: int) -> NvrEvent:
        return NvrEvent.model_validate(self._request("POST", f"/api/v1/events/{event_id}/end"))

    def delete_event(self, event_id: int) -> None:
        self._request("DELETE", f"/api/v1/events/{event_id}")

    # ------------------------------------------------------------------ bookmarks
    def bookmarks(self, *, camera_id: int | None = None, profile: str | None = None, q: str | None = None,
                  start: datetime | None = None, end: datetime | None = None, order: str = "asc",
                  limit: int = 200, offset: int = 0) -> tuple[list[Bookmark], int]:
        """Search bookmarks. `start`/`end` = overlap with the window; `profile` also matches camera-wide ones.
        Returns (bookmarks, total)."""
        params: dict = {"order": order, "limit": limit}
        if offset:
            params["offset"] = offset
        if camera_id:
            params["camera_id"] = camera_id
        if profile:
            params["profile"] = profile
        if q and q.strip():
            params["q"] = q.strip()
        if start is not None:
            params["start"] = start.isoformat()
        if end is not None:
            params["end"] = end.isoformat()
        return _page(self._request("GET", "/api/v1/bookmarks", params=params), Bookmark)

    def create_bookmark(self, body: dict) -> Bookmark:
        return Bookmark.model_validate(self._request("POST", "/api/v1/bookmarks", json=body))

    def update_bookmark(self, bookmark_id: int, body: dict) -> Bookmark:
        return Bookmark.model_validate(self._request("PATCH", f"/api/v1/bookmarks/{bookmark_id}", json=body))

    def delete_bookmark(self, bookmark_id: int) -> None:
        self._request("DELETE", f"/api/v1/bookmarks/{bookmark_id}")

    # ------------------------------------------------------------------ ONVIF H1
    def onvif_discover(self, node_id: int | None = None, seconds: float = 3.0) -> list[OnvifDiscovered]:
        body = {"node_id": node_id, "seconds": seconds}
        rows = self._request("POST", "/api/v1/onvif/discover", json=body, timeout=seconds + 15)
        return [OnvifDiscovered.model_validate(row) for row in rows]

    def onvif_probe(self, body: dict) -> OnvifProbe:
        return OnvifProbe.model_validate(
            self._request("POST", "/api/v1/onvif/probe", json=body, timeout=60)
        )

    def onvif_snapshot(self, body: dict) -> bytes:
        response = self._request("POST", "/api/v1/onvif/snapshot", json=body, timeout=30, raw=True)
        return response.content

    def create_onvif_camera(self, body: dict) -> Camera:
        return Camera.model_validate(
            self._request("POST", "/api/v1/onvif/cameras", json=body, timeout=60)
        )

    def onvif_device(self, camera_id: int) -> OnvifDeviceState:
        return OnvifDeviceState.model_validate(
            self._request("GET", f"/api/v1/onvif/cameras/{camera_id}/device", timeout=60)
        )

    def onvif_time_sync(self, camera_id: int) -> OnvifClock:
        return OnvifClock.model_validate(
            self._request("POST", f"/api/v1/onvif/cameras/{camera_id}/time-sync", timeout=60)
        )

    def onvif_set_ntp(self, camera_id: int, from_dhcp: bool, servers: list[str]) -> dict:
        return self._request(
            "POST", f"/api/v1/onvif/cameras/{camera_id}/ntp",
            json={"from_dhcp": from_dhcp, "servers": servers}, timeout=60,
        )

    def onvif_reboot(self, camera_id: int) -> dict:
        return self._request("POST", f"/api/v1/onvif/cameras/{camera_id}/reboot", timeout=60)

    def probe_camera_events(self, camera_id: int) -> CameraEventsProbe:
        return CameraEventsProbe.model_validate(
            self._request("POST", f"/api/v1/onvif/cameras/{camera_id}/events/probe", timeout=60)
        )

    def apply_camera_events(self, body: dict) -> int:
        """Body from camera_events.apply_body; returns how many cameras changed."""
        return int(self._request("POST", "/api/v1/onvif/events/apply", json=body).get("updated", 0))

    # ------------------------------------------------------------------ nodes
    def nodes(self) -> list[MediaNode]:
        return [MediaNode.model_validate(n) for n in self._request("GET", "/api/v1/nodes")]

    def node(self, node_id: int) -> MediaNode:
        return MediaNode.model_validate(self._request("GET", f"/api/v1/nodes/{node_id}"))

    def update_node(self, node_id: int, body: dict) -> MediaNode:
        return MediaNode.model_validate(self._request("PATCH", f"/api/v1/nodes/{node_id}", json=body))

    def onvif_server(self, node_id: int) -> OnvifServer:
        return OnvifServer.model_validate(self._request("GET", f"/api/v1/nodes/{node_id}/onvif-server"))

    def update_onvif_server(self, node_id: int, body: dict) -> OnvifServer:
        return OnvifServer.model_validate(self._request(
            "PATCH", f"/api/v1/nodes/{node_id}/onvif-server", json=body,
        ))

    def node_action(self, node_id: int, action: str) -> MediaNode:
        if action not in ("drain", "cordon", "activate"):
            raise ValueError(f"unknown node action {action!r}")
        return MediaNode.model_validate(self._request("POST", f"/api/v1/nodes/{node_id}/{action}"))

    def delete_node(self, node_id: int, force: bool) -> None:
        self._request("DELETE", f"/api/v1/nodes/{node_id}", params={"force": str(force).lower()})

    # ------------------------------------------------------------------ storage volumes
    def add_volume(self, node_id: int, path: str, quota_gb: float | None) -> StorageVolume:
        body = {"path": path, "quota_gb": quota_gb, "accepting": True}
        return StorageVolume.model_validate(self._request("POST", f"/api/v1/nodes/{node_id}/volumes", json=body))

    def update_volume(self, node_id: int, volume_id: int, body: dict) -> StorageVolume:
        """body: {"quota_gb": float | None} and/or {"accepting": bool}."""
        return StorageVolume.model_validate(
            self._request("PATCH", f"/api/v1/nodes/{node_id}/volumes/{volume_id}", json=body)
        )

    def reorder_volumes(self, node_id: int, volume_ids: list[int]) -> list[StorageVolume]:
        rows = self._request("POST", f"/api/v1/nodes/{node_id}/volumes/reorder", json={"volume_ids": volume_ids})
        return [StorageVolume.model_validate(v) for v in rows]

    def delete_volume(self, node_id: int, volume_id: int, force: bool) -> None:
        self._request("DELETE", f"/api/v1/nodes/{node_id}/volumes/{volume_id}", params={"force": str(force).lower()})

    # ------------------------------------------------------------------ assignments
    def assignments(self, *, q: str | None = None, node_id: int | None = None, limit: int = 50,
                    offset: int = 0) -> tuple[list[Assignment], int]:
        params = _clean({"q": (q or "").strip(), "node_id": node_id, "limit": limit, "offset": offset})
        return _page(self._request("GET", "/api/v1/assignments", params=params), Assignment)

    def move_camera(self, camera_id: int, node_id: int) -> Assignment:
        return Assignment.model_validate(
            self._request("PUT", f"/api/v1/assignments/{camera_id}", json={"node_id": node_id})
        )

    def assignment_history(self, camera_id: int, limit: int = 10, offset: int = 0) -> tuple[list[AssignmentHistory], int]:
        body = self._request("GET", f"/api/v1/assignments/{camera_id}/history", params={"limit": limit, "offset": offset})
        return _page(body, AssignmentHistory)

    def run_scheduler(self) -> None:
        self._request("POST", "/api/v1/assignments/run-scheduler")

    # ------------------------------------------------------------------ sign-in, access grants, audit
    # (docs/DESKTOP_AUTH_PLAN.md; plain dicts: QML shows them as they come)
    def me(self) -> dict:
        return self._request("GET", "/api/v1/auth/me")

    def access_subjects(self) -> dict:
        """{roles: [name], users: [{id, username, display_name, roles, is_active}]}"""
        return self._request("GET", "/api/v1/access/subjects")

    def access_summary(self) -> list[dict]:
        """[{subject_type, subject, all_cameras, groups: count, cameras: count}]"""
        return self._request("GET", "/api/v1/access/grants")

    def access_grants(self, subject_type: str, subject: str) -> dict:
        """{subject_type, subject, all_cameras, groups: [{id, name}], cameras: [{id, name}]}"""
        return self._request("GET", "/api/v1/access/grants", params={"subject_type": subject_type, "subject": subject})

    def put_access_grants(self, body: dict) -> dict:
        return self._request("PUT", "/api/v1/access/grants", json=body)

    def audit(self, *, username: str | None = None, action: str | None = None, camera_id: int | None = None,
              status: str | None = None, start: datetime | None = None, end: datetime | None = None,
              limit: int = 50, offset: int = 0) -> tuple[list[dict], int]:
        params = _clean({"username": (username or "").strip(), "action": (action or "").strip(),
                         "camera_id": camera_id or None, "status": status,
                         "start": start.isoformat() if start else None, "end": end.isoformat() if end else None,
                         "limit": limit, "offset": offset})
        body = self._request("GET", "/api/v1/audit", params=params)
        return body["items"], body["total"]

    # ------------------------------------------------------------------ external video store (ENS recordings)
    # docs/ESSI-Service-doc/32_EXTERNAL_VIDEO_DESKTOP_PLAN.md §2. Plain dicts, like the audit log: the page only shows them.
    def extvideo_status(self) -> dict:
        return self._request("GET", "/api/v1/extvideo/status")

    def extvideo_collections(self, *, q: str | None = None, source_system: str | None = None, state: str | None = None,
                             limit: int = 25, offset: int = 0) -> tuple[list[dict], int]:
        params = _clean({"q": (q or "").strip(), "source_system": source_system, "state": state,
                         "limit": limit, "offset": offset})
        body = self._request("GET", "/api/v1/extvideo/collections", params=params)
        return body["items"], body["total"]

    def extvideo_collection(self, collection_id: int) -> dict:
        return self._request("GET", f"/api/v1/extvideo/collections/{collection_id}")

    def extvideo_link(self, item_id: str, *, download: bool = False, access: str = "lan") -> dict:
        """{url, expires_at}: a signed address on the storing node (play or download)."""
        params = {"access": access if access in ("lan", "public") else "lan"}
        if download:
            params["download"] = "true"
        return self._request("GET", f"/api/v1/extvideo/items/{quote(item_id, safe='')}/link", params=params)

    def extvideo_retry(self, item_id: str) -> dict:
        return self._request("POST", f"/api/v1/extvideo/items/{quote(item_id, safe='')}/retry")

    def extvideo_delete(self, item_id: str) -> None:
        self._request("DELETE", f"/api/v1/extvideo/items/{quote(item_id, safe='')}")

    def extvideo_delete_collection(self, collection_id: int) -> None:
        self._request("DELETE", f"/api/v1/extvideo/collections/{collection_id}")

    # Field Streams: phones / drones / body cams pushing video in (docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md)
    def field_status(self) -> dict:
        return self._request("GET", "/api/v1/field/status")

    def field_broadcasts(self, *, state: str | None = None, q: str | None = None, limit: int = 25,
                         offset: int = 0) -> tuple[list[dict], int]:
        params = _clean({"state": state, "q": (q or "").strip(), "limit": limit, "offset": offset})
        body = self._request("GET", "/api/v1/field/broadcasts", params=params)
        return body["items"], body["total"]

    def field_broadcast(self, broadcast_id: str) -> dict:
        return self._request("GET", f"/api/v1/field/broadcasts/{quote(broadcast_id, safe='')}")

    def field_end(self, broadcast_id: str) -> dict:
        return self._request("POST", f"/api/v1/field/broadcasts/{quote(broadcast_id, safe='')}/end")

    def field_delete(self, broadcast_id: str) -> None:
        self._request("DELETE", f"/api/v1/field/broadcasts/{quote(broadcast_id, safe='')}")

    def field_analyse(self, item_id: str, rerun: bool = False) -> dict:
        return self._request("POST", f"/api/v1/field/clips/{quote(item_id, safe='')}/analytics", json={"rerun": rerun})

    def field_job_retry(self, job_id: int) -> dict:
        return self._request("POST", f"/api/v1/field/jobs/{job_id}/retry")

    def field_job_stop(self, job_id: int) -> dict:
        return self._request("POST", f"/api/v1/field/jobs/{job_id}/stop")

    # API clients of the external stream API (docs/ESSI-Service-doc/40_EXTERNAL_STREAM_API_PLAN.md §9)
    def api_clients(self) -> list:
        return self._request("GET", "/api/v1/api-clients")

    def api_client_create(self, body: dict) -> dict:
        """{client, api_key}: the key is shown once."""
        return self._request("POST", "/api/v1/api-clients", json=body)

    def api_client_update(self, client_id: int, body: dict) -> dict:
        return self._request("PATCH", f"/api/v1/api-clients/{client_id}", json=body)

    def api_client_rotate(self, client_id: int) -> dict:
        return self._request("POST", f"/api/v1/api-clients/{client_id}/rotate")

    def api_client_revoke_links(self, client_id: int) -> dict:
        return self._request("POST", f"/api/v1/api-clients/{client_id}/revoke-links")

    def api_client_delete(self, client_id: int) -> None:
        self._request("DELETE", f"/api/v1/api-clients/{client_id}")

    def api_client_usage(self, client_id: int) -> list:
        return self._request("GET", f"/api/v1/api-clients/{client_id}/usage")

    def camera_name_duplicates(self) -> list:
        """[{name, camera_ids}]: names the external API can't tell apart."""
        return self._request("GET", "/api/v1/camera-names/duplicates")

    # Settings -> Integrations: server settings on top of central's .env (docs/ESSI-Service-doc/60_RUNTIME_SETTINGS_PLAN.md)
    def runtime_settings(self) -> dict:
        """{edit_enabled, lock_reason, status{}, entries[]}."""
        return self._request("GET", "/api/v1/settings/runtime")

    def runtime_save(self, key: str, value) -> dict:
        return self._request("PUT", f"/api/v1/settings/runtime/{quote(key, safe='')}", json={"value": value})

    def runtime_clear(self, key: str) -> dict:
        return self._request("DELETE", f"/api/v1/settings/runtime/{quote(key, safe='')}")

    def runtime_parse_certificate(self, pem: str) -> dict:
        return self._request("POST", "/api/v1/settings/runtime/certificates/parse", json={"pem": pem})

    def runtime_test(self, service: str) -> dict:
        """{ok, message}: GIS connection / VA login."""
        return self._request("POST", f"/api/v1/settings/runtime/test/{quote(service, safe='')}")

    # Video Analytics for a meeting's files (docs/ESSI-Service-doc/57_ENS_VA_ANALYTICS_PLAN.md)
    def extvideo_va(self, collection_id: int) -> dict:
        """{enabled, jobs[]}: jobs newest first."""
        return self._request("GET", f"/api/v1/extvideo/collections/{collection_id}/analytics")

    def extvideo_va_send(self, collection_id: int, body: dict) -> list:
        return self._request("POST", f"/api/v1/extvideo/collections/{collection_id}/analytics", json=body)

    def extvideo_va_retry(self, job_id: int) -> dict:
        return self._request("POST", f"/api/v1/extvideo/analytics/{job_id}/retry")

    def extvideo_va_stop(self, job_id: int) -> dict:
        return self._request("POST", f"/api/v1/extvideo/analytics/{job_id}/stop")
