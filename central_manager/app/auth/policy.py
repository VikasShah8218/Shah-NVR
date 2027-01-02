"""Who may call what: one rule per API route (docs/AUTH_INTEGRATION_PLAN.md §7.1).

A rule lists the permission sets that allow the call (any one set is enough; every number in that set is
needed). The request guard (app/auth/deps.py) looks the rule up by method + route template, so a route
without a rule is refused with 403 - and tests/test_auth.py fails when a new route has no rule.

Also per rule:
* `query_token`: the access token may come as `?access_token=` (players and download links cannot set headers);
* `audit`: an audit action name for reads worth recording (changes are always audited).
"""

from __future__ import annotations

from dataclasses import dataclass

from app.auth.permissions import Perm as P


@dataclass(frozen=True)
class Rule:
    need: tuple[frozenset[int], ...] = ()  # () = any signed-in user
    public: bool = False  # no token at all (login, config, health)
    internal: bool = False  # node -> central API (its own key, docs plan §7.6)
    external: bool = False  # outside application: X-API-Key (40_EXTERNAL_STREAM_API_PLAN.md), never a user token
    query_token: bool = False
    audit: str | None = None  # audit action for reads; False-y = only changes are audited
    audit_changes: bool = True


def any_of(*perms: int, **kw) -> Rule:
    return Rule(need=tuple(frozenset({int(p)}) for p in perms), **kw)


def all_of(*perms: int, **kw) -> Rule:
    return Rule(need=(frozenset(int(p) for p in perms),), **kw)


SIGNED_IN = Rule()
PUBLIC = Rule(public=True)
INTERNAL = Rule(internal=True)
EXTERNAL = Rule(external=True)
CAMERA_READ = any_of(P.LIVE, P.PLAYBACK, P.EXPORT, P.CAMERAS_MANAGE, P.GROUPS_MANAGE, P.ASSIGNMENTS)

