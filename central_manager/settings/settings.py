from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Server
    APP_NAME: str = "Shah-NVR Central Manager"
    HOST: str = "0.0.0.0"
    PORT: int = 8000
    LOG_LEVEL: str = "INFO"
    # Browser origins allowed to call this API (comma-separated, "*" = any). Needed by nvr_client.
    CORS_ORIGINS: str = "*"

    # Database (PostgreSQL)
    DB_HOST: str = "localhost"
    DB_PORT: int = 5432
    DB_USER: str = "postgres"
    DB_PASSWORD: str = ""
    DB_NAME: str = "nvr"
    # Optional full override, e.g. "sqlite://./dev.sqlite3" for quick local tests.
    DATABASE_URL: str | None = None

    # Node health / ownership
    HEARTBEAT_TIMEOUT_SECONDS: int = 15
    LEASE_TTL_SECONDS: int = 30
    FAILOVER_GRACE_SECONDS: int = 10

    # Background loops
    SCHEDULER_INTERVAL_SECONDS: int = 5
    HEALTH_INTERVAL_SECONDS: int = 5
    RETENTION_INTERVAL_SECONDS: int = 600
    BACKFILL_SCHEDULER_INTERVAL_SECONDS: int = 60
    BACKFILL_PROBE_INTERVAL_SECONDS: int = 300
    BACKFILL_MAX_LOOKBACK_HOURS: int = 24
    MAX_MOVES_PER_CYCLE: int = 20
    STREAM_STATUS_STALE_SECONDS: int = 60
    # Camera networks (comma-separated CIDR, e.g. "192.168.1.0/24,10.20.0.0/16") a stream or ONVIF address may point
    # at; empty = any address (docs/TEST_REPORT_FIX_PLAN.md C, test report F-024). A saved camera password is never
    # sent to a new stream host either way: that needs the password again.
    CAMERA_ALLOWED_NETS: str = ""

    # Recording / playback
    DEFAULT_RETENTION_DAYS: int = 7
    # Recording schedules run on this wall clock (docs/RECORDING_SCHEDULES_PLAN.md D2). An IANA name such as
    # "Asia/Kolkata" (handles DST); empty = this PC's current UTC offset (fine where there is no DST).
    SITE_TIMEZONE: str = ""
    # Events (docs/EVENT_RECORDING_PLAN.md): marks are kept this long (their video follows retention_days);
    # an event nobody ends is closed after EVENT_MAX_SECONDS.
    EVENT_RETENTION_DAYS: int = 90
    EVENT_MAX_SECONDS: int = 300
    PLAYBACK_GAP_TOLERANCE_SECONDS: float = 2.0
    PLAYBACK_MAX_HOURS: int = 24
    EXPORT_MAX_HOURS: int = 4
    EXPORT_FILE_TTL_HOURS: int = 24
    # Evidence export packages (docs/EVIDENCE_EXPORT_PLAN.md E1): many cameras x days, cut into parts, one ZIP.
    EXPORT_PACKAGE_MAX_CAMERAS: int = 16
    EXPORT_PACKAGE_MAX_HOURS: int = 168  # per camera (7 days)
    EXPORT_PART_MINUTES: int = 60
    EXPORT_PACKAGE_TTL_HOURS: int = 72  # the ZIP is kept this long after it is ready
    # Evidence packages are signed (Ed25519) with this key; created on first use. Keep a backup: receivers check
    # packages against its fingerprint. Empty = data/evidence_key.pem next to main.py.
    EVIDENCE_SIGNING_KEY_FILE: str = ""

    # ---------------- Authentication (docs/AUTH_INTEGRATION_PLAN.md)
    # Off = open API like before (every request runs as a built-in local admin). On = a valid Auth Server
    # access token for app AUTH_APP_KEY is required on every API call.
    AUTH_ENABLED: bool = False
    AUTH_SERVER: str = "http://localhost:5082"
    AUTH_APP_KEY: str = "SNVR"
    AUTH_CLIENT_ID: str = "SNVR"
    AUTH_CLIENT_SECRET: str = ""  # downstream service secret (never commit it)
    AUTH_KEY: str = ""  # Auth Server user-token signing secret (HS256); never logged
    AUTH_STATE_BACKEND: str = "memory"  # memory (one central process) | redis (later)
    AUTH_FAIL_MODE: str = "closed"  # closed: unknown token version = rejected | open: allowed (documented risk)
    AUTH_USERS_REFRESH_SECONDS: int = 600
    AUTH_LEEWAY_SECONDS: int = 30
    AUTH_HTTP_TIMEOUT_SECONDS: float = 10.0
    # Which Auth Server (docs/AUTH_V2_PLAN.md). Switch with this line and a restart; both stay supported until
    # every site runs on oidc.
    #   legacy: the old Authentication-Server (AUTH_SERVER, AUTH_KEY HS256, login proxied by central)
    #   oidc:   the new Auth Server through auth_sdk (ES256 + JWKS, events; clients sign in on its login page)
    AUTH_PROVIDER: str = "legacy"
    # SECURITY_HARDENING_PLAN P6 (assessment M1): admin comes only from SNVR's "*" permission. True = the old rule
    # (a role named "Admin" is admin too); only as a short bridge while the Auth Server roles are fixed.
    AUTH_ADMIN_BY_ROLE_NAME: bool = False
    # P7: Swagger /docs, /redoc and /openapi.json (switch off in production, assessment L1)
    DOCS_ENABLED: bool = True
    # Web app served by central (docs/WEB_APP_SERVING_PLAN.md): put nvr_client's dist in this folder (relative =
    # next to main.py). No index.html there = API only, as before. Change of folder needs a restart; a new build
    # copied into it does not.
    WEB_APP_ENABLED: bool = True
    WEB_DIST_DIR: str = "web"
    AUTH_ISSUER: str = "http://localhost:5181"  # exactly the new Auth Server's ISSUER
    AUTH_API_URL: str = ""  # where central reaches it when that differs from the issuer (empty = issuer)
    AUTH_OIDC_CLIENT_ID: str = "snvr-a"  # confidential server client: events.read permissions.read users.read
    AUTH_OIDC_CLIENT_SECRET: str = ""  # never commit it
    AUTH_WEB_CLIENT_ID: str = "snvr-web"  # public clients, handed to the apps by GET /auth/config
    AUTH_DESKTOP_CLIENT_ID: str = "snvr-desktop"
    AUTH_CLIENT_SCOPES: str = "openid profile email"
    # Web sign-in on plain http (not https / localhost): the browser hides crypto.subtle there, so the web app
    # uses its own SHA-256 for PKCE. Test LANs only: password and tokens cross the network unencrypted.
    # docs/AUTH_HTTP_LAN_PLAN.md
    AUTH_ALLOW_HTTP: bool = False
    AUTH_STATE_PATH: str = "./data/auth-state.json"  # SDK keys + revocations, so a restart works during an outage
    AUTH_INSTANCE_ID: str = ""  # name on the Auth Server's Downstream Sync page (empty = saved / random)
    AUTH_MAX_STALENESS_SECONDS: int = 0  # 0 = keep serving through an outage (token lifetime is the limit)
    # Server-side web sign-in (docs/WEB_SERVER_LOGIN_PLAN.md, auth_sdk 0.4 WebLogin), oidc only:
    #   browser: the web app signs in itself (PKCE in the browser, tokens in the browser) - as before
    #   server:  central signs the browser in and gives it one HttpOnly cookie; no token in the browser, no CORS
    #            entry on the Auth Server. Desktop and API clients keep their Bearer tokens either way.
    AUTH_WEB_LOGIN: str = "browser"
    AUTH_WEB_REDIRECT_URI: str = ""  # server: http://<central>:8001/api/v1/auth/web/callback, set on snvr-web
    AUTH_WEB_CLIENT_SECRET: str = ""  # only if snvr-web is a confidential client (never commit it)
    AUTH_WEB_SESSION_DAYS: int = 14
    AUTH_WEB_SESSION_KEY: str = ""  # encrypts stored sessions; empty = derived from AUTH_OIDC_CLIENT_SECRET
    AUDIT_RETENTION_DAYS: int = 365

    # ---------------- External stream API + signed media links (docs/ESSI-Service-doc/40_EXTERNAL_STREAM_API_PLAN.md)
    # MEDIA_AUTH on: our own users' live / recorded / export links are signed too, and the media nodes (their own
    # MEDIA_AUTH=on) refuse unsigned ones. Outside API clients always get signed links.
    MEDIA_AUTH: bool = False
    # Shared with every media node's .env (never commit it). Empty = a random one per run (fine while MEDIA_AUTH
    # is off; recorded links then stop working after a central restart). At least 32 characters when on.
    MEDIA_TOKEN_SECRET: str = ""
    MEDIA_TOKEN_SECRET_OLD: str = ""  # accepted while the secret is being changed
    MEDIA_TOKEN_TTL_SECONDS: int = 7200  # our own users' links

    # ---------------- Node authentication (docs/NODE_AUTH_PLAN.md): signed central <-> node calls
    # off = as before (no checks); log = check and count unsigned / bad calls but let them through; enforce = refuse.
    NODE_AUTH: str = "off"
    NODE_AUTH_SECRET: str = ""  # central only; every node key is derived from it (>= 32 chars, never commit it)
    NODE_ENROLL_SECRET: str = ""  # the same in every node's .env; only used to register and receive the node key
    NODE_AUTH_SKEW_SECONDS: int = 300  # allowed clock difference for a signed call
    NODE_ENROLL_APPROVAL: bool = False  # a brand-new node name waits (OFFLINE) until an admin activates it
    # docs/V2_COMPAT_PLAN.md: refuse a brand-new node whose version is too old for this server. false = only warn.
    # Known nodes are never refused.
    REFUSE_OLD_NODES: bool = True
    # SECURITY_HARDENING_PLAN P1: with AUTH_ENABLED, NODE_AUTH=log is honoured only until this date (YYYY-MM-DD, at
    # most 7 days ahead); otherwise (and for NODE_AUTH=off) node calls are checked as if NODE_AUTH=enforce.
    NODE_AUTH_LOG_UNTIL: str = ""
    NODE_TOKEN_TTL_SECONDS: int = 600  # node-page token for web / desktop (status, logs, segments)
    EXT_LINK_TTL_DEFAULT: int = 7200
    EXT_VOD_TTL_MAX: int = 43200  # recorded links: range length + 1 h, capped here
    EXT_RATE_PER_SEC: float = 20.0
    EXT_RATE_BURST: int = 60
    EXT_CLIP_MAX_SECONDS: int = 1800
    # Central's address in the recorded-video links it returns (e.g. "http://192.168.1.3:8000"). Empty = the address
    # the outside server used to call the API (right unless central sits behind a proxy / NAT).
    EXT_PUBLIC_URL: str = ""

    # ---------------- Map view (docs/MAP_PLAN.md D1/D2): online map sources for now
    # vector = MapLibre style URL; raster = XYZ tile template (+ labels_url: a vector style whose labels go on top)
    MAP_STYLES: list[dict] = [
        {"key": "dark", "name": "Dark", "kind": "vector", "url": "https://tiles.openfreemap.org/styles/dark",
         "attribution": ""},
        {"key": "streets", "name": "Streets", "kind": "vector", "url": "https://tiles.openfreemap.org/styles/liberty",
         "attribution": ""},
        {"key": "satellite", "name": "Satellite", "kind": "raster",
         "url": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
         "labels_url": "https://tiles.openfreemap.org/styles/liberty",
         "attribution": "Imagery © Esri, Maxar, Earthstar Geographics"},
    ]
    MAP_DEFAULT_STYLE: str = "satellite"
    # 3D terrain (MAP_M2_PLAN.md §2.2): raster-dem tiles in terrarium encoding; empty = 2D only
    MAP_TERRAIN_URL: str = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
    MAP_TERRAIN_EXAGGERATION: float = 1.3
    MAP_DEFAULT_BOUNDS: list[float] = [73.0, 32.2, 80.5, 37.2]  # west, south, east, north (J&K)
    # Place search (docs/MAP_M2D_PLAN.md §1): the offline GeoNames list is always used when imported; the online
    # lookup (Nominatim-compatible) is off by default: searches would leave the site. Central calls it, never browsers.
    MAP_GEOCODER_ENABLED: bool = False
    MAP_GEOCODER_URL: str = "https://nominatim.openstreetmap.org/search"
    # India state outlines (docs/MAP_M2D_PLAN.md §2): built by tools/build_boundaries.py from the official boundary
    # file; relative paths are under central_manager/. Missing file = no state borders layer.
    MAP_BOUNDARIES_FILE: str = "data/map/india_boundaries.json"

    # ---------------- Real-time events for API clients over SSE (docs/ESSI-Service-doc/42_EXTERNAL_EVENTS_SSE_PLAN.md)
    SSE_ENABLED: bool = True  # off = nothing is published or kept; the SSE links answer 404
    SSE_REPLAY_EVENTS: int = 10000  # newest events kept in memory for Last-Event-ID replay
    SSE_HISTORY_HOURS: int = 24  # event log kept this long (replay after longer gaps + the history endpoint)
    SSE_QUEUE_MAX: int = 1000  # events waiting for one slow connection; beyond it the connection is closed
    SSE_HEARTBEAT_SECONDS: int = 15
    SSE_MOTION_MIN_GAP_SECONDS: int = 10  # at most one motion start per camera this often
    SSE_STATUS_MIN_GAP_SECONDS: int = 5  # a flapping camera sends only its latest state this often
    SSE_MAX_CONNECTIONS_DEFAULT: int = 5  # open SSE links per API client (the key's own value wins)
    SSE_TICKET_TTL_SECONDS: int = 60  # one-use ticket for browsers (EventSource cannot send X-API-Key)

    # ---------------- External Video Store (docs/ESSI-Service-doc/30_EXTERNAL_VIDEO_STORE_PLAN.md)
    # Files that did not come from our cameras (first source: ENS meeting recordings). Off = the ENS route answers 404.
    EXTVIDEO_ENABLED: bool = False
    EXTVIDEO_NODE_ID: int | None = None  # fixed storing node; empty = any healthy node with EXTVIDEO_ENABLED

    @field_validator("EXTVIDEO_NODE_ID", mode="before")
    @classmethod
    def _empty_is_none(cls, v):  # "EXTVIDEO_NODE_ID=" in .env means "any node"
        return None if isinstance(v, str) and not v.strip() else v

    EXTVIDEO_TTL_DAYS: int = 30  # delete files N days after they completed (0 = keep)
    EXTVIDEO_LINK_TTL_SECONDS: int = 21600  # signed play / download links (MEDIA_AUTH on)
    # ENS recordings -> Video Analytics (docs/ESSI-Service-doc/57_ENS_VA_ANALYTICS_PLAN.md)
    EXTVIDEO_VA_LINK_TTL: int = 3600  # signed MP4 link VA's worker downloads (Satark uses FIELD_VA_LINK_TTL)
    EXTVIDEO_VA_RETAIN_DAYS: int = 30  # a file sent to VA is kept at least this long (evidence)
    EXTVIDEO_LEASE_SECONDS: int = 300  # a node's claim on a download; renewed by its progress reports
    # ENS handoff: the contract of docs/essi-service-integration/ENS_VMS_INTEGRATION.md, never change it
    ENS_HMAC_SECRET: str = ""  # shared with ENS (VMS_API_HMAC_SECRET there); never commit it
    ENS_HMAC_SECRET_OLD: str = ""  # accepted while the key is being changed
    ENS_HMAC_SKEW_SECONDS: int = 300
    ENS_HANDOFF_PATH_PREFIX: str = "/api"  # ENS signs the path it calls, /api/v1/...
    ENS_DOWNLOAD_ORIGINS: str = ""  # comma list of exact origins, e.g. https://sentinel-bridge.samsara-smartworld.com
    ENS_MAX_ATTEMPTS: int = 5
    ENS_MAX_RECEIPTS: int = 4096

    # ---------------- Field Streams (docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md)
    # Phones / outside apps push live video to a node (WHIP, RTMP, SRT, RTSP) and upload their own clip; GIS + VA hooks.
    FIELD_ENABLED: bool = False
    FIELD_JOIN_SECONDS: int = 120  # a new session of the same device within this joins the open broadcast
    FIELD_FIRST_MEDIA_SECONDS: int = 90  # no video this long after the first session -> ended
    FIELD_RECONNECT_GRACE_SECONDS: int = 120  # video gone this long -> ended
    # Live stop (docs/ESSI-Service-doc/55_FIELD_LIVE_STOP_PLAN.md)
    FIELD_STOP_ON_REPORT: bool = True  # the report (sent when the officer presses Stop) ends the live at once
    # video gone and no heartbeat / new session this long -> ended: only the fallback when the officer's form (which
    # ends the live) never comes; Satark sends the form ~1 min after Stop (shah-ho-1 test 2026-12-10)
    FIELD_HEARTBEAT_LOST_SECONDS: int = 180
    FIELD_REUSE_CAMERAS: bool = True  # plan 56: one camera per phone, enabled again for each live
    FIELD_RELEASE_REJOIN_SECONDS: int = 30  # every session deleted and no new one this long -> ended
    FIELD_CLOSE_AFTER_HOURS: int = 24  # ended -> closed when no report / upload arrives
    FIELD_RETENTION_DAYS: int = 30  # default for a client without field_options.retention_days
    FIELD_PUBLISH_TOKEN_TTL: int = 600  # starting to publish; a running publisher is never cut
    FIELD_UPLOAD_LINK_TTL: int = 21600
    FIELD_MAX_UPLOAD_BYTES: int = 4 * 1024 ** 3
    FIELD_MAX_CHUNK_BYTES: int = 8 * 1024 ** 2
    FIELD_MAX_RELAY_UPLOADS: int = 8  # chunks passing through central at once (Satark relay)
    FIELD_UPLOAD_IDLE_HOURS: int = 6
    FIELD_HOOK_MAX_ATTEMPTS: int = 10
    FIELD_VA_LINK_TTL: int = 86400  # the signed clip link VA fetches
    FIELD_GIS_SOURCE: str = "satark"  # GIS upsert key part (10_GIS_STUDY.md §2)
    # GIS server (POST /api/v1/cameras). Plain http is allowed (Frigate's client insists on https).
    GIS_ENABLED: bool = False
    GIS_BASE_URL: str = ""
    GIS_API_KEY: str = ""  # never commit it
    GIS_TIMEOUT_SECONDS: float = 10.0
    # Video Analytics (POST /api/anpr/external-backfill; service-account login like the reference VMS)
    VA_ENABLED: bool = False
    VA_BASE_URL: str = ""
    VA_AUTH_URL: str = ""  # empty = no login (VA open on the LAN)
    VA_USERNAME: str = ""
    VA_PASSWORD: str = ""  # never commit it
    VA_PASSWORD_FILE: str = ""  # or read it from this file
    VA_APP_KEY: str = "VA"  # app_key sent with the VA service-account login
    VA_TIMEOUT_SECONDS: float = 10.0
    VA_POLL_SECONDS: int = 60
    VA_BACKFILL_TYPE: str = "satark"
    VA_LINK_ACCESS: str = "public"  # node address VA fetches clips from: public | lan
    # Satark adapter: the reference VMS's mobile_streams API, so the Satark app / relay changes nothing
    SATARK_COMPAT_ENABLED: bool = False
    SATARK_CLIENT_NAME: str = "satark"  # the API client (capability publish) Satark calls run as
    SATARK_AUTH_MODE: str = "login"  # login: Frigate-style login for one account | lan: no login, SATARK_ALLOWED_IPS
    SATARK_USERNAME: str = "satark"
    SATARK_PASSWORD_HASH: str = ""  # py tools/field_password.py  (never the plain password)
    SATARK_ALLOWED_IPS: str = ""  # lan mode: comma list of IPs / CIDRs of the Satark backend
    SATARK_SESSION_HOURS: int = 12  # frigate_token cookie lifetime

    # ---------------- Runtime settings (docs/ESSI-Service-doc/60_RUNTIME_SETTINGS_PLAN.md)
    # Settings → Integrations adds allow-lists, certificates, service addresses and feature pauses ON TOP of this
    # file, with no restart. false = that page is read-only for everyone (production: open it only for a change).
    RUNTIME_SETTINGS_EDIT: bool = True
    RUNTIME_ALLOW_LOOPBACK: bool = False  # tests only: allow 127.x / localhost entries from the UI

    @property
    def ens_download_origins(self) -> list[str]:
        return [o.strip() for o in self.ENS_DOWNLOAD_ORIGINS.split(",") if o.strip()]

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def db_url(self) -> str:
        if self.DATABASE_URL:
            return self.DATABASE_URL
        return (
            f"postgres://{quote(self.DB_USER)}:{quote(self.DB_PASSWORD)}"
            f"@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
