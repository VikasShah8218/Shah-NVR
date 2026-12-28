"""Licensed features, tiers and which routes each feature covers (docs/LICENSING_PLAN.md §3).

The bit numbers are part of the key format: once released they never change, new features get new bits.
What a tier contains is decided here, so changing a tier is a software release, not new keys.
"""

from __future__ import annotations

from dataclasses import dataclass

EVENTS = "EVENTS"
PTZ = "PTZ"
ENCODER = "ENCODER"
EVIDENCE = "EVIDENCE"
FAILOVER = "FAILOVER"
BACKFILL = "BACKFILL"
ONVIF_SERVER = "ONVIF_SERVER"
HIERARCHY = "HIERARCHY"
EXTERNAL_API = "EXTERNAL_API"
ESSI = "ESSI"
MAP = "MAP"

BITS: dict[str, int] = {
    EVENTS: 1 << 0,
    PTZ: 1 << 1,
    ENCODER: 1 << 2,
    EVIDENCE: 1 << 3,
    FAILOVER: 1 << 4,
    BACKFILL: 1 << 5,
    ONVIF_SERVER: 1 << 6,
    HIERARCHY: 1 << 7,
    EXTERNAL_API: 1 << 8,
    ESSI: 1 << 9,
    MAP: 1 << 10,
}
ALL = frozenset(BITS)

LABELS = {
    EVENTS: "Camera events and event recording",
    PTZ: "PTZ control",
    ENCODER: "Camera encoder settings",
    EVIDENCE: "Evidence export packages (multi-camera, signed)",
    FAILOVER: "Automatic failover between nodes",
    BACKFILL: "Edge-storage backfill",
    ONVIF_SERVER: "ONVIF server on nodes",
    HIERARCHY: "Location hierarchy and map placement",
    EXTERNAL_API: "External API and real-time events (SSE)",
    ESSI: "ESSI integrations (ENS, Field Streams, Satark, VA)",
    MAP: "Map view (globe, poles and cameras)",
}


def from_bits(value: int) -> frozenset[str]:
    return frozenset(name for name, bit in BITS.items() if value & bit)


def to_bits(names) -> int:
    out = 0
    for n in names:
        out |= BITS[n]
    return out


@dataclass(frozen=True)
class Tier:
    id: int
    name: str
    cameras: int
    nodes: int | None  # None = unlimited
    features: frozenset[str]


TRIAL_ID = 0
TRIAL_DAYS = 30
GRACE_DAYS = 7  # after a key expires (D6)
LEGACY_DAYS = 30  # installs that were bigger than the trial when licensing arrived (D8)
EXPIRING_DAYS = 30  # warning banner from this many days before the end

_SMALL = frozenset({EVENTS, PTZ, ENCODER})
_MEDIUM = _SMALL | {EVIDENCE, FAILOVER, BACKFILL, ONVIF_SERVER, HIERARCHY}

TIERS: dict[int, Tier] = {
    TRIAL_ID: Tier(TRIAL_ID, "Trial", 8, 1, ALL),
    1: Tier(1, "Small", 32, 1, _SMALL),
    2: Tier(2, "Medium", 256, 4, _MEDIUM),
    3: Tier(3, "Large", 10000, None, ALL),
}
TIER_BY_NAME = {t.name.lower(): t for t in TIERS.values()}

# ---------------------------------------------------------------- routes -> feature

WRITE = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# (route template prefix, methods or None for all, feature). A prefix matches itself and anything below it.
ROUTES: tuple[tuple[str, frozenset[str] | None, str], ...] = (
    ("/api/v1/events", None, EVENTS),
    ("/api/v1/cameras/{camera_id}/events", None, EVENTS),
    ("/api/v1/onvif/cameras/{camera_id}/events", None, EVENTS),
    ("/api/v1/onvif/events", None, EVENTS),
    ("/api/v1/cameras/{camera_id}/streams/{profile}/ptz", None, PTZ),
    ("/api/v1/cameras/{camera_id}/streams/{profile}/encoder", None, ENCODER),
    ("/api/v1/export-packages", None, EVIDENCE),
    ("/api/v1/nodes/{node_id}/drain", None, FAILOVER),
    ("/api/v1/cameras/{camera_id}/backfill", None, BACKFILL),
    ("/api/v1/nodes/{node_id}/onvif-server", None, ONVIF_SERVER),
    # reads stay open: the camera tree and lists use them, they are just empty without a hierarchy
    ("/api/v1/map", None, MAP),  # Large tier only (docs/MAP_PLAN.md D6)
    ("/api/v1/hierarchy", WRITE, HIERARCHY),
    ("/api/v1/cameras/{camera_id}/placement", WRITE, HIERARCHY),
    ("/api/v1/api-clients", None, EXTERNAL_API),
    ("/api/ext/v1", None, EXTERNAL_API),
    ("/api/v1/extvideo", None, ESSI),
    ("/api/v1/field", None, ESSI),
    ("/api/field/v1", None, ESSI),
    ("/api/v1/integrations", None, ESSI),
    # Satark adapter (app/satark): the reference VMS's paths
    ("/api/mobile_streams", None, ESSI),
    ("/api/go2rtc", None, ESSI),
    ("/api/external_videos", None, ESSI),
    ("/api/external_video_analytics", None, ESSI),
    ("/api/version", None, ESSI),
    ("/api/login", None, ESSI),
)
# never gated: people who receive an evidence package must always be able to fetch the key to check it
ALWAYS_OPEN = frozenset({"/api/v1/export-packages/public-key"})


def _under(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


def feature_for(method: str, path: str) -> str | None:
    """The licensed feature a route (template path) belongs to; None = always available."""
    if path in ALWAYS_OPEN:
        return None
    m = method.upper()
    for prefix, methods, feature in ROUTES:
        if _under(path, prefix) and (methods is None or m in methods):
            return feature
    return None


# ---------------------------------------------------------------- restricted mode (expired / tampered)

# Changes still allowed while restricted: sign-in, the license itself, users, single-clip exports, bookmarks,
# media tokens, and camera edits (to switch cameras off; switching on still checks the camera limit).
RESTRICTED_OPEN = ("/api/v1/auth", "/api/v1/license", "/api/v1/access", "/api/v1/exports", "/api/v1/bookmarks",
                   "/api/v1/media")
RESTRICTED_OPEN_EXACT = frozenset({("PATCH", "/api/v1/cameras/{camera_id}"),
                                   ("POST", "/api/v1/map/thumbnails")})  # a read sent as POST (id list in the body)


def allowed_when_restricted(method: str, path: str) -> bool:
    m = method.upper()
    if m not in WRITE:
        return True
    if (m, path) in RESTRICTED_OPEN_EXACT:
        return True
    return any(_under(path, p) for p in RESTRICTED_OPEN)