POLICY: dict[tuple[str, str], Rule] = {
    ("GET", "/"): PUBLIC,
    # ---------------------------------------------------------------- auth / access / audit
    ("GET", "/api/v1/auth/config"): PUBLIC,
    ("POST", "/api/v1/auth/login"): PUBLIC,
    ("POST", "/api/v1/auth/refresh"): PUBLIC,
    ("POST", "/api/v1/auth/logout"): Rule(audit_changes=False),  # the router writes "auth.logout"
    ("GET", "/api/v1/auth/me"): SIGNED_IN,
    ("GET", "/api/v1/auth/status"): any_of(P.DASHBOARD),
    # server-side web sign-in (app/auth/web.py). /login /callback /logout /me are auth_sdk's, served by a mount
    # (main.py) outside the guard: the SDK checks its own state / session cookie and CSRF header.
    ("GET", "/api/v1/auth/web/start"): PUBLIC,
    ("GET", "/api/v1/auth/web/done"): PUBLIC,
    ("GET", "/api/v1/access/subjects"): any_of(P.ACCESS_MANAGE),
    ("GET", "/api/v1/access/grants"): any_of(P.ACCESS_MANAGE),
    ("PUT", "/api/v1/access/grants"): any_of(P.ACCESS_MANAGE),
    ("GET", "/api/v1/audit"): any_of(P.AUDIT_VIEW),
    # license (docs/LICENSING_PLAN.md L3): everyone may see it (the apps hide unlicensed pages); changes are
    # admin-only, checked in the router, which writes its own audit row
    ("GET", "/api/v1/license"): SIGNED_IN,
    ("POST", "/api/v1/license"): Rule(audit_changes=False),
    ("DELETE", "/api/v1/license"): Rule(audit_changes=False),
    ("GET", "/api/v1/version"): SIGNED_IN,  # not public: strangers must not learn the version
    # ---------------------------------------------------------------- cameras
    ("POST", "/api/v1/cameras"): any_of(P.CAMERAS_MANAGE),
    ("GET", "/api/v1/cameras"): CAMERA_READ,
    ("GET", "/api/v1/cameras/options"): SIGNED_IN,
    ("GET", "/api/v1/cameras/{camera_id}"): CAMERA_READ,
    ("PATCH", "/api/v1/cameras/{camera_id}"): any_of(P.CAMERAS_MANAGE),
    ("DELETE", "/api/v1/cameras/{camera_id}"): any_of(P.CAMERAS_MANAGE),
    ("POST", "/api/v1/cameras/{camera_id}/streams"): any_of(P.CAMERAS_MANAGE),
    ("PATCH", "/api/v1/cameras/{camera_id}/streams/{profile}"): any_of(P.CAMERAS_MANAGE),
    ("DELETE", "/api/v1/cameras/{camera_id}/streams/{profile}"): any_of(P.CAMERAS_MANAGE),
    ("GET", "/api/v1/cameras/{camera_id}/live"): any_of(P.LIVE, audit="live.open"),
    # ---------------------------------------------------------------- groups (visibility follows the camera scope)
    ("GET", "/api/v1/groups"): SIGNED_IN,
    ("GET", "/api/v1/groups/search"): SIGNED_IN,
    ("GET", "/api/v1/groups/{group_id}"): SIGNED_IN,
    ("POST", "/api/v1/groups"): any_of(P.GROUPS_MANAGE),
    ("POST", "/api/v1/groups/assign"): any_of(P.GROUPS_MANAGE),
    ("PATCH", "/api/v1/groups/{group_id}"): any_of(P.GROUPS_MANAGE),
    ("DELETE", "/api/v1/groups/{group_id}"): any_of(P.GROUPS_MANAGE),
    # ---------------------------------------------------------------- map view (MAP_PLAN.md; cameras follow the scope)
    ("GET", "/api/v1/map/config"): CAMERA_READ,
    ("GET", "/api/v1/map/features"): CAMERA_READ,
    ("GET", "/api/v1/map/places"): CAMERA_READ,  # place search (MAP_M2D_PLAN §1)
    ("GET", "/api/v1/map/activity"): CAMERA_READ,
    ("GET", "/api/v1/map/boundaries"): CAMERA_READ,  # state outlines (MAP_M2D_PLAN §2)  # live status + events (MAP_M2B_PLAN §2.1)
    ("POST", "/api/v1/map/thumbnails"): any_of(P.LIVE, P.PLAYBACK, audit_changes=False),  # a read sent as POST
    # ---------------------------------------------------------------- location hierarchy (counts follow the camera scope)
    ("GET", "/api/v1/hierarchy/schema"): SIGNED_IN,
    ("PUT", "/api/v1/hierarchy/schema"): any_of(P.CAMERAS_MANAGE),
    ("GET", "/api/v1/hierarchy/templates"): SIGNED_IN,
    ("GET", "/api/v1/hierarchy/nodes"): SIGNED_IN,
    ("GET", "/api/v1/hierarchy/nodes/search"): SIGNED_IN,
    ("GET", "/api/v1/hierarchy/nodes/export"): any_of(P.CAMERAS_MANAGE),
    ("POST", "/api/v1/hierarchy/nodes/import"): any_of(P.CAMERAS_MANAGE),
    ("POST", "/api/v1/hierarchy/nodes"): any_of(P.CAMERAS_MANAGE),
    ("GET", "/api/v1/hierarchy/nodes/{node_id}"): SIGNED_IN,
    ("PATCH", "/api/v1/hierarchy/nodes/{node_id}"): any_of(P.CAMERAS_MANAGE),
    ("DELETE", "/api/v1/hierarchy/nodes/{node_id}"): any_of(P.CAMERAS_MANAGE),
    ("POST", "/api/v1/hierarchy/placements/assign"): any_of(P.CAMERAS_MANAGE),
    ("GET", "/api/v1/hierarchy/placements/export"): any_of(P.CAMERAS_MANAGE),
    ("POST", "/api/v1/hierarchy/placements/import"): any_of(P.CAMERAS_MANAGE),
    ("POST", "/api/v1/hierarchy/reindex"): any_of(P.CAMERAS_MANAGE),
    # ---------------------------------------------------------------- external API admin (40_EXTERNAL_STREAM_API_PLAN.md)
    ("GET", "/api/v1/api-clients"): any_of(P.ACCESS_MANAGE),
    ("POST", "/api/v1/api-clients"): any_of(P.ACCESS_MANAGE),
    ("GET", "/api/v1/api-clients/{client_id}"): any_of(P.ACCESS_MANAGE),
    ("PATCH", "/api/v1/api-clients/{client_id}"): any_of(P.ACCESS_MANAGE),
    ("DELETE", "/api/v1/api-clients/{client_id}"): any_of(P.ACCESS_MANAGE),
    ("POST", "/api/v1/api-clients/{client_id}/rotate"): any_of(P.ACCESS_MANAGE),
    ("POST", "/api/v1/api-clients/{client_id}/revoke-links"): any_of(P.ACCESS_MANAGE),
    ("GET", "/api/v1/api-clients/{client_id}/usage"): any_of(P.ACCESS_MANAGE),
    ("GET", "/api/v1/camera-names/duplicates"): CAMERA_READ,
    ("GET", "/api/v1/camera-names/check"): any_of(P.CAMERAS_MANAGE),
    ("GET", "/api/v1/media/token"): any_of(P.PLAYBACK, P.EXPORT, query_token=True),
    ("GET", "/api/v1/cameras/{camera_id}/placement"): CAMERA_READ,
    ("PUT", "/api/v1/cameras/{camera_id}/placement"): any_of(P.CAMERAS_MANAGE),
    # ---------------------------------------------------------------- recording schedules
    ("GET", "/api/v1/schedules"): any_of(P.CAMERAS_MANAGE, P.DASHBOARD),
    ("GET", "/api/v1/schedules/site-time"): SIGNED_IN,
    ("POST", "/api/v1/schedules"): any_of(P.CAMERAS_MANAGE),
    ("POST", "/api/v1/schedules/apply"): any_of(P.CAMERAS_MANAGE),
    ("GET", "/api/v1/schedules/{schedule_id}"): any_of(P.CAMERAS_MANAGE, P.DASHBOARD),
    ("GET", "/api/v1/schedules/{schedule_id}/preview"): any_of(P.CAMERAS_MANAGE, P.DASHBOARD),
    ("PUT", "/api/v1/schedules/{schedule_id}"): any_of(P.CAMERAS_MANAGE),
    ("DELETE", "/api/v1/schedules/{schedule_id}"): any_of(P.CAMERAS_MANAGE),
    # ---------------------------------------------------------------- recordings / playback / bookmarks / exports
    ("GET", "/api/v1/cameras/{camera_id}/recordings"): any_of(P.PLAYBACK),
    ("GET", "/api/v1/playback/{camera_id}/index.m3u8"): any_of(P.PLAYBACK, query_token=True, audit="playback.open"),
    ("GET", "/api/v1/playback/{camera_id}/audio.m3u8"): all_of(P.PLAYBACK, P.AUDIO, query_token=True),
    ("GET", "/api/v1/bookmarks"): any_of(P.PLAYBACK),
    ("GET", "/api/v1/bookmarks/{bookmark_id}"): any_of(P.PLAYBACK),
    ("POST", "/api/v1/bookmarks"): any_of(P.BOOKMARKS_EDIT),
    ("PATCH", "/api/v1/bookmarks/{bookmark_id}"): any_of(P.BOOKMARKS_EDIT),
    ("DELETE", "/api/v1/bookmarks/{bookmark_id}"): any_of(P.BOOKMARKS_EDIT),
    # events (docs/EVENT_RECORDING_PLAN.md E10): read with playback, mark with bookmark editing
    ("GET", "/api/v1/events"): any_of(P.PLAYBACK),
    ("GET", "/api/v1/events/{event_id}"): any_of(P.PLAYBACK),
    ("POST", "/api/v1/cameras/{camera_id}/events"): any_of(P.BOOKMARKS_EDIT),
    ("POST", "/api/v1/events/{event_id}/end"): any_of(P.BOOKMARKS_EDIT),
    ("DELETE", "/api/v1/events/{event_id}"): any_of(P.CAMERAS_MANAGE),
    ("POST", "/api/v1/exports"): any_of(P.EXPORT),
    ("GET", "/api/v1/exports"): any_of(P.EXPORT),
    ("GET", "/api/v1/exports/{job_id}"): any_of(P.EXPORT),
    ("POST", "/api/v1/exports/{job_id}/cancel"): any_of(P.EXPORT),
    ("GET", "/api/v1/exports/{job_id}/download"): any_of(P.EXPORT, query_token=True, audit="export.download"),
    # evidence export packages (docs/EVIDENCE_EXPORT_PLAN.md E1); the create writes its own audit with the reference
    ("GET", "/api/v1/export-packages/public-key"): PUBLIC,  # E2: a public key is public; receivers compare it
    ("POST", "/api/v1/export-packages/estimate"): any_of(P.EXPORT, audit_changes=False),
    ("POST", "/api/v1/export-packages"): any_of(P.EXPORT, audit_changes=False),
    ("GET", "/api/v1/export-packages"): any_of(P.EXPORT),
    ("GET", "/api/v1/export-packages/{package_id}"): any_of(P.EXPORT),
    ("POST", "/api/v1/export-packages/{package_id}/cancel"): any_of(P.EXPORT),
    ("POST", "/api/v1/export-packages/{package_id}/retry"): any_of(P.EXPORT),
    ("POST", "/api/v1/export-packages/{package_id}/accept"): any_of(P.EXPORT),
    ("GET", "/api/v1/export-packages/{package_id}/download"): any_of(P.EXPORT, query_token=True,
                                                                      audit="export.package.download"),
    # ---------------------------------------------------------------- nodes
    ("GET", "/api/v1/nodes"): any_of(P.NODES_MANAGE, P.DASHBOARD, P.ASSIGNMENTS),
    ("GET", "/api/v1/nodes/{node_id}"): any_of(P.NODES_MANAGE, P.DASHBOARD),
    ("PATCH", "/api/v1/nodes/{node_id}"): any_of(P.NODES_MANAGE),
    ("DELETE", "/api/v1/nodes/{node_id}"): any_of(P.NODES_MANAGE),
    ("GET", "/api/v1/nodes/{node_id}/onvif-server"): any_of(P.NODES_MANAGE),
    ("PATCH", "/api/v1/nodes/{node_id}/onvif-server"): any_of(P.NODES_MANAGE),
    ("GET", "/api/v1/nodes/{node_id}/volumes"): any_of(P.NODES_MANAGE),
    ("POST", "/api/v1/nodes/{node_id}/volumes"): any_of(P.NODES_MANAGE),
    ("PATCH", "/api/v1/nodes/{node_id}/volumes/{volume_id}"): any_of(P.NODES_MANAGE),
    ("DELETE", "/api/v1/nodes/{node_id}/volumes/{volume_id}"): any_of(P.NODES_MANAGE),
    ("POST", "/api/v1/nodes/{node_id}/volumes/reorder"): any_of(P.NODES_MANAGE),
    ("POST", "/api/v1/nodes/{node_id}/drain"): any_of(P.NODES_MANAGE),
    ("POST", "/api/v1/nodes/{node_id}/cordon"): any_of(P.NODES_MANAGE),
    ("POST", "/api/v1/nodes/{node_id}/activate"): any_of(P.NODES_MANAGE),
    ("POST", "/api/v1/nodes/{node_id}/rotate-key"): any_of(P.NODES_MANAGE, audit_changes=False),
    ("POST", "/api/v1/nodes/{node_id}/revoke-key"): any_of(P.NODES_MANAGE, audit_changes=False),
    # ---------------------------------------------------------------- assignments / cluster
    ("GET", "/api/v1/assignments"): any_of(P.ASSIGNMENTS),
    ("PUT", "/api/v1/assignments/{camera_id}"): any_of(P.ASSIGNMENTS),
    ("GET", "/api/v1/assignments/{camera_id}/history"): any_of(P.ASSIGNMENTS, P.CAMERAS_MANAGE),
    ("POST", "/api/v1/assignments/run-scheduler"): any_of(P.ASSIGNMENTS),
    ("GET", "/api/v1/cluster/health"): SIGNED_IN,  # top bar status for everyone
    ("GET", "/api/v1/cluster/alerts"): any_of(P.DASHBOARD),
    # ---------------------------------------------------------------- ONVIF / encoder / PTZ / backfill
    ("POST", "/api/v1/onvif/discover"): any_of(P.CAMERAS_MANAGE),
    ("POST", "/api/v1/onvif/probe"): any_of(P.CAMERAS_MANAGE),
    ("POST", "/api/v1/onvif/snapshot"): any_of(P.CAMERAS_MANAGE),
    ("POST", "/api/v1/onvif/cameras"): any_of(P.CAMERAS_MANAGE),
    ("GET", "/api/v1/onvif/cameras/{camera_id}/device"): any_of(P.CAMERAS_MANAGE),
    ("POST", "/api/v1/onvif/cameras/{camera_id}/time-sync"): any_of(P.CAMERAS_MANAGE),
    ("POST", "/api/v1/onvif/cameras/{camera_id}/ntp"): any_of(P.CAMERAS_MANAGE),
    ("POST", "/api/v1/onvif/cameras/{camera_id}/reboot"): any_of(P.CAMERAS_MANAGE),
    ("POST", "/api/v1/onvif/cameras/{camera_id}/events/probe"): any_of(P.CAMERAS_MANAGE),
    ("POST", "/api/v1/onvif/events/apply"): any_of(P.CAMERAS_MANAGE),
    ("GET", "/api/v1/cameras/{camera_id}/streams/{profile}/encoder"): any_of(P.ENCODER),
    ("PUT", "/api/v1/cameras/{camera_id}/streams/{profile}/encoder"): any_of(P.ENCODER),
    ("PUT", "/api/v1/cameras/{camera_id}/streams/{profile}/encoder/mapping"): any_of(P.ENCODER),
    ("POST", "/api/v1/cameras/{camera_id}/streams/{profile}/encoder/check"): any_of(P.ENCODER, audit_changes=False),
    ("GET", "/api/v1/cameras/{camera_id}/streams/{profile}/encoder/history"): any_of(P.ENCODER),
    ("POST", "/api/v1/cameras/{camera_id}/streams/{profile}/encoder/resolve"): any_of(P.ENCODER),
    ("GET", "/api/v1/cameras/{camera_id}/streams/{profile}/encoder/recovery"): any_of(P.ENCODER),
    ("POST", "/api/v1/cameras/{camera_id}/streams/{profile}/ptz"): any_of(P.PTZ),
    ("POST", "/api/v1/cameras/{camera_id}/streams/{profile}/ptz/session"): any_of(P.PTZ),
    ("POST", "/api/v1/cameras/{camera_id}/streams/{profile}/ptz/command"): any_of(P.PTZ, audit_changes=False),
    ("GET", "/api/v1/cameras/{camera_id}/backfill"): any_of(P.BACKFILL),
    ("PATCH", "/api/v1/cameras/{camera_id}/backfill"): any_of(P.BACKFILL),
    ("POST", "/api/v1/cameras/{camera_id}/backfill/probe"): any_of(P.BACKFILL),
    ("POST", "/api/v1/cameras/{camera_id}/backfill/jobs"): any_of(P.BACKFILL),
    ("GET", "/api/v1/cameras/{camera_id}/backfill/jobs"): any_of(P.BACKFILL),
    # ---------------------------------------------------------------- External Video Store (30_EXTERNAL_VIDEO_STORE_PLAN.md)
    # ENS handoff: no user token, the handler checks the HMAC signature (and audits it itself)
    ("POST", "/api/v1/integrations/ens/satark-alert-meetings/{room_name}/recordings"): PUBLIC,
    ("GET", "/api/v1/integrations/ens/satark-alert-meetings"): any_of(P.EXTVIDEO_VIEW),
    ("GET", "/api/v1/integrations/ens/satark-alert-meetings/{room_name}"): any_of(P.EXTVIDEO_VIEW),
    ("GET", "/api/v1/extvideo/status"): any_of(P.EXTVIDEO_VIEW, P.EXTVIDEO_MANAGE),
    ("GET", "/api/v1/extvideo/collections"): any_of(P.EXTVIDEO_VIEW),
    ("GET", "/api/v1/extvideo/collections/{collection_id}"): any_of(P.EXTVIDEO_VIEW),
    ("DELETE", "/api/v1/extvideo/collections/{collection_id}"): any_of(P.EXTVIDEO_MANAGE),
    ("GET", "/api/v1/extvideo/items/{item_id}/link"): any_of(P.EXTVIDEO_VIEW, audit="extvideo.play"),
    ("POST", "/api/v1/extvideo/items/{item_id}/retry"): any_of(P.EXTVIDEO_MANAGE),
    ("DELETE", "/api/v1/extvideo/items/{item_id}"): any_of(P.EXTVIDEO_MANAGE),
    ("POST", "/api/v1/extvideo/items/{item_id}/analytics"): any_of(P.EXTVIDEO_MANAGE, audit="extvideo.va"),
    ("POST", "/api/v1/extvideo/collections/{collection_id}/analytics"): any_of(P.EXTVIDEO_MANAGE, audit="extvideo.va"),
    ("GET", "/api/v1/extvideo/collections/{collection_id}/analytics"): any_of(P.EXTVIDEO_VIEW, P.EXTVIDEO_MANAGE),
    ("POST", "/api/v1/extvideo/analytics/{job_id}/retry"): any_of(P.EXTVIDEO_MANAGE),
    ("POST", "/api/v1/extvideo/analytics/{job_id}/stop"): any_of(P.EXTVIDEO_MANAGE),
    # ---------------------------------------------------------------- Field Streams (51_FIELD_STREAMS_PLAN.md)
    ("GET", "/api/v1/field/status"): any_of(P.FIELD_VIEW, P.FIELD_MANAGE),
    ("GET", "/api/v1/field/broadcasts"): any_of(P.FIELD_VIEW),
    ("GET", "/api/v1/field/broadcasts/{broadcast_id}"): any_of(P.FIELD_VIEW),
    ("POST", "/api/v1/field/broadcasts/{broadcast_id}/end"): any_of(P.FIELD_MANAGE),
    ("DELETE", "/api/v1/field/broadcasts/{broadcast_id}"): any_of(P.FIELD_MANAGE),
    ("POST", "/api/v1/field/clips/{item_id}/analytics"): any_of(P.FIELD_MANAGE),
    ("POST", "/api/v1/field/jobs/{job_id}/retry"): any_of(P.FIELD_MANAGE),
    ("POST", "/api/v1/field/jobs/{job_id}/stop"): any_of(P.FIELD_MANAGE),
    # ---------------------------------------------------------------- Settings → Integrations (60_RUNTIME_SETTINGS_PLAN.md)
    # changes write their own audit row with old / new value (R8), so the generic change audit is off
    ("GET", "/api/v1/settings/runtime"): any_of(P.INTEGRATIONS_MANAGE, P.NODES_MANAGE, P.EXTVIDEO_MANAGE, P.FIELD_MANAGE),
    ("PUT", "/api/v1/settings/runtime/{key}"): any_of(P.INTEGRATIONS_MANAGE, audit_changes=False),
    ("DELETE", "/api/v1/settings/runtime/{key}"): any_of(P.INTEGRATIONS_MANAGE, audit_changes=False),
    ("POST", "/api/v1/settings/runtime/certificates/parse"): any_of(P.INTEGRATIONS_MANAGE, audit_changes=False),
    ("POST", "/api/v1/settings/runtime/test/{service}"): any_of(P.INTEGRATIONS_MANAGE, audit_changes=False),
}

