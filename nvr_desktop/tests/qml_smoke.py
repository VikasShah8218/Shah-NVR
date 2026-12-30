"""Real desktop/QML smoke runner, isolated settings, fixtures and no network.

Run via test_desktop_qml.py so Qt and libmpv live in a dedicated process.
"""
import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QSG_RHI_BACKEND"] = "software"
os.environ["RENDER_MODE"] = "cpu"

from PySide6.QtCore import Q_ARG, QCoreApplication, QEvent, QMetaObject, QObject, QSettings, Qt, QUrl, qInstallMessageHandler
from PySide6.QtQml import QQmlComponent
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtTest import QTest
from unittest.mock import patch

from app.core.api.models import Camera, OnvifDiscovered
from app.core.auth.session import LOCAL_ADMIN
from app.core.poller import Poller
from app.core.preferences import Preferences
from app.core.store import BaseStore
from app.features.cameras.store import _decorate
from tests.test_api import CAMERA
from tests.test_onvif import DISCOVERED, PROBE
from tests.test_encoder import immediate, mock_api


def playback_iso(ms: float) -> str:
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat()


def walk(obj):
    seen = set()
    todo = [obj]
    while todo:
        current = todo.pop()
        if current in seen:
            continue
        seen.add(current)
        yield current
        todo.extend(current.children())
        if isinstance(current, QQuickWindow):
            todo.append(current.contentItem())
        if isinstance(current, QQuickItem):
            todo.extend(current.childItems())


