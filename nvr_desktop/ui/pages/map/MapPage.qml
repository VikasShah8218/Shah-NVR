import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtWebEngine
import QtWebChannel
import App
import "../../theme"
import "../../components"
import "../../video"

// Map page (docs/DESKTOP_MAP_PLAN.md): the web map itself (nvr_client, built into ui/map_embed) in Qt WebEngine,
// talking to the app through MapHost (central calls with this session, links to desktop pages). The camera card's
// live video is a native mpv tile drawn over the card's video box: QtWebEngine has no H.264.
// The page and its renderer are freed when you leave it (GPU memory, DESKTOP_MAP_PLAN D8).
Item {
    id: root
    objectName: "mapPage"

    readonly property var appWindow: ApplicationWindow.window
    readonly property bool gpu: Prefs.activeRenderMode !== "cpu"
    property bool crashed: false

    Component.onCompleted: MapHost.prepare(Number((Router.params ?? {}).camera ?? 0))
    Component.onDestruction: { MapHost.videoHide(); if (appWindow) appWindow.immersive = false }

    // fullscreen like Live View
    Shortcut { sequence: "F11"; onActivated: if (root.appWindow) root.appWindow.immersive = !root.appWindow.immersive }

    WebChannel {
        id: channel
        Component.onCompleted: registerObjects({ "mapHost": MapHost })
    }

    Rectangle {
        id: frame
        anchors.fill: parent
        anchors.margins: root.appWindow && root.appWindow.immersive ? 0 : 16
        radius: anchors.margins ? Theme.radiusLg : 0
        color: "#0d1119"
        clip: true

        WebEngineView {
            id: web
            objectName: "mapWeb"
            anchors.fill: parent
            visible: root.gpu && MapHost.built && !root.crashed
            url: visible ? MapHost.pageUrl : "about:blank"
            webChannel: channel
            backgroundColor: "#0d1119"
            settings.showScrollBars: false
            settings.javascriptCanAccessClipboard: true
            settings.localContentCanAccessRemoteUrls: false
            settings.pluginsEnabled: false
            settings.pdfViewerEnabled: false

            // the map has its own right-click (nearest cameras); no browser menu
            onContextMenuRequested: request => request.accepted = true
            // links out of the map (tile attributions) open in the system browser; the page itself never leaves
            onNewWindowRequested: request => Qt.openUrlExternally(request.requestedUrl)
            onNavigationRequested: request => {
                const u = request.url.toString()
                if (u.startsWith("nvrmap://") || u === "about:blank")
                    return
                request.reject()
                if (request.isMainFrame && /^https?:/.test(u))
                    Qt.openUrlExternally(request.url)
            }
            onRenderProcessTerminated: (status, code) => {
                console.warn("Map page renderer ended:", status, code)
                MapHost.videoHide()
                root.crashed = true
            }
            onJavaScriptConsoleMessage: (level, message, line, source) => {
                if (level === WebEngineView.ErrorMessageLevel)
                    console.warn("Map page:", message, "(" + source + ":" + line + ")")
            }
        }

        // the card's live video: a native tile over the card's video box (the page says where, in CSS pixels)
        Item {
            id: overlay
            objectName: "mapVideo"
            readonly property real k: web.zoomFactor
            visible: web.visible && MapHost.videoCamera > 0 && !bigView.visible
            x: MapHost.videoRect.x * k
            y: MapHost.videoRect.y * k
            width: MapHost.videoRect.width * k
            height: MapHost.videoRect.height * k

            VideoView {
                id: cardVideo
                readonly property var urls: {
                    Live.urlsRevision
                    return MapHost.videoCamera ? Live.sources(MapHost.videoCamera, MapHost.videoProfile, Prefs.liveProtocol) : ({})
                }
                anchors.fill: parent
                showInfo: false
                source: overlay.visible ? urls.source ?? "" : ""
                fallbackSource: overlay.visible ? urls.fallback ?? "" : ""
                waitingText: urls.error ? urls.error : "Loading stream…"
                player.muted: true
            }
            Connections {
                target: cardVideo.player
                function onVideoWidthChanged() { overlay.report() }
                function onVideoHeightChanged() { overlay.report() }
            }
            function report() {
                const p = cardVideo.player
                MapHost.reportVideoSize(MapHost.videoCamera, p.videoWidth >= 64 ? p.videoWidth + "×" + p.videoHeight : "")
            }
        }

        // the GPU is needed: MapLibre draws with WebGL, which Qt WebEngine has only with GPU drawing
        EmptyState {
            visible: !root.gpu
            anchors.centerIn: parent
            width: Math.min(parent.width - 48, 520)
            iconName: "earth"
            title: "The map needs GPU drawing"
            text: "This PC runs the app in CPU render mode, where the 3D map cannot draw. "
                         + "Settings → Video rendering: Auto or GPU (OpenGL), then restart the app."
        }
        EmptyState {
            visible: root.gpu && !MapHost.built
            anchors.centerIn: parent
            width: Math.min(parent.width - 48, 520)
            iconName: "earth"
            title: "Map page not built"
            text: "The map page files are missing (nvr_desktop/ui/map_embed). Build them with: cd nvr_client && npm run build:embed"
        }
        ColumnLayout {
            visible: root.crashed
            anchors.centerIn: parent
            spacing: 12
            EmptyState {
                Layout.preferredWidth: 420
                iconName: "triangle-alert"
                title: "The map stopped"
                text: "The map page closed unexpectedly (out of graphics memory?)."
            }
            AppButton {
                Layout.alignment: Qt.AlignHCenter
                text: "Reload the map"
                iconName: "refresh-cw"
                onClicked: root.crashed = false
            }
        }
    }

    // the card's "Bigger": this camera big, in the app's own dialog
    AppDialog {
        id: bigView
        objectName: "mapBigView"
        property int cameraId: 0
        property string profile: "main"
        width: Math.min(root.width * 0.92, 1600)
        title: {
            const c = cameraId ? Cameras.byId(cameraId) : null
            return (c ? c.name : "Camera " + cameraId) + " · " + (profile === "main" ? "HD" : profile === "sub" ? "SD" : profile)
        }
        onClosed: cameraId = 0

        VideoView {
            readonly property var urls: {
                Live.urlsRevision
                return bigView.cameraId ? Live.sources(bigView.cameraId, bigView.profile, Prefs.liveProtocol) : ({})
            }
            Layout.fillWidth: true
            Layout.preferredHeight: width * 9 / 16
            radius: Theme.radiusSm
            source: bigView.opened && bigView.cameraId ? urls.source ?? "" : ""
            fallbackSource: bigView.opened && bigView.cameraId ? urls.fallback ?? "" : ""
            waitingText: "Loading stream…"
            showRefresh: true
            player.muted: true
        }
    }
    Connections {
        target: MapHost
        function onExpandRequested(cameraId, profile) {
            Live.ensureUrls(cameraId)
            bigView.cameraId = cameraId
            bigView.profile = profile
            bigView.open()
        }
    }
}