# Satark adapter (app/satark): the reference VMS's paths. No user token: the adapter checks its own login cookie
# (or the LAN allow-list) itself, and answers 404 while SATARK_COMPAT_ENABLED is off.
SATARK_PREFIXES = ("/api/mobile_streams/", "/api/go2rtc/", "/api/external_videos/", "/api/external_video_analytics/")
SATARK_PATHS = ("/api/version", "/api/login", "/api/login/key", "/api/mobile_streams/sessions",
                "/api/mobile_streams/upload")


def rule_for(method: str, path: str) -> Rule | None:
    """The rule of a route template. `/internal/v1/*` is the node API (plan §7.6)."""
    if path.startswith("/internal/v1/"):
        return INTERNAL
    if path.startswith("/api/ext/v1/vod/"):  # signed playback links: the token in the URL is the authority
        return PUBLIC
    if path.startswith("/api/ext/v1/sse/") and path != "/api/ext/v1/sse/ticket":
        return PUBLIC  # SSE links check X-API-Key or a one-use ticket themselves (42_EXTERNAL_EVENTS_SSE_PLAN.md §2)
    if path.startswith("/api/ext/v1/"):  # external API: X-API-Key of an outside application
        return EXTERNAL
    if path.startswith("/api/field/v1/"):  # Field Streams client API: X-API-Key of a publishing application
        return EXTERNAL
    if path in SATARK_PATHS or path.startswith(SATARK_PREFIXES):
        return PUBLIC
    return POLICY.get((method.upper(), path))


def allows(rule: Rule, perms: frozenset[int], is_admin: bool) -> bool:
    if is_admin or not rule.need:
        return True
    return any(needed <= perms for needed in rule.need)


# Audit action names for changes: the route's fixed words + a verb, e.g. "cameras.streams.update"
_VERBS = {"POST": "create", "PUT": "update", "PATCH": "update", "DELETE": "delete"}


def change_action(method: str, path: str) -> str:
    parts = [p for p in path.split("/") if p and not p.startswith("{") and p not in ("api", "v1")]
    return f"{'.'.join(parts) or 'root'}.{_VERBS.get(method.upper(), method.lower())}"