def main():
    import main as desktop

    output = Path(sys.argv[1])
    output.mkdir(parents=True, exist_ok=True)
    original_init = Preferences.__init__

    def isolated_init(self, parent=None):
        original_init(self, parent)
        self._store = QSettings(str(output / "settings.ini"), QSettings.Format.IniFormat)

    messages = []
    previous = qInstallMessageHandler(lambda kind, context, message: messages.append(message))
    try:
        with patch.object(Preferences, "__init__", isolated_init), \
             patch.object(Poller, "start", lambda self, **kw: None), \
             patch.object(BaseStore, "fetch", lambda *a, **kw: None):
            app, engine, stores = desktop.build_app()
            assert engine.rootObjects(), messages
            window = engine.rootObjects()[0]
            router, cameras = stores["Router"], stores["Cameras"]
            camera = _decorate(Camera.model_validate({**CAMERA, "model": "AXIS M1125", "manufacturer": "AXIS",
                "onvif_host": "192.168.1.241", "clock_offset_seconds": -12}).to_qml())
            manual = _decorate(Camera.model_validate({**CAMERA, "id": 2, "name": "Manual disabled",
                "enabled": False, "model": None}).to_qml())
            cameras._apply([camera, manual], 2)
            cameras._set_loading(False)
            # Pickers and the live sidebar use the small searchable list (CameraOptionsStore).
            options = [{"id": 1, "name": "Gate", "enabled": True, "has_ptz": False, "profiles": ["main"],
                        "status": "RECORDING", "node_id": 2},
                       {"id": 2, "name": "Manual disabled", "enabled": False, "has_ptz": False, "profiles": ["main"],
                        "status": "DISABLED", "node_id": None}]
            for name in ("LiveCameras", "PlaybackCameras", "EncoderCameras"):
                stores[name]._set(options, 2)
                stores[name]._set_loading(False)
            stores["Cluster"]._apply({"cameras_total": 2, "cameras_enabled": 1, "record_streams": 1,
                "streams_by_status": {"RECORDING": 1},
                "nodes_by_state": {"ACTIVE": 1}, "segments_last_hour": 10, "segments_total": 100})

            def settle():
                for _ in range(3):
                    app.processEvents()
                    QTest.qWait(20)

            def texts():
                return [o.property("text") for o in walk(window) if o.metaObject().indexOfProperty("text") >= 0]

            def visible(name):  # walk(): Repeater delegates are not QObject children
                item = next((o for o in walk(window) if o.objectName() == name), None)
                return item is not None and bool(item.property("visible"))

            def any_visible(name):  # several delegates share one name (e.g. a Play button per file)
                return any(o.objectName() == name and bool(o.property("visible")) for o in walk(window))

            # Sign-in (docs/DESKTOP_AUTH_PLAN.md): with auth on and nobody signed in only the login form shows;
            # no page is loaded. The rest of the smoke runs with auth off (the built-in local admin).
            auth = stores["Auth"]
            auth._enabled = True
            auth._ended_reason = "Your session ended. Please sign in again."
            auth._set_state("signed_out")
            settle()
            assert visible("loginUser") and visible("loginPassword") and visible("signInButton"), texts()
            assert "Your session ended. Please sign in again." in texts()
            assert not visible("nav-dashboard")
            assert window.grabWindow().save(str(output / "login.png"))
            # new Auth Server (docs/DESKTOP_AUTH_V2_PLAN.md): the browser button instead of the password form,
            # then the waiting screen while the browser is open
            from app.core.auth.oauth import OidcConfig
            auth._mode, auth._oidc = "oidc", OidcConfig("http://auth.example:5181", "snvr-desktop")
            auth._set_state("signed_out")
            settle()
            assert visible("browserSignInButton") and not visible("loginPassword"), texts()
            assert "auth.example:5181" in texts()
            assert window.grabWindow().save(str(output / "login-oidc.png"))
            auth._sign_in_link = "http://auth.example:5181/oauth/authorize?x=1"
            auth._set_state("waiting_browser")
            settle()
            assert visible("cancelBrowserButton") and visible("copyLinkButton") and visible("openAgainButton"), texts()
            assert not visible("browserSignInButton")
            assert window.grabWindow().save(str(output / "login-waiting.png"))
            auth._mode, auth._oidc, auth._sign_in_link = "legacy", None, ""
            auth._set_state("unreachable")
            settle()
            assert visible("retryButton"), texts()
            auth._enabled, auth._user, auth._ended_reason = False, dict(LOCAL_ADMIN), ""
            auth._set_state("disabled")
            settle()
            assert visible("nav-access") and visible("nav-audit") and not visible("userMenuButton")

            # Exercise the exact delegate contract that the old `model` role broke.
            engine.rootContext().setContextProperty("CameraRows", cameras.model)
            component = QQmlComponent(engine)
            component.setData(b'''import QtQuick
Item {
    Repeater {
        model: CameraRows
        delegate: Item {
            required property var model
            objectName: "role-" + model.id
            property string cameraName: model.name
            property bool cameraEnabled: model.enabled
            property var hardwareModel: model.deviceModel
        }
    }
}''', QUrl())
            role_root = component.create()
            assert role_root is not None, [e.toString() for e in component.errors()]
            first = next(o for o in walk(role_root) if o.objectName() == "role-1")
            assert first.property("cameraName") == "Gate"
            assert first.property("cameraEnabled") is True
            assert first.property("hardwareModel") == "AXIS M1125"
            second = next(o for o in walk(role_root) if o.objectName() == "role-2")
            assert second.property("cameraEnabled") is False

            stores["Prefs"].liveSidebarTab = "all"  # the flat camera list (the group tree is checked below)
            access = stores["Access"]
            access._apply_subjects({"roles": [{"key": "Admin", "name": "Admin"}, {"key": "Viewer", "name": "Viewer"}],
                                    "users": [{"key": "1", "username": "shah", "display_name": "Mr Shah",
                                               "roles": ["Admin"], "is_active": True}]})
            access._apply_summary([{"subject_type": "role", "subject": "Viewer", "all_cameras": False, "groups": 2,
                                    "cameras": 1}])
            access._set_loading(False)
            stores["AuditLog"]._apply([{"id": 1, "at": "2026-11-11T10:00:00Z", "user_id": 1, "username": "shah",
                                        "action": "auth.login", "method": "POST", "path": "/api/v1/auth/login",
                                        "camera_id": None, "status": "ok", "detail": None, "ip": "127.0.0.1",
                                        "detailText": ""}], 1)
            stores["AuditLog"]._set_loading(False)
            for page in ("cameras", "live", "playback", "dashboard", "discover", "nodes", "assignments", "groups",
                         "map", "access", "audit", "settings"):
                router.go(page)
                settle()
                if page == "map":  # CPU render mode draws the map too now (forced WebGL, docs/DESKTOP_MAP_PLAN.md §9)
                    assert "The map needs GPU drawing" not in texts(), (texts(), messages)
                if page in ("cameras", "live", "playback"):
                    assert "Gate" in texts(), (page, texts(), messages)
                if page == "cameras":
                    assert "Manual disabled" in texts()
                    assert window.grabWindow().save(str(output / "cameras.png"))
                    # Pagination (2026-11-10): with 120 cameras the pager shows "Page 1 / 3".
                    cameras._apply([camera, manual], 120)
                    settle()
                    pager = window.findChild(QObject, "camerasPager")
                    assert pager is not None and pager.property("visible") and "Page 1 / 3" in texts(), texts()
                    assert window.grabWindow().save(str(output / "cameras-paged.png"))
                    cameras._apply([camera, manual], 2)
                if page == "settings":
                    # Settings -> Integrations (docs/DESKTOP_PARITY_PLAN.md D2)
                    integ = stores["Integrations"]
                    integ.fetch = lambda *a, **k: None  # no central in the smoke
                    integ._data = {"edit_enabled": True, "lock_reason": None, "status": {
                        "ens_key_set": True, "ens_key_fingerprint": "68f53d7f", "satark_auth_mode": "login",
                        "satark_login_set": True, "gis_key_set": False, "va_account_set": True,
                        "last_change_key": "ENS_DOWNLOAD_ORIGINS", "last_change_by": "admin",
                        "last_change_at": "2026-12-14T10:00:00Z"}, "entries": [
                        {"key": "EXTVIDEO_ENABLED", "group": "ens", "kind": "switch", "label": "Accept meeting recordings",
                         "help": "Pause stops new downloads.", "env": True, "ui": None, "effective": True,
                         "source": "env", "editable": True},
                        {"key": "ENS_DOWNLOAD_ORIGINS", "group": "ens", "kind": "list", "item": "origin",
                         "label": "ENS download addresses", "env": ["http://192.168.1.103:18260"],
                         "ui": ["https://192.168.1.103:8445"], "effective": [], "source": "ui", "editable": True},
                        {"key": "EXTVIDEO_CA_PEMS", "group": "ens", "kind": "certs", "label": "Trusted ENS certificates",
                         "certs": [{"subject": "CN=ens-lan", "names": ["192.168.1.103"], "not_after": "2027-01-05T00:00:00Z",
                                    "days_left": 21, "fingerprint": "ab" * 32, "self_signed": True}],
                         "ui_pems": ["pem"], "editable": True},
                        {"key": "VA_BASE_URL", "group": "va", "kind": "value", "item": "url", "label": "VA address",
                         "env": "http://192.168.1.103:18080", "ui": None, "effective": "http://192.168.1.103:18080",
                         "source": "env", "editable": True}]}
                    integ.changed.emit()
                    tabs = window.findChild(QObject, "settingsTabs")
                    assert tabs is not None and tabs.property("visible"), "Integrations tab for admins"
                    tabs.setProperty("current", "integrations")
                    QMetaObject.invokeMethod(tabs, "picked", Q_ARG(str, "integrations"))
                    settle()
                    for want in ("Server integrations", "ENS key 68f53d7f", "GIS key not set", "ENS meeting recordings",
                                 "Accept meeting recordings", "https://192.168.1.103:8445", "Video Analytics",
                                 "Test login", "self-signed"):
                        assert any(want in t for t in texts()), (want, texts())
                    assert window.grabWindow().save(str(output / "settings-integrations.png"))
                    QMetaObject.invokeMethod(tabs, "picked", Q_ARG(str, "app"))
                    settle()
                if page == "access":
                    assert "Viewer" in texts() and "2 groups · 1 camera" in texts(), texts()
                    access.select("role", "Viewer", "Viewer")
                    access._set_grants({"subject_type": "role", "subject": "Viewer", "all_cameras": False,
                                        "groups": [{"id": 7, "name": "Anantnag"}], "cameras": [{"id": 1, "name": "Gate"}]})
                    settle()
                    assert visible("grantEditor") and "Anantnag" in texts(), texts()
                    assert window.grabWindow().save(str(output / "access.png"))
                if page == "audit":
                    assert "auth.login" in texts(), texts()
                    assert visible("auditAction") and "All actions" in texts(), texts()  # web's action choices
                    assert window.grabWindow().save(str(output / "audit.png"))
                if page == "live":
                    stores["Live"]._set_grid_total(40)  # 4 per page -> 10 grid pages
                    settle()
                    assert "10 pages" in texts() and window.findChild(QObject, "gridNext") is not None, texts()

            # API clients (docs/DESKTOP_PARITY_PLAN.md D3): list, form, recent requests, the key shown once
            ac = stores["ApiClients"]
            ac.fetch = lambda *a, **k: None  # no central in the smoke
            ac._clients, ac._known = [{"id": 3, "name": "Preksha", "description": None, "enabled": True,
                                       "expires_at": None, "all_cameras": False,
                                       "scopes": [{"kind": "group", "ref_id": 7, "label": "Anantnag"}],
                                       "protocols": ["rtsp", "hls"], "allowed_ips": [], "link_ttl_seconds": 7200,
                                       "access": "lan", "capabilities": ["view", "publish", "events"],
                                       "field_options": {"gis": True}, "event_options": {}, "key_prefix": "ab12",
                                       "request_count": 42, "created_at": "2026-12-01T10:00:00Z",
                                       "created_by": "admin", "last_used_at": "2026-12-14T09:00:00Z",
                                       "last_ip": "192.168.5.180"}], True
            ac._dups = [{"name": "Gate", "ids": "#1, #9"}]
            ac.listChanged.emit()
            router.go("apiclients")
            settle()
            assert visible("nav-apiclients") and visible("apiClient-Preksha"), texts()
            ac.select(3)
            ac._usage = [{"at": "14 Dec 2026, 14:30:00", "action": "live", "ok": True, "camera": "camera #1",
                          "ip": "192.168.5.180", "error": ""}]
            ac.usageChanged.emit()
            settle()
            for want in ("API CLIENT · KEY SNX_AB12_…", "Protocols", "Push video (Field streams)", "Register on the GIS map",
                         "Real-time events (SSE)", "Anantnag", "Recent requests", "camera #1",
                         "1 camera name is used more than once"):
                assert any(want in t for t in texts()), (want, texts())
            assert window.grabWindow().save(str(output / "apiclients.png"))
            ac._show_key("Preksha", "snx_ab12_SMOKEKEY")
            settle()
            assert window.findChild(QObject, "apiKeyDialog").property("visible") and "snx_ab12_SMOKEKEY" in texts()
            assert window.grabWindow().save(str(output / "apiclients-key.png"))
            QMetaObject.invokeMethod(window.findChild(QObject, "apiKeyDialog"), "close")
            settle()
            assert ac.newKey == "", "the key is forgotten when the dialog closes"

            # Field streams (docs/DESKTOP_PARITY_PLAN.md D4): status tiles, list, one broadcast in the sheet
            from tests.test_field import DETAIL as FIELD_DETAIL, ROW as FIELD_ROW
            from app.features.field import format as field_fmt
            fs, fd = stores["Field"], stores["FieldDetail"]
            fs.fetch = lambda *a, **k: None
            fd.fetch = lambda *a, **k: None
            fs._status = {"enabled": True, "live": 1, "reconnecting": 0, "today": 3, "uploads_active": 1,
                          "analytics_running": 0, "hook_failures": 2, "gis_enabled": True, "va_enabled": False,
                          "va_login": False, "satark_enabled": True, "satark_auth_mode": "key",
                          "satark_client": "satark", "publish_clients": 1}
            fs.statusChanged.emit()
            fs._apply([field_fmt.broadcast_row(FIELD_ROW)], 1)
            router.go("field")
            settle()
            assert visible("nav-field") and any_visible("fieldRow"), texts()
            for want in ("1 live", "1 uploading", "2 failed hand-offs", "Officer Rao", "Field app went silent", "GIS done"):
                assert any(want in t for t in texts() if t), (want, texts())
            assert window.grabWindow().save(str(output / "field.png"))
            sheet = window.findChild(QObject, "fieldSheet")
            fd.openBroadcast("fb_1")
            fd._set_loading(False)
            fd._b = FIELD_DETAIL
            fd.broadcastChanged.emit()
            QMetaObject.invokeMethod(sheet, "open")
            settle()
            for want in ("Report", "asked: anpr", "Blacklisted JK01 1234", "<b>not html</b>", "rao.mp4", "Uploading 25%",
                         "Hand-offs", "VA down", "Connections (2)", "heartbeat lost"):
                assert any(want in t for t in texts() if t), (want, texts())
            assert any_visible("fieldClipPlay") and visible("fieldDelete") and not visible("fieldEnd")
            assert window.grabWindow().save(str(output / "field-sheet.png"))
            QMetaObject.invokeMethod(sheet, "close")
            settle()

            # Exports (docs/EVIDENCE_EXPORT_PLAN.md E1): package list, one package in the sheet, the evidence dialog
            from tests.test_exports_page import package as export_package
            from app.features.exports import format as export_fmt
            xs = stores["Exports"]
            xs.fetch = lambda *a, **k: None
            xs._set_loading(False)
            xs._apply([export_fmt.package_row(export_package()),
                       export_fmt.package_row(export_package(state="READY", id="p2", reference="<b>not html</b>",
                                                             zip_size_bytes=3 * 1024 ** 3))], 2)
            router.go("exports")
            settle()
            assert visible("nav-exports") and any_visible("packageRow"), texts()
            for want in ("FIR 02/2026", "Exporting", "Ready", "<b>not html</b>", "3.0 GB"):
                assert any(want in t for t in texts() if t), (want, texts())
            assert window.grabWindow().save(str(output / "exports.png"))
            sheet = window.findChild(QObject, "packageSheet")
            xs._open_id = "p2"
            xs._detail = export_package(state="READY", id="p2", zip_size_bytes=3 * 1024 ** 3, zip_sha256="ab" * 32,
                                        expires_at="2026-12-19T10:00:00Z", zip_name="x.zip")
            xs.detailChanged.emit()
            QMetaObject.invokeMethod(sheet, "open")
            settle()
            for want in ("Download ZIP (3.0 GB)", "ab" * 32, "Gate", "Lobby", "1 failed", "Kept until"):
                assert any(want in t for t in texts() if t), (want, texts())
            QTest.qWait(400)  # the drawer slides in
            assert visible("packageDownload")
            assert window.grabWindow().save(str(output / "exports-sheet.png"))
            QMetaObject.invokeMethod(sheet, "close")
            settle()
            dialog = window.findChild(QObject, "evidenceDialog")
            QMetaObject.invokeMethod(dialog, "openWith", Q_ARG("QVariant", [{"id": 1, "name": "Gate"}]))
            xs._estimate = {"parts": 2, "bytes": 1024 ** 3, "recorded_seconds": 7000, "cameras": [
                {"camera_id": 1, "name": "Gate", "recorded": True, "parts": 2, "bytes": 1024 ** 3, "gaps": [{"seconds": 200}]}]}
            xs.dialogChanged.emit()
            settle()
            assert visible("evidenceReference") and visible("evidenceCreate"), texts()
            for want in ("Cameras (1/16)", "2 files", "Gate"):
                assert any(want in t for t in texts() if t), (want, texts())
            assert window.grabWindow().save(str(output / "exports-dialog.png"))
            QMetaObject.invokeMethod(dialog, "close")
            settle()
            # E2: this NVR's key fingerprint and the "Verify a package" result
            xs._fingerprint = "AB12 " * 15 + "CD34"
            xs.keyChanged.emit()
            verify_dialog = window.findChild(QObject, "verifyDialog")
            QMetaObject.invokeMethod(verify_dialog, "open")
            xs._verify = {"path": "D:/evidence/FIR_02-2026.zip", "valid": False, "title": "NOT VALID",
                          "note": "The package was changed, is incomplete, or was not signed by this NVR.",
                          "facts": [{"label": "Reference", "value": "FIR 02/2026"}, {"label": "Files", "value": "11 of 12 checked"}],
                          "problems": ["SHA-256 differs (file changed): Gate/2026-07-17_1400-1500.mp4"]}
            xs.verifyChanged.emit()
            settle()
            assert visible("keyFingerprint") and visible("verifyPackage") and visible("verifyTitle"), texts()
            for want in ("NOT VALID", "11 of 12 checked", "SHA-256 differs", "Signing key fingerprint: AB12"):
                assert any(want in t for t in texts() if t), (want, texts())
            assert window.grabWindow().save(str(output / "exports-verify.png"))
            QMetaObject.invokeMethod(verify_dialog, "close")
            settle()

            # License (docs/LICENSING_PLAN.md L5): Settings -> License, the banner, unlicensed pages hidden
            from tests.test_license_page import lic as license_data
            lics = stores["License"]
            lics.fetch = lambda *a, **k: None
            lics._set(license_data(state="expiring", message="The license ends in 12 days", days_left=12))
            router.go("settings", 0, {"tab": "license"})
            settle()
            assert visible("licenseTab") and visible("licenseBanner") and visible("licenseActivate"), texts()
            for want in ("Small", "AB12-CD34", "23 / 32", "1 / 1", "Ending soon", "The license ends in 12 days",
                         "#4242"):
                assert any(want in t for t in texts() if t), (want, texts())
            assert not visible("nav-exports") and not visible("nav-extvideo") and visible("nav-events"), "licensed nav"
            assert window.grabWindow().save(str(output / "license.png"))
            lics._set(license_data(state="active", tier="Large",
                                   enabled=[f["key"] for f in license_data()["features"]]))
            settle()
            assert not visible("licenseBanner") and visible("nav-exports"), "Large: banner gone, pages back"

            # External videos (docs/ESSI-Service-doc/32_EXTERNAL_VIDEO_DESKTOP_PLAN.md): status tiles, meetings,
            # the meeting panel with files / participants, the player bar and the large view.
            from app.features.extvideo.format import collection_row
            ext, det = stores["ExtVideos"], stores["ExtVideoDetail"]
            ext._status = {"enabled": True, "ens_key_set": True, "ens_key_fingerprint": "68f53d7f",
                           "ens_origins": ["http://192.168.1.3:8765"], "ttl_days": 30, "stored_bytes": 898182196,
                           "counts": {"completed": 1, "error": 1}, "nodes": [{"node_id": 2, "name": "node-1",
                           "online": True, "enabled": True, "free_bytes": 111e9, "chosen": True}]}
            ext.statusChanged.emit()
            meeting = {"id": 5, "source": "ens", "source_system": "trinetra", "external_ref": "bridge-ho1test01",
                       "title": "Notify Meeting - Simulated session", "started_at": "2026-12-05T10:00:00Z",
                       "created_at": "2026-12-05T11:00:00Z", "participant_count": 2, "items_total": 2,
                       "items_ready": 1, "items_failed": 1, "items_active": 0, "total_bytes": 898182196}
            ext._apply([collection_row(meeting)], 1)
            ext._set_loading(False)
            router.go("extvideo")
            settle()
            assert visible("nav-extvideo") and "Notify Meeting - Simulated session" in texts(), "meeting row"
            assert "key 68f53d7f" in texts() and "1 failed" in texts(), "status tiles"
            assert window.grabWindow().save(str(output / "extvideo.png"))
            sheet = window.findChild(QObject, "extSheet")
            assert sheet is not None
            det.open(5)
            QMetaObject.invokeMethod(sheet, "open")
            det._apply({**meeting, "description": "Made by the smoke", "reason": "external_meeting_ended",
                        "alert": {"message": "Simulated alert", "event_type": "test"},
                        "created_by": {"display_name": "Control Room 1"},
                        "participants": [{"identity": "t:1", "display_name": "Participant 1", "role": "participant"}],
                        "files": [{"id": "ev_1", "original_filename": "1.mkv", "scope": "room_composite",
                                   "status": "completed", "content_type": "video/mp4", "size_bytes": 898182196,
                                   "size_expected": 979657783, "received_bytes": 979657783,
                                   "duration_seconds": 4161.6, "attempts": 1, "node_name": "node-1",
                                   "created_at": "2026-12-05T11:00:00Z"},
                                  {"id": "ev_2", "original_filename": "p1.mp4", "scope": "participant",
                                   "participant_name": "Participant 1", "status": "error", "content_type": "video/mp4",
                                   "size_bytes": 0, "size_expected": 1000, "received_bytes": 0, "attempts": 5,
                                   "last_error": "Link expired", "created_at": "2026-12-05T11:00:00Z"}]})
            det._set_loading(False)
            settle()
            assert "Whole meeting" in texts() and "Participant: Participant 1" in texts(), texts()
            assert "Link expired" in texts() and "Simulated alert (test)" in texts(), texts()
            assert visible("extDeleteMeeting") and any_visible("extPlay"), "delete / play buttons"
            assert window.grabWindow().save(str(output / "extvideo-sheet.png"))
            # Video Analytics panel + send dialog (docs/DESKTOP_PARITY_PLAN.md D1)
            det._va = {"enabled": True, "jobs": [
                {"id": 7, "item_id": "ev_1", "filename": "1.mkv", "process_id": "meeting_5_ab12cd34", "modes": ["anpr"],
                 "status": "running", "remote_status": "processing", "detections": 3, "last_error": None,
                 "created_at": "2026-12-05T11:10:00Z", "finished_at": None, "created_by": "admin"},
                {"id": 6, "item_id": "ev_1", "filename": "1.mkv", "process_id": "meeting_5_00aa11bb", "modes": ["frs"],
                 "status": "failed", "remote_status": None, "detections": None, "last_error": "VA refused the file",
                 "created_at": "2026-12-05T11:05:00Z", "finished_at": None, "created_by": "admin"}]}
            det.vaChanged.emit()
            settle()
            assert "VA Analysing · 3" in texts() and "VA refused the file" in texts(), texts()
            assert visible("extVaSend"), "Send to VA button"
            QMetaObject.invokeMethod(window.findChild(QObject, "extVaSend"), "clicked")
            settle()
            va_dialog = window.findChild(QObject, "extVaDialog")
            assert va_dialog.property("visible") and va_dialog.property("chosenCount") == 1, "main recording chosen"
            assert "Send 1 file" in texts() and "Number plates (ANPR)" in texts(), texts()
            assert window.grabWindow().save(str(output / "extvideo-va.png"))
            QMetaObject.invokeMethod(va_dialog, "close")
            settle()
            det._refreshed = True  # no link refresh in the smoke (it would call central)
            det._playing_id, det._playing_url, det._playing_label = "ev_1", (output / "none.mp4").as_uri(), "Whole meeting"
            det._playing_seq += 1
            det.playingChanged.emit()
            settle()
            assert any_visible("extSeek") and any_visible("extPlayPause"), "player bar"
            assert window.grabWindow().save(str(output / "extvideo-player.png"))
            large = window.findChild(QObject, "extLargeView")
            QMetaObject.invokeMethod(large, "open")
            settle()
            assert large.property("opened") or large.property("visible")
            assert window.grabWindow().save(str(output / "extvideo-large.png"))
            QMetaObject.invokeMethod(large, "close")
            settle()
            det.stopPlaying()
            QMetaObject.invokeMethod(sheet, "close")
            settle()
            ext._status = {"enabled": False}
            ext.statusChanged.emit()
            settle()
            assert visible("extOff"), "module off"
            router.go("dashboard")
            settle()

            # Playback parity (2026-11-09): bookmark markers (point + range), the bookmarks panel, the
            # add dialog and the new transport buttons render without QML warnings.
            router.go("playback")
            settle()
            bookmarks, playback = stores["Bookmarks"], stores["Playback"]
            day = playback.day
            bookmarks._day_markers = [
                {"id": "bookmark-1", "t": day + 3_600_000, "end_t": None, "kind": "bookmark",
                 "label": "Truck at gate", "color": "#ef4444"},
                {"id": "bookmark-2", "t": day + 7_200_000, "end_t": day + 7_500_000, "kind": "bookmark",
                 "label": "vehicle: Car", "color": ""},
            ]
            bookmarks.markersChanged.emit()
            bookmarks._rows = [{"id": 1, "camera_id": 1, "camera_name": "Gate", "profile": "main",
                                "start_time": "2026-11-09T01:00:00+00:00", "end_time": None, "note": "Truck at gate",
                                "label": "vehicle", "color": "#ef4444", "startMs": day + 3_600_000, "endMs": 0}]
            bookmarks.rowsChanged.emit()
            settle()
            assert len(bookmarks.markers) == 2 and bookmarks.markers[1]["width"] is not None
            assert "Truck at gate" in texts() and "Bookmarks" in texts(), texts()
            assert window.findChild(QObject, "reverseButton") is not None
            add = window.findChild(QObject, "addBookmarkButton")
            assert add is not None
            QMetaObject.invokeMethod(add, "click")
            settle()
            note = window.findChild(QObject, "bookmarkNote")
            assert note is not None and note.property("visible"), "bookmark dialog did not open"
            assert window.grabWindow().save(str(output / "playback-bookmarks.png"))
            QTest.keyClick(window, Qt.Key.Key_Escape)
            settle()

            # Synchronized playback (docs/DESKTOP_PARITY_IMPLEMENTATION.md): 3 then 6 cameras, every layout, enlarge,
            # back to one. Not started (t=0) and no timelines (fetch is off): no tile gets a URL, so no mpv (R5).
            sync = stores["Sync"]
            assert visible("syncAddCamera") and not visible("syncGrid")
            sync.openMany([1, 2, 3], 0)
            settle()
            assert sync.active and visible("syncGrid") and visible("syncBar") and visible("timelineLanes"), texts()
            assert visible("syncChips") and visible("syncAddChip") and not visible("syncAddCamera")
            assert not visible("playbackCameraPicker") and "Click on the timeline to start playback" in texts()
            for layout in ("auto", "1", "1+1", "1+2", "2x2", "3x2", "focus"):
                sync.setLayout(layout)
                settle()
            sync.setLayout("auto")
            sync.toggleEnlarge(2)
            settle()
            assert "One camera enlarged · double-click or Esc to go back" in texts(), texts()
            sync.clearEnlarge()
            for cid in (4, 5, 6):
                sync.addCamera(cid)
            settle()
            assert len(sync.order) == 6 and len(sync.tiles) == 6
            assert window.grabWindow().save(str(output / "playback-sync-6.png"))
            sync.setLayout("focus")
            settle()
            assert window.grabWindow().save(str(output / "playback-sync-focus.png"))
            for cid in (6, 5, 4, 3, 2):
                sync.removeCamera(cid)
                settle()
            assert not sync.active and not visible("syncGrid") and visible("playbackCameraPicker")

            # Event recording (docs/DESKTOP_EVENT_RECORDING_PLAN.md): event marks on the timeline, Mark event, the
            # Bookmarks | Events tabs and the Events page.
            pass  # Q_ARG imported at the top
            from app.features.events.store import event_row
            events = stores["Events"]
            ev_manual = {"id": 11, "camera_id": 1, "camera_name": "Gate", "type": "manual", "source": "user:admin",
                         "start_time": "2026-11-09T02:00:00+00:00", "end_time": "2026-11-09T02:00:00+00:00",
                         "label": "Fight at gate", "data": None, "pre_seconds": 10, "post_seconds": 30}
            ev_loss = {**ev_manual, "id": 12, "type": "video_loss", "source": "node:1", "label": None,
                       "start_time": "2026-11-09T03:00:00+00:00", "end_time": None}
            from app.features.playback.timeline import to_ms
            shift = day + 3 * 3_600_000 - to_ms(ev_loss["start_time"])  # into the selected day
            events._day_events = [{**e, "start_time": playback_iso(to_ms(e["start_time"]) + shift),
                                   "end_time": playback_iso(to_ms(e["end_time"]) + shift) if e["end_time"] else None}
                                  for e in (ev_manual, ev_loss)]
            events.markersChanged.emit()
            events._rows = [event_row(ev_loss), event_row(ev_manual)]
            events._total = 2
            events._set_loading(False)
            events.rowsChanged.emit()
            settle()
            kinds = [m["kind"] for m in events.markers]
            assert kinds == ["event", "event"] and events.markers[1]["width"] is not None, events.markers
            assert visible("markEventButton"), "Mark event needs permission 4 (local admin has it)"
            QMetaObject.invokeMethod(next(o for o in walk(window) if o.objectName() == "playbackPanelTabs"), "picked",
                                     Q_ARG("QString", "events"))
            settle()
            assert visible("eventsPanel") and not visible("bookmarksPanel"), texts()
            assert "Marked: Fight at gate" in texts() and "Video loss" in texts() and "ongoing" in texts(), texts()
            assert window.grabWindow().save(str(output / "playback-events.png"))
            router.go("events")
            settle()
            events._rows = [event_row(ev_loss), event_row(ev_manual)]
            events.rowsChanged.emit()
            settle()
            assert visible("eventsPage") and "Marked: Fight at gate" in texts(), texts()
            assert window.grabWindow().save(str(output / "events-page.png"))

            # Camera groups (2026-11-10): the live sidebar tree, the Play-group chip and the Groups page.
            group = {"id": 7, "name": "Anantnag", "description": "District", "parent_id": None, "depth": 0,
                     "path": "/7/", "path_label": "Anantnag", "sort_order": 0, "child_groups": 1,
                     "cameras_direct": 1, "cameras_total": 3, "online_total": 2}
            sub_group = {**group, "id": 8, "name": "Bijbehara", "parent_id": 7, "depth": 1, "path": "/7/8/",
                         "path_label": "Anantnag › Bijbehara", "child_groups": 0, "cameras_total": 2}
            live_groups = stores["LiveGroups"]
            live_groups._lists.update({"g:root": [group], "g:7": [sub_group], "c:7": [options[0]], "c:ungrouped": []})
            live_groups._totals.update({"g:root": 1, "g:7": 1, "c:7": 1, "c:ungrouped": 0})
            live_groups._expanded = ["7"]
            live_groups._rebuild()
            stores["Prefs"].liveSidebarTab = "groups"
            stores["Live"]._scope = {"groupId": 7, "name": "Anantnag"}
            stores["Live"].pagesChanged.emit()
            router.go("live")
            settle()
            assert "Anantnag" in texts() and "Bijbehara" in texts() and "2/3" in texts(), texts()
            chip = window.findChild(QObject, "liveScopeChip")
            assert chip is not None and chip.property("visible")
            assert window.grabWindow().save(str(output / "live-groups.png"))
            stores["Live"]._scope = None
            stores["Live"].pagesChanged.emit()
            stores["Prefs"].liveSidebarTab = "all"

            groups, manage = stores["Groups"], stores["ManageGroups"]
            manage._lists.update({"g:root": [group], "g:7": [sub_group]})
            manage._totals.update({"g:root": 1, "g:7": 1})
            manage._expanded = ["7"]
            manage._rebuild()
            router.go("groups", 7)
            settle()
            groups._detail = {**group, "breadcrumb": []}
            groups.changed.emit()
            groups.sub_groups._apply([{**sub_group, "countLabel": "2/2"}], 1)
            groups.cameras._apply([{**options[0], "group_id": 7, "group_path": "Anantnag"}], 1)
            settle()
            assert "Cameras in this group" in texts() and "Bijbehara" in texts() and "Gate" in texts(), texts()
            assert window.findChild(QObject, "manageGroupTree") is not None
            assert window.grabWindow().save(str(output / "groups.png"))
            # Camera events… dialog for the group (docs/DESKTOP_ONVIF_EVENTS_PLAN.md)
            from PySide6.QtCore import Q_ARG as _Q_ARG
            events_dialog = window.findChild(QObject, "applyCameraEventsDialog")
            assert events_dialog is not None
            QMetaObject.invokeMethod(events_dialog, "openForGroup", _Q_ARG("QVariant", 7), _Q_ARG("QVariant", "Anantnag"))
            settle()
            assert "Include sub-groups" in texts() and "Digital inputs" in texts(), texts()
            assert any(t.startswith("Analytics (off)") for t in texts()), texts()
            events_dialog.setProperty("analyticsOpen", True)
            settle()
            assert "Line crossing" in texts() and "Audio alarm" in texts(), texts()
            assert window.grabWindow().save(str(output / "groups-camera-events.png"))
            QTest.keyClick(window, Qt.Key.Key_Escape)
            settle()

            # Location hierarchy (docs/ESSI-Service-doc/21_HIERARCHY_DESKTOP_PLAN.md): empty state, the page with a
            # tree / detail / cameras, the dialogs, the Live Locations tab and the camera form Location row.
            locations, manage_loc, live_loc = stores["Locations"], stores["ManageLocations"], stores["LiveLocations"]
            locations._schema_loaded = True
            locations.schemaChanged.emit()
            router.go("locations")
            settle()
            assert visible("locationsPage") and "No location hierarchy yet" in texts(), texts()
            levels = [{"id": 1, "key": "region", "name": "Region", "depth": 0, "has_geo": False, "fields": [], "nodes": 1},
                      {"id": 2, "key": "pole", "name": "Pole", "depth": 1, "has_geo": True, "nodes": 1,
                       "fields": [{"key": "phase", "label": "Phase", "type": "select", "options": ["1", "2"], "required": False},
                                  {"key": "jb", "label": "Junction box", "type": "text", "options": None, "required": True}]}]
            locations._schema = {"levels": levels, "nodes": 2, "placed_cameras": 1}
            locations.schemaChanged.emit()
            region = {"id": 1, "level_id": 1, "level_key": "region", "level_name": "Region", "parent_id": None, "depth": 0,
                      "code": "KA", "name": "Kashmir", "path": "/1/", "path_label": "Kashmir", "lat": None, "lon": None,
                      "attrs": None, "child_nodes": 1, "cameras_direct": 0, "cameras_total": 1, "is_leaf_level": False}
            pole = {**region, "id": 2, "level_id": 2, "level_key": "pole", "level_name": "Pole", "parent_id": 1, "depth": 1,
                    "code": "P0134", "name": "P0134", "path": "/1/2/", "path_label": "Kashmir › P0134", "lat": 34.0191716,
                    "lon": 75.3186801, "attrs": {"jb": "JB-7", "phase": "2"}, "child_nodes": 0, "cameras_direct": 1,
                    "is_leaf_level": True}
            for tree in (manage_loc, live_loc):
                tree._lists.update({"n:root": [region], "n:1": [pole], "c:2": [options[0]]})
                tree._totals.update({"n:root": 1, "n:1": 1, "c:2": 1})
                tree._expanded = ["loc-1", "loc-2"]
                tree._rebuild()
            locations._node_id = 2
            locations._detail = {**pole, "breadcrumb": [{"id": 1, "name": "Kashmir", "level_key": "region"}]}
            locations.changed.emit()
            locations.cameras._apply([{**options[0], "location_node_id": 2, "location_path": "Kashmir › P0134"}], 1)
            settle()
            assert "Where cameras are: Region › Pole" in texts() and "34.019172, 75.318680" in texts(), texts()
            assert "Junction box" in texts() and "JB-7" in texts() and "1 here · 1 with everything below" in texts(), texts()
            assert "P0134" in texts() and "Kashmir › P0134" in texts() and "Gate" in texts(), texts()
            assert window.grabWindow().save(str(output / "locations.png"))
            from PySide6.QtCore import Q_ARG as _QA
            schema_dialog = window.findChild(QObject, "schemaDialog")
            QMetaObject.invokeMethod(schema_dialog, "openDialog")
            settle()
            assert "Location hierarchy" in texts() and visible("schemaEditor"), texts()
            locations._plan = {"applied": False, "changes": ["Rename level 1: Region -> Zone"], "errors": [],
                               "levels": [{"name": "Zone"}, {"name": "Pole"}]}
            locations.planChanged.emit()
            settle()
            assert "Check: Zone › Pole" in texts() and "• Rename level 1: Region -> Zone" in texts(), texts()
            assert window.grabWindow().save(str(output / "locations-schema.png"))
            schema_dialog.close()
            settle()
            form_dialog = window.findChild(QObject, "locationFormDialog")
            QMetaObject.invokeMethod(form_dialog, "openEdit", _QA("QVariant", pole))
            settle()
            assert "Edit pole" in texts() and visible("locationLatField") and "Junction box *" in texts(), texts()
            assert window.grabWindow().save(str(output / "locations-form.png"))
            form_dialog.close()
            settle()
            import_dialog = window.findChild(QObject, "importDialog")
            QMetaObject.invokeMethod(import_dialog, "openFor", _QA("QVariant", "nodes"))
            locations._import = {"dry_run": True, "rows": 124, "created": 120, "updated": 1, "unchanged": 3,
                                 "errors": [{"row": 7, "message": "No location in this row"}]}
            locations.importChanged.emit()
            settle()
            assert "Import locations" in texts() and "row 7: No location in this row" in texts(), texts()
            assert any(t.startswith("Check (nothing saved yet): 124 rows") for t in texts()), texts()
            import_dialog.close()
            settle()
            for name, method, arg in (("placeCamerasDialog", "openFor", pole), ("deleteLocationDialog", "openFor", pole)):
                dlg = window.findChild(QObject, name)
                QMetaObject.invokeMethod(dlg, method, _QA("QVariant", arg))
                settle()
                dlg.close()
                settle()
            stores["Prefs"].liveSidebarTab = "locations"
            stores["Live"]._scope = {"locationId": 1, "name": "Kashmir"}
            stores["Live"].pagesChanged.emit()
            router.go("live")
            settle()
            assert visible("liveLocationTree") and "Kashmir" in texts() and "P0134" in texts(), texts()
            assert "Locations" in texts(), texts()
            assert window.grabWindow().save(str(output / "live-locations.png"))
            stores["Live"]._scope = None
            stores["Live"].pagesChanged.emit()
            stores["Prefs"].liveSidebarTab = "all"

            router.go("live")
            stores["Live"].place(1, 0)
            settle()
            assert visible("liveToPlayback"), texts()  # "Playback these cameras" (sync playback)
            cameras._apply([{**camera, "name": "Gate renamed"}, manual], 2)  # tile: from the camera cache
            stores["LiveCameras"]._set([{**options[0], "name": "Gate renamed"}, options[1]], 2)  # sidebar list
            settle()
            assert first.property("cameraName") == "Gate renamed"
            assert texts().count("Gate renamed") >= 2  # list AND existing tile

            # Custom grids (docs/CUSTOM_GRID_PLAN.md Phase 1): any layout moves the same 16 tiles (never re-created,
            # so playing tiles never reconnect); the editor and the views menu load.
            from shiboken6 import getCppPointer
            live_store = stores["Live"]

            def live_tiles():
                return [o for o in walk(window) if o.objectName() == "liveTile"]

            before = {getCppPointer(o)[0] for o in live_tiles()}
            assert len(before) == 16, len(before)
            live_store.setLayoutId("1+5")
            settle()
            tiles_now = live_tiles()
            assert {getCppPointer(o)[0] for o in tiles_now} == before  # same 16 objects
            shown = sorted((o for o in tiles_now if o.property("visible")), key=lambda o: o.property("index"))
            assert len(shown) == 6 and shown[0].property("width") > 1.8 * shown[1].property("width") > 0
            assert shown[0].property("profile") == "main"  # big tile: main stream
            assert window.grabWindow().save(str(output / "live-1+5.png"))
            assert live_store.saveLayout({"name": "Corridor pair", "cols": 2, "rows": 1,
                                          "tiles": [[0, 0, 1, 1], [0, 1, 1, 1]]}) == ""
            assert live_store.saveView("Gate view") == ""
            settle()
            assert visible("livelayoutPicker") and visible("liveViewsMenu"), texts()
            assert "Gate view" in texts() and "Corridor pair" in texts(), texts()
            assert sum(1 for o in live_tiles() if o.property("visible")) == 2
            assert {getCppPointer(o)[0] for o in live_tiles()} == before
            for name in ("livelayoutPicker", "liveViewsMenu"):  # open each dropdown once (bindings of the popups)
                button = next(o for o in walk(window) if o.objectName() == name)
                QMetaObject.invokeMethod(button, "clicked")
                settle()
                assert window.grabWindow().save(str(output / f"{name}.png"))
                QMetaObject.invokeMethod(button, "clicked")
                settle()
            editor = window.findChild(QObject, "layoutEditor")
            QMetaObject.invokeMethod(editor, "openNew")
            settle()
            assert editor.property("opened") and editor.property("cols") == 2 and len(editor.property("tiles").toVariant()) == 2
            assert window.grabWindow().save(str(output / "live-layout-editor.png"))
            QMetaObject.invokeMethod(editor, "close")
            live_store.setLayoutId("2x2")
            settle()
            assert window.grabWindow().save(str(output / "live-custom-grid.png"))

            # Camera tour (docs/CUSTOM_GRID_PLAN.md Phase 2): a 10 s tour over a fake two-page list moves the cameras
            # through the same 16 tiles; the toolbar shows the tour; the settings dialog loads.
            pages = {1: [1, 2], 2: [2, 1]}
            live_store._tour_loader = lambda page: (lambda: (page, pages[page], 8, None))  # 8 cameras, 4 tiles
            live_store.fetch = lambda name, fn, on_ok, track_error=True, on_err=None: \
                on_ok(fn()) if name.startswith("tour-") else None
            assert live_store.startTour({"source": "all", "seconds": 10, "skipOffline": True, "pauseOnUse": True}) == ""
            settle()
            assert live_store.touring and live_store.tourPages == 2 and live_store._tour_timer.isActive()
            assert visible("tourChip") and visible("tourStop") and not visible("tourStart"), texts()
            assert live_store.tiles[:2] == [1, 2]
            for _ in range(10):
                live_store._tour_tick()
            settle()
            assert live_store.tourPage == 2 and live_store.tiles[:2] == [2, 1], live_store.tiles
            assert {getCppPointer(o)[0] for o in live_tiles()} == before  # the same 16 tiles, never re-created
            assert any(isinstance(t, str) and "page 2 / 2" in t for t in texts()), texts()
            assert window.grabWindow().save(str(output / "live-tour.png"))
            tour_settings = window.findChild(QObject, "tourSettingsDialog")
            QMetaObject.invokeMethod(tour_settings, "openWith", Q_ARG("QVariant", ""))
            settle()
            assert tour_settings.property("opened") and tour_settings.property("seconds") == 10
            assert window.grabWindow().save(str(output / "live-tour-settings.png"))
            QMetaObject.invokeMethod(tour_settings, "close")
            live_store.stopTour()
            settle()
            assert not live_store.touring and visible("tourStart")
            del live_store.fetch, live_store._tour_loader

            # Pop-out Live windows (docs/CUSTOM_GRID_PLAN.md Phase 3): off by default; Pop out moves the grid into a
            # window of its own (16 more tiles); a view opens in a second one (48 tiles in all); a layout switch in
            # a pop-out moves its tiles without re-creating them; closing frees the players, then the window goes.
            from PySide6.QtGui import QGuiApplication
            screens = stores["Screens"]
            assert not visible("livePopOut") and screens.allowedWindows == 0
            screens.setAllowed(2)
            live_store.place(1, 0)
            settle()
            assert visible("livePopOut"), texts()

            def screen_windows():
                return [w for w in QGuiApplication.topLevelWindows() if w.objectName() == "screenWindow"]

            def tiles_in(win):
                return [o for o in walk(win) if o.objectName() == "liveTile"]

            assert screens.popOut() == ""
            settle()
            assert len(screen_windows()) == 1 and live_store.onView == [], screen_windows()
            pop_window = screen_windows()[0]
            assert pop_window.property("title").startswith("Live 2 · ") and pop_window.isVisible()
            pop_store = screens.storeFor(2)
            assert pop_store.onView and pop_store.onView[0] == 1, pop_store.onView  # what the main grid showed
            gate_view = next(v["id"] for v in live_store.views if v["name"] == "Gate view")
            assert screens.openView(gate_view) == ""
            settle()
            windows_now = screen_windows()
            assert len(windows_now) == 2
            counts = [len(live_tiles())] + [len(tiles_in(w)) for w in windows_now]
            assert len({getCppPointer(o)[0] for w in [window, *windows_now] for o in tiles_in(w)}) == 48, counts
            pop_tiles = {getCppPointer(o)[0] for o in tiles_in(pop_window)}
            pop_store.setLayoutId("1+5")
            settle()
            assert {getCppPointer(o)[0] for o in tiles_in(pop_window)} == pop_tiles  # same 16, not re-created
            assert sum(1 for o in tiles_in(pop_window) if o.property("visible")) == 6
            assert pop_window.grabWindow().save(str(output / "live-popout.png"))
            assert screens.popOut().startswith("All 2 extra Live windows are open")
            settle()
            assert window.grabWindow().save(str(output / "live-after-popout.png"))
            pop_window.close()  # tiles pause, players are freed one per frame, then Screens.close
            for _ in range(100):
                if screens.openCount == 1:
                    break
                settle()
            settle()
            assert screens.openCount == 1 and screens.openSlots == [3] and len(screen_windows()) == 1
            assert not pop_store.active
            screens.closeAll()
            settle()
            assert screen_windows() == [] and [s["slot"] for s in stores["Prefs"].live_screens()] == [3]
            screens.setAllowed(0)
            settle()

            # Device tab, including nullable device fields, and all camera-detail tabs.
            detail = stores["CameraDetail"]
            router.go("camera", 1, {"tab": "device"})
            detail._apply_camera(1, camera)
            detail._set_loading(False)
            detail._device_busy = False
            detail._device = {"info": PROBE["info"], "clock": PROBE["clock"], "host": "192.168.1.241",
                "port": 80, "ntp": None, "network": None, "serviceNames": ["Media"], "offsetText": "-12 s"}
            detail.deviceChanged.emit()
            settle()
            page = window.findChild(QObject, "cameraDetail")
            assert page is not None and "M1125" in texts()
            assert window.grabWindow().save(str(output / "device.png"))
            for tab in ("overview", "recordings", "assignment", "device"):
                page.setProperty("tab", tab)
                settle()

            # Camera events tab (docs/DESKTOP_ONVIF_EVENTS_PLAN.md): status line, kinds, topics, all topics.
            page.setProperty("tab", "events")
            detail._apply_camera(1, {**camera, "onvif_host": "192.168.1.241", "onvif_events_enabled": True,
                                     "onvif_event_kinds": ["motion", "tamper"], "onvif_events_store_other": False,
                                     "onvif_events_status": {"state": "ok", "offered": ["motion", "digital_input", "line_crossing"],
                                                             "topics": {"motion": "tns1:VideoSource/MotionAlarm"},
                                                             "since": "2026-11-24T10:00:00Z"}})
            detail._events_all_topics = ["tns1:Device/Trigger/DigitalInput", "tns1:VideoSource/MotionAlarm"]
            detail._events_analytics = [{"kind": "line_crossing", "rules": [{"name": "Gate line"}]}]
            detail.eventsChanged.emit()
            settle()
            assert "ANALYTICS" in texts() and "Rules: Gate line" in texts() and "Line crossing" in texts(), texts()
            assert "Receiving events; none yet. Tamper not offered by the camera." in texts(), texts()
            assert "Not offered by this camera" in texts() and "tns1:VideoSource/MotionAlarm" in texts(), texts()
            save_events = window.findChild(QObject, "saveCameraEvents")
            assert save_events is not None and not save_events.property("enabled")
            detail.setEventKind("digital_input", True)
            settle()
            assert save_events.property("enabled")
            assert window.grabWindow().save(str(output / "camera-events.png"))
            detail._apply_camera(1, {**camera, "onvif_host": None})
            settle()
            assert any("has no ONVIF address yet" in t for t in texts()), texts()
            detail._apply_camera(1, camera)
            page.setProperty("tab", "device")
            settle()

            # Real Video tab, fake API: exercise field bindings, alternative H265
            # options, review dialog and stream navigation without touching a camera.
            encoder = stores["Encoder"]
            encoder._ctx.central = mock_api()
            with patch("app.features.encoder.store.run_task", immediate):
                page.setProperty("tab", "video")
                settle()
                assert "Video encoder" in " ".join(texts())
                assert "Gate" in texts()
                field = next(o for o in walk(window) if o.objectName() == "encoderInput-bitrate_kbps")
                field.forceActiveFocus()
                field.setProperty("text", "4096")
                QMetaObject.invokeMethod(field, "textEdited")
                encoder.refreshStatus()
                settle()
                assert field.property("activeFocus") and field.property("text") == "4096"
                assert next(o for o in walk(window) if o.objectName() == "encoderInput-bitrate_kbps") == field
                settle()
                assert encoder.view["canApply"] and not encoder.view["errors"]
                assert "44.2 GB/day" in " ".join(texts())
                button = next(o for o in walk(window) if o.objectName() == "encoderReview")
                QMetaObject.invokeMethod(button, "clicked")
                settle()
                dialog = next(o for o in walk(window) if o.objectName() == "encoderConfirmation")
                assert dialog.property("visible")
                encoder._ctx.central.encoder_apply.assert_not_called()
                dialog.close()
                encoder.confirm()
                settle()
                encoder._ctx.central.encoder_apply.assert_called_once()
                assert window.grabWindow().save(str(output / "video.png"))
                fallback = "Camera advertises Media2, but GetProfiles failed (HTTP 503). Using Media1 fallback."
                state = dict(encoder.view["state"])
                state["warnings"] = [fallback]
                encoder._accept_state(state)
                encoder.changed.emit()
                settle()
                assert fallback in texts()
                page.setProperty("tab", "overview")
                settle()
                assert encoder.view["state"] == {}

            router.go("discover")
            discover = stores["Discover"]
            discover._rows = [OnvifDiscovered.model_validate(DISCOVERED).to_qml()]
            discover.rowsChanged.emit()
            discover.selectAll(True)
            discover.beginAdd()
            settle()
            sheet = window.findChild(QObject, "addOnvifSheet")
            assert sheet is not None
            sheet.open()
            QTest.qWait(300)  # finish the drawer's entrance animation
            settle()
            discover._apply_results({DISCOVERED["endpoint"]: {
                "status": "ready", "probe": PROBE, "name": "Gate", "main": "main-token", "sub": "",
                "mainOptions": [{"value": "main-token", "label": "Main H264 1280x720"}],
                "offsetText": "-12 s"}})
            settle()
            name_field = next((o for o in walk(window) if o.objectName() == "onvifName-" + DISCOVERED["endpoint"]), None)
            assert name_field is not None
            name_field.setProperty("text", "New gate name")
            QMetaObject.invokeMethod(name_field, "editingFinished")
            settle()
            assert discover.addRows[0]["name"] == "New gate name"
            assert window.grabWindow().save(str(output / "onboarding.png"))
            sheet.close()
            QTest.qWait(300)
            settle()
            router.go("cameras")
            settle()
            assert "Gate renamed" in texts()

            # Recording schedules (docs/DESKTOP_RECORDING_SCHEDULES_PLAN.md): the page, the editor with a real mouse
            # drag on the week grid, the camera form's Recording section and the group "Recording" dialog.
            from PySide6.QtCore import QPoint, QPointF
            schedules = stores["Schedules"]
            office = {"id": 3, "name": "Office hours", "description": None, "camera_count": 1, "recording_now": False,
                      "next_change": "2026-11-17T08:00:00+05:30",
                      "blocks": [{"days": [0, 1, 2, 3, 4], "start": "08:00", "end": "18:00", "mode": "continuous"}]}
            schedules._apply([office, {**office, "id": 4, "name": "Nights", "camera_count": 0, "recording_now": True,
                                       "blocks": [{"days": [0, 1, 2, 3, 4, 5, 6], "start": "18:00", "end": "08:00",
                                                   "mode": "continuous"}]}])
            schedules._apply_site({"timezone": "Asia/Kolkata", "now": "2026-11-16T19:12:00+05:30"})
            schedules._set_loading(False)
            router.go("schedules")
            settle()
            assert "Office hours" in texts() and "Nights" in texts(), texts()
            assert any("Off now, until" in (t or "") for t in texts()), texts()
            assert window.grabWindow().save(str(output / "schedules.png"))
            QMetaObject.invokeMethod(window.findChild(QObject, "newSchedule"), "clicked")
            QTest.qWait(250)
            settle()
            editor = next(o for o in walk(window) if o.objectName() == "scheduleEditor")
            assert editor.property("opened"), "editor did not open"
            area = next(o for o in walk(window) if o.objectName() == "weekGridArea")
            w, h = area.width(), area.height()
            start = area.mapToScene(QPointF(w * 10 / 24 + 2, h * 5.5 / 7)).toPoint()
            end = area.mapToScene(QPointF(w * 14 / 24 - 2, h * 6.5 / 7)).toPoint()
            QTest.mousePress(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
            for k in range(1, 6):
                QTest.mouseMove(window, QPoint(start.x() + (end.x() - start.x()) * k // 5, start.y() + (end.y() - start.y()) * k // 5))
            settle()
            assert window.grabWindow().save(str(output / "schedule-editor-drag.png"))
            QTest.mouseRelease(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end)
            settle()
            labels = [b["label"] for b in schedules.editorState.blocks]
            assert labels == ["Mon–Fri 08:00–18:00", "Sat, Sun 10:00–14:00"], labels
            assert window.grabWindow().save(str(output / "schedule-editor.png"))
            editor.close()
            QTest.qWait(250)
            settle()
            # Edit an existing schedule from its row (user bug 2026-11-17: Edit did not open the editor)
            row = next(o for o in walk(window) if o.objectName() == "scheduleRow-3")
            QMetaObject.invokeMethod(row, "clicked")  # the same signal a mouse click on the row emits
            QTest.qWait(250)
            settle()
            assert editor.property("opened"), "Edit did not open the editor"
            assert schedules.editorState.scheduleId == 3 and schedules.editorState.name == "Office hours"
            assert window.grabWindow().save(str(output / "schedule-edit.png"))
            editor.close()
            QTest.qWait(250)
            settle()

            router.go("cameras")
            settle()
            form = window.findChild(QObject, "cameraForm")
            QMetaObject.invokeMethod(form, "openFor", Q_ARG("QVariant", {**camera, "recording_mode": "schedule",
                                     "recording_schedule_id": 3, "recording_now": False,
                                     "recording_next_change": "2026-11-17T08:00:00+05:30"}))
            QTest.qWait(300)
            settle()
            assert any((t or "").startswith("Off now, until") for t in texts()), texts()
            assert "Recorded on the camera's schedule; always available live." in texts()
            assert window.grabWindow().save(str(output / "camera-form-recording.png"))
            form.close()
            QTest.qWait(300)
            settle()
            QMetaObject.invokeMethod(form, "openFor", Q_ARG("QVariant", {**camera, "recording_mode": "event",
                                     "recording_state": "event", "event_pre_seconds": 5, "event_post_seconds": 45,
                                     "event_marking": True}))
            QTest.qWait(300)
            settle()
            assert visible("eventSeconds") and visible("eventMarking"), texts()
            assert "Show events on the timeline" in texts() and "Recorded around events only; always available live." in texts()
            pre = next(o for o in walk(window) if o.objectName() == "eventPre")
            assert pre.property("text") == "5", pre.property("text")
            assert window.grabWindow().save(str(output / "camera-form-event.png"))
            form.close()
            QTest.qWait(300)
            settle()
            QMetaObject.invokeMethod(form, "openFor", Q_ARG("QVariant", {**camera, "location": {
                "camera_id": 1, "node_id": 2, "path_label": "Kashmir › P0134", "lat": None, "lon": None, "heading": 90.0,
                "effective_lat": 34.01, "effective_lon": 75.31}}))
            QTest.qWait(300)
            settle()
            assert visible("cameraLocationPicker") and "Kashmir › P0134" in texts(), texts()
            heading = next(o for o in walk(window) if o.objectName() == "cameraHeadingField")
            assert heading.property("text") == "90", heading.property("text")
            assert window.grabWindow().save(str(output / "camera-form-location.png"))
            form.close()
            QTest.qWait(300)
            settle()

            router.go("groups", 7)
            settle()
            QMetaObject.invokeMethod(next(o for o in walk(window) if o.objectName() == "groupRecordingButton"), "clicked")
            QTest.qWait(250)
            settle()
            apply_dialog = next(o for o in walk(window) if o.objectName() == "applyRecordingDialog")
            assert apply_dialog.property("opened") and "Include sub-groups" in texts(), texts()
            assert window.grabWindow().save(str(output / "group-recording.png"))
            apply_dialog.close()
            settle()

            # A signed-in operator (live + playback only): the sidebar hides other pages, a forbidden page shows
            # "No access", the user menu appears and actions without permission are hidden.
            auth._enabled = True
            auth._user = {"id": "5", "username": "op", "display_name": "Operator One", "roles": ["Operator"],
                          "permissions": [1, 2], "is_admin": False, "local": False,
                          "scope": {"all_cameras": False, "groups": 1, "cameras": 0}}
            auth._set_state("signed_in")
            settle()
            assert visible("nav-live") and visible("nav-playback") and visible("nav-cameras")
            assert not visible("nav-nodes") and not visible("nav-access") and not visible("nav-audit")
            assert not visible("nav-extvideo"), "External videos needs permission 8 or 26"
            assert visible("userMenuButton") and "Operator One" in texts(), texts()
            router.go("nodes")
            settle()
            assert visible("noAccess"), texts()
            router.go("playback")
            settle()
            assert not visible("addBookmarkButton"), "bookmark button needs permission 4"
            assert not visible("markEventButton"), "Mark event needs permission 4"
            router.go("events")
            settle()
            assert visible("eventsPage"), "the Events page needs permission 2 only"
            router.go("settings")
            settle()
            assert visible("accountCard") and "Live view" in texts() and "Playback" in texts(), texts()
            assert visible("extraLiveWindows") and "Extra Live windows" in texts(), texts()
            assert window.grabWindow().save(str(output / "settings-account.png"))
            # About card + sidebar line (docs/VERSIONING_PLAN.md V1)
            stores["About"]._set("1.0.0 (61c3017)", "2026-12-19T10:00:00Z")
            settle()
            assert visible("aboutCard") and visible("appVersion") and "1.0.0 (61c3017)" in texts(), texts()
            assert texts().count(stores["About"].appVersion) >= 2, "app version in the sidebar and the About card"
            auth._end("")
            settle()
            assert visible("loginUser"), texts()

            # No page should generate a QML warning, binding error or layout loop.
            bad = [m for m in messages if any(s in m for s in
                (".qml:", "ReferenceError", "TypeError", "Binding loop", "Cannot assign", "failed to load"))]
            assert not bad, "\n".join(bad)
            role_root.deleteLater()
            window.close()
            engine.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()
            print("QML smoke passed: camera roles, populated pages, live metadata updates, Device, H2 Video and onboarding")
    finally:
        qInstallMessageHandler(previous)


if __name__ == "__main__":
    main()
