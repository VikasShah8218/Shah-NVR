import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import App
import "theme"
import "layout"
import "components"
import "pages/live"

// App shell (port of AppLayout.tsx): sidebar + top bar + the current page, toasts on top.
// Sign-in (docs/DESKTOP_AUTH_PLAN.md): until Auth.isReady (signed in, or auth off) only AuthGate is shown and no
// page is loaded; a page the user's role does not allow shows NoAccessPage.
ApplicationWindow {
    id: window

    readonly property var pages: ({
        dashboard: "pages/dashboard/DashboardPage.qml",
        live: "pages/live/LivePage.qml",
        playback: "pages/playback/PlaybackPage.qml",
        exports: "pages/exports/ExportsPage.qml",
        events: "pages/events/EventsPage.qml",
        cameras: "pages/cameras/CamerasPage.qml",
        camera: "pages/cameras/CameraDetailPage.qml",
        groups: "pages/groups/GroupsPage.qml",
        map: "pages/map/MapPage.qml",
        locations: "pages/locations/LocationsPage.qml",
        schedules: "pages/schedules/SchedulesPage.qml",
        discover: "pages/onvif/DiscoverPage.qml",
        nodes: "pages/nodes/NodesPage.qml",
        node: "pages/nodes/NodeDetailPage.qml",
        assignments: "pages/assignments/AssignmentsPage.qml",
        access: "pages/access/AccessPage.qml",
        apiclients: "pages/apiclients/ApiClientsPage.qml",
        extvideo: "pages/extvideo/ExternalVideosPage.qml",
        field: "pages/field/FieldStreamsPage.qml",
        audit: "pages/audit/AuditPage.qml",
        settings: "pages/settings/SettingsPage.qml"
    })
    readonly property bool pageAllowed: Auth.isReady && Auth.pages[Router.page] === true

    // Live View is kept loaded (hidden, its tiles paused) for LIVE_KEEP_ALIVE_MS after leaving it, so switching
    // pages is instant both ways: destroying 16 players costs ~1.6 s on the UI thread (GL render contexts and
    // decoders must be freed there). After the keep-alive the tiles release their players one by one
    // (LivePage.releasePlayers), then the page is unloaded.
    property int liveKeepAliveMs: 120000
    property bool liveKept: false

    // Live View fullscreen: hide the sidebar and top bar and fill the screen (F11 / Esc).
    property bool immersive: false
    property int visibilityBeforeImmersive: Window.Windowed
    onImmersiveChanged: {
        if (immersive) {
            visibilityBeforeImmersive = visibility
            showFullScreen()
        } else {
            visibility = visibilityBeforeImmersive === Window.FullScreen ? Window.Windowed : visibilityBeforeImmersive
        }
    }

    // Closing the main window quits the app and closes the pop-out Live windows (they come back at the next start,
    // D13). Playing players destroyed all at once crashed at exit and took > 30 s with many GPU tiles, so first
    // (docs/DESKTOP_LOAD_GUARD_PLAN.md P1): every window turns invisible at once (opacity 0, it still renders),
    // the Live windows pause and free their players one per frame, then the app really closes (at most 5 s).
    property bool quitReady: false
    onClosing: close => {
        if (quitReady) {
            Screens.finishQuit()
            return
        }
        close.accepted = false
        if (Screens.quitting)
            return
        window.opacity = 0
        if (visibility === Window.Minimized)
            showNormal()  // a minimised window renders no frames
        Screens.beginQuit()
        quitWatch.start()
    }
    Timer {
        id: quitWatch
        interval: 50
        repeat: true
        property real started: 0
        onRunningChanged: if (running) started = Date.now()
        onTriggered: {
            const liveFree = !livePage.item || livePage.item.allReleased
            const timedOut = Date.now() - started > 5000
            if (liveFree && Screens.quitPending === 0 || timedOut) {
                stop()
                if (timedOut)
                    console.warn("Quit: players not freed within 5 s, closing anyway")
                window.quitReady = true
                window.close()
            }
        }
    }

    width: 1480
    height: 920
    minimumWidth: 1100
    minimumHeight: 700
    visible: true
    title: ProductName
    color: Theme.background
    font.family: Theme.font

    RowLayout {
        anchors.fill: parent
        spacing: 0
        visible: Auth.isReady

        Sidebar { visible: !window.immersive; Layout.fillHeight: true }

        ColumnLayout {
            spacing: 0
            Layout.fillWidth: true
            Layout.fillHeight: true

            Topbar { visible: !window.immersive; Layout.fillWidth: true }

            // license needs attention (docs/LICENSING_PLAN.md L5): one line above every page
            Rectangle {
                objectName: "licenseBanner"
                visible: !window.immersive && License.banner
                Layout.fillWidth: true
                implicitHeight: 36
                readonly property color tone: License.tone === "bad" ? Theme.danger : Theme.warning
                color: Theme.alpha(tone, 0.12)
                Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.alpha(parent.tone, 0.4) }
                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 16
                    anchors.rightMargin: 16
                    spacing: 8
                    Icon { name: "triangle-alert"; color: parent.parent.tone }
                    AppText { text: License.message; color: parent.parent.tone; Layout.fillWidth: true }
                    AppButton {
                        text: "License"
                        variant: "ghost"
                        size: "sm"
                        onClicked: Router.go("settings", 0, { tab: "license" })
                    }
                }
            }

            // this app is too old for the server (docs/V2_COMPAT_PLAN.md): one red line above every page
            Rectangle {
                objectName: "versionBanner"
                visible: !window.immersive && About.banner
                Layout.fillWidth: true
                implicitHeight: 36
                color: Theme.alpha(Theme.danger, 0.12)
                Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.alpha(Theme.danger, 0.4) }
                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 16
                    anchors.rightMargin: 16
                    spacing: 8
                    Icon { name: "triangle-alert"; color: Theme.danger }
                    AppText { text: About.compatNote; color: Theme.danger; Layout.fillWidth: true; elide: Text.ElideRight }
                }
            }

            // all Live windows together play many cameras (docs/CUSTOM_GRID_PLAN.md D14): once per session
            Rectangle {
                objectName: "liveLoadBanner"
                visible: !window.immersive && Screens.loadWarning
                Layout.fillWidth: true
                implicitHeight: 36
                color: Theme.alpha(Theme.warning, 0.12)
                Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.alpha(Theme.warning, 0.4) }
                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 16
                    anchors.rightMargin: 16
                    spacing: 8
                    Icon { name: "triangle-alert"; color: Theme.warning }
                    AppText {
                        text: Screens.totalTiles + " cameras are playing in all Live windows (more than " + Screens.loadWarningTiles
                              + "). Video may stutter or freeze on this PC."
                        color: Theme.warning
                        Layout.fillWidth: true
                        elide: Text.ElideRight
                    }
                    AppButton { variant: "ghost"; size: "icon"; iconName: "x"; implicitHeight: 26; tip: "Hide"; onClicked: Screens.dismissLoadWarning() }
                }
            }

            Item {
                Layout.fillWidth: true
                Layout.fillHeight: true

                Loader {
                    id: page
                    anchors.fill: parent
                    source: !Auth.isReady || Router.page === "live" && window.pageAllowed ? ""
                        : window.pageAllowed ? window.pages[Router.page] : "pages/auth/NoAccessPage.qml"
                    asynchronous: false
                }
                Loader {
                    id: livePage
                    anchors.fill: parent
                    active: Auth.isReady && Auth.pages.live === true && (Router.page === "live" || window.liveKept)
                    visible: Router.page === "live" && window.pageAllowed
                    source: window.pages.live
                    asynchronous: false
                    onLoaded: window.liveKept = true  // set before leaving, so `active` stays true then
                }
                Binding {
                    target: livePage.item
                    property: "away"
                    value: Router.page !== "live"
                    when: livePage.item !== null
                }
                Connections {
                    target: livePage.item
                    ignoreUnknownSignals: true
                    function onPlayersReleased() { window.liveKept = false }
                }
            }
        }
    }

    // nobody signed in: sign-in screens instead of the app
    Loader {
        anchors.fill: parent
        active: !Auth.isReady
        source: "pages/auth/AuthGate.qml"
    }
    Connections {
        target: Auth
        function onSessionEnded() {  // sign-out / session ended: no kept-alive Live page, no fullscreen
            liveKeepAlive.stop()
            window.liveKept = false
            window.immersive = false
        }
    }

    Connections {
        target: Router
        function onChanged() {
            if (Router.page === "live") {
                liveKeepAlive.stop()
            } else if (window.liveKept && !liveKeepAlive.running) {
                liveKeepAlive.start()
            }
        }
    }
    Timer {
        id: liveKeepAlive
        interval: window.liveKeepAliveMs
        onTriggered: if (livePage.item) livePage.item.releasePlayers()
    }

    // pop-out Live windows (docs/CUSTOM_GRID_PLAN.md Phase 3): one per open slot 2–5, created / destroyed as
    // Screens opens / closes it, so opening one never touches the others
    component ScreenSlot: Instantiator {
        id: slotInst
        property int slot: 2
        model: 1
        active: Auth.isReady && Screens.openSlots.indexOf(slot) >= 0
        delegate: ScreenWindow { slot: slotInst.slot }
    }
    ScreenSlot { slot: 2 }
    ScreenSlot { slot: 3 }
    ScreenSlot { slot: 4 }
    ScreenSlot { slot: 5 }

    Toaster {
        parent: Overlay.overlay
        z: 1000
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: 16
    }

    Shortcut { sequence: "Alt+Left"; onActivated: Router.back() }
    Shortcut { sequence: "F11"; enabled: Router.page === "live"; onActivated: window.immersive = !window.immersive }
    Shortcut { sequence: "Esc"; enabled: window.immersive; onActivated: window.immersive = false }
    Shortcut { sequence: "F5"; onActivated: { Cluster.refresh(); Cameras.refresh(); Nodes.refresh() } }
}
