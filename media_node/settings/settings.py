import os
from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Identity / API
    NODE_NAME: str = "node-1"
    HOST: str = "0.0.0.0"
    PORT: int = 7100
    # Host/IP put into every client link (live, playback, downloads). "auto" = this PC's LAN IP
    # (utilities/netaddr.py). VPN/virtual addresses are never used, even if written here.
    PUBLIC_HOST: str = "auto"
    CAPACITY_CAMERAS: int = 100
    LOG_LEVEL: str = "INFO"

    # Central manager
    CENTRAL_URL: str = "http://127.0.0.1:8000"
    CENTRAL_TIMEOUT_SECONDS: float = 10.0

    # Storage
    DATA_DIR: Path = BASE_DIR / "data"
    RECORDINGS_DIR: Path = BASE_DIR / "data" / "recordings"
    EXPORTS_DIR: Path = BASE_DIR / "data" / "exports"
    EXPORT_MIN_FREE_BYTES: int = 1_073_741_824

    # MediaMTX
    MEDIAMTX_BIN: Path = BASE_DIR / "bin" / ("mediamtx.exe" if os.name == "nt" else "mediamtx")
    # Used only to make browser-compatible AAC for recorded listening. Video is never transcoded.
    FFMPEG_BIN: str = "ffmpeg"
    FFPROBE_BIN: str = "ffprobe"
    # Timeline hover previews (app/recordings/thumbnails.py): one JPEG per grid slot, made on demand.
    THUMBNAIL_GRID_SECONDS: int = 30
    THUMBNAIL_WIDTH: int = 240
    THUMBNAIL_CACHE_MAX: int = 2000  # in-memory LRU entries (~10 KB each)
    THUMBNAIL_JOBS: int = 2  # ffmpeg thumbnail runs allowed at once
    MEDIAMTX_API_PORT: int = 9997
    MEDIAMTX_METRICS_PORT: int = 9998
    RTSP_PORT: int = 8554
    RTP_PORT: int = 8000
    RTCP_PORT: int = 8001
    HLS_PORT: int = 8888
    HLS_VARIANT: str = "lowLatency"  # lowLatency | fmp4 | mpegts
    # Keep an explicit LL-HLS window for clients that deliberately play ~5s behind live.
    # Segment count provides history; the client, not this value, chooses playback latency.
    HLS_SEGMENT_COUNT: int = 15
    HLS_SEGMENT_SECONDS: float = 1.0
    HLS_PART_SECONDS: float = 0.2
    WEBRTC_PORT: int = 8889
    WEBRTC_UDP_PORT: int = 8189
    # Field Streams (docs/ESSI-Service-doc/51_FIELD_STREAMS_PLAN.md): phones on mobile data whose UDP is blocked fall
    # back to WebRTC over TCP on this port (0 = off). Open it (TCP) in the firewall like WEBRTC_UDP_PORT (UDP).
    WEBRTC_TCP_PORT: int = 8189
    FIELD_ENABLED: bool = True  # accept pushed video (publisher paths) and clip uploads
    FIELD_RTMP_ENABLED: bool = False  # also take RTMP pushes (drones, OBS): rtmp://node:RTMP_PORT/cam-N/main?t=...
    RTMP_PORT: int = 1935
    FIELD_SRT_ENABLED: bool = False  # also take SRT pushes: streamid=publish:cam-N/main:t:<token>
    SRT_PORT: int = 8890

    # H5 virtual ONVIF NVR. Desired enable/name come from central; the secret stays on this node.
    ONVIF_AUTH_MODE: str = "local"
    ONVIF_SERVER_USERNAME: str = ""
    ONVIF_SERVER_PASSWORD: str = ""
    ONVIF_RTSP_PORT: int = 8555
    ONVIF_AUTH_NONCE_SECONDS: int = 300

    # Recording
    SEGMENT_SECONDS: int = 60  # length of one recorded chunk
    PART_SECONDS: float = 1.0  # MediaMTX fMP4 fragment length (= max data lost on power cut)
    HLS_PART_TARGET_SECONDS: float = 4.0  # playback part length (grouped on keyframes)
    # Event recording (docs/EVENT_RECORDING_PLAN.md): cameras that can be in event mode record shorter chunks
    # (whole chunks are kept or deleted); a held chunk no event covers is deleted this long after its pre-event
    # seconds have passed (time for a late event to arrive); a camera down this long makes a video_loss event.
    EVENT_SEGMENT_SECONDS: int = 10
    EVENT_GRACE_SECONDS: int = 30
    VIDEO_LOSS_SECONDS: int = 15

    # Loops
    HEARTBEAT_INTERVAL_SECONDS: int = 5
    RECONCILE_INTERVAL_SECONDS: int = 5
    SCAN_INTERVAL_SECONDS: int = 5
    UPLOAD_INTERVAL_SECONDS: int = 3
    STATUS_INTERVAL_SECONDS: int = 10
    EVENT_INTERVAL_SECONDS: int = 5
    DELETION_INTERVAL_SECONDS: int = 60
    # ONVIF API targets (docs/SECURITY_HARDENING_PLAN.md P2): loopback cameras refused when MEDIA_AUTH is on (dev
    # simulators: leave MEDIA_AUTH off or set ONVIF_ALLOW_LOOPBACK); this node's own ports always refused; optional
    # comma-separated camera networks (CIDR) the add-camera / probe / snapshot routes may reach (empty = any LAN host)
    ONVIF_ALLOW_LOOPBACK: bool = False
    ONVIF_ALLOWED_NETS: str = ""
    ONVIF_CHECK_INTERVAL_SECONDS: float = 300  # camera reachable + clock offset (no login, see app/onvif/health.py)
    # Camera events from ONVIF PullPoint (docs/ONVIF_EVENTS_PLAN.md §5): node-wide switch, start-up pacing, timing
    ONVIF_EVENTS_ENABLED: bool = True
    ONVIF_EVENTS_CONCURRENCY: int = 20
    ONVIF_EVENTS_PULL_SECONDS: int = 10
    ONVIF_EVENTS_RENEW_SECONDS: int = 30
    # Camera analytics (docs/ONVIF_ANALYTICS_EVENTS_PLAN.md A4): new events per kind per minute per camera; above it
    # they are counted, not stored, and the status says "busy"
    ONVIF_ANALYTICS_PER_MINUTE: int = 30
    BACKFILL_INTERVAL_SECONDS: float = 5
    EXPORT_INTERVAL_SECONDS: float = 3
    EXPORT_FILE_TTL_HOURS: int = 24
    # Evidence export packages (docs/EVIDENCE_EXPORT_PLAN.md E1): parts wait here until the ZIP is built (a 16-camera
    # x 7-day package takes many hours), then the ZIP is kept as long as central says (its expiry) or this long.
    EXPORT_PACKAGE_PART_MAX_HOURS: int = 168
    EXPORT_PACKAGE_TTL_HOURS: int = 72

    # Disk protection: above MAX, delete oldest recordings until below TARGET.
    STORAGE_CHECK_INTERVAL_SECONDS: float = 10
    ADDRESS_CHECK_INTERVAL_SECONDS: float = 120  # re-detect the LAN IP (PUBLIC_HOST=auto)  # health / space of every storage volume

    # Signed media links (docs/ESSI-Service-doc/40_EXTERNAL_STREAM_API_PLAN.md §6). Off = everything plays without
    # a token, as before. On = MediaMTX asks this agent about every new viewer (RTSP / HLS / WebRTC) and recorded
    # media / export files need a valid token; viewers on this PC (127.0.0.1) are always allowed.
    MEDIA_AUTH: bool = False
    MEDIA_TOKEN_SECRET: str = ""  # the same as central's (never commit it)
    MEDIA_TOKEN_SECRET_OLD: str = ""

    # Node authentication (docs/NODE_AUTH_PLAN.md): calls to / from central are signed with this node's own key,
    # which central gives once at registration (signed with NODE_ENROLL_SECRET, the same value as central's).
    # off = as before; log = checked and logged, let through; enforce = unsigned / bad calls refused (401).
    NODE_AUTH: str = "off"
    NODE_ENROLL_SECRET: str = ""
    NODE_AUTH_SKEW_SECONDS: int = 300
    DOCS_ENABLED: bool = True  # SECURITY_HARDENING_PLAN P7: /docs + /openapi.json (off in production)
    # SECURITY_HARDENING_PLAN P1: with MEDIA_AUTH on (a secured site), NODE_AUTH=log is honoured only until this date
    # (YYYY-MM-DD, at most 7 days ahead); otherwise (and for off) incoming central calls are checked as enforce.
    NODE_AUTH_LOG_UNTIL: str = ""
    # Browser origins allowed to read this node's API (web client). Comma list; "*" = any (the old behaviour).
    CORS_ORIGINS: str = "*"
    # Recorded HLS keeps playing past the link's expiry while the player keeps fetching (D-E9, §6.5)
    HLS_STICKY_IDLE_SECONDS: int = 30
    HLS_STICKY_MAX_HOURS: float = 0  # 0 = no limit

    # External Video Store (docs/ESSI-Service-doc/30_EXTERNAL_VIDEO_STORE_PLAN.md §6): this node downloads and keeps
    # files that did not come from our cameras (ENS meeting recordings). Its own folder, never touched by camera
    # retention. Needs internet out to the ENS host (443).
    EXTVIDEO_ENABLED: bool = False
    EXTVIDEO_DIR: Path = Path("./data/external_videos")
    EXTVIDEO_MIN_FREE_GB: float = 20.0  # never fill the disk below this
    EXTVIDEO_DOWNLOAD_PROXY: str = ""  # e.g. http://proxy:3128 where only a proxy reaches the internet
    EXTVIDEO_INTERVAL_SECONDS: float = 5
    # extra certificate(s) to trust for ENS downloads (PEM; e.g. a LAN ENS with a self-signed cert), on top of the
    # normal CA list. Relative paths are relative to the media_node folder. Certificate checks are never switched off.
    EXTVIDEO_CA_FILE: str = ""
    DISK_MAX_USED_PERCENT: float = 95.0
    DISK_TARGET_USED_PERCENT: float = 92.0
    DISK_MIN_KEEP_HOURS: float = 1.0  # never auto-delete recordings younger than this

    @field_validator("DATA_DIR", "RECORDINGS_DIR", "EXPORTS_DIR", "MEDIAMTX_BIN", "EXTVIDEO_DIR")
    @classmethod
    def relative_to_base(cls, v: Path) -> Path:
        """Relative paths in .env are relative to the media_node folder, not the working directory."""
        return (v if v.is_absolute() else BASE_DIR / v).resolve()

    @field_validator("FFMPEG_BIN", "FFPROBE_BIN")
    @classmethod
    def bundled_ffmpeg(cls, v: str) -> str:
        """A bare name that is not on PATH falls back to the copy shipped in media_node/bin (next to MediaMTX)."""
        import shutil
        if v and os.sep not in v and "/" not in v and not shutil.which(v):
            bundled = BASE_DIR / "bin" / (v if v.lower().endswith(".exe") or os.name != "nt" else v + ".exe")
            if bundled.is_file():
                return str(bundled)
        return v

    @property
    def public_host(self) -> str:
        from utilities.netaddr import public_host

        return public_host(self.PUBLIC_HOST)

    @property
    def api_url(self) -> str:
        return f"http://{self.public_host}:{self.PORT}"

    @property
    def mediamtx_api(self) -> str:
        return f"http://127.0.0.1:{self.MEDIAMTX_API_PORT}"

    @property
    def db_path(self) -> Path:
        return self.DATA_DIR / "node_state.sqlite3"

    @property
    def onvif_credentials_configured(self) -> bool:
        return bool(self.ONVIF_SERVER_USERNAME and self.ONVIF_SERVER_PASSWORD)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
