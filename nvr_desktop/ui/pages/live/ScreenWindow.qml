import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"

// A pop-out Live window for another monitor (docs/CUSTOM_GRID_PLAN.md Phase 3, §11.1): the grid and a slim toolbar
// (layout, views, tour, ‹ › pages, "Show on" monitor, full screen, back to the main window, close) plus a camera
// list that opens from the toolbar. It has its own LiveStore (Screens.storeFor(slot)), so its layout, cameras and
// tour are its own. Created / destroyed by Main.qml when Screens opens / closes the slot.
// - Minimised: its tiles pause and its tour loads no video (same rule as a hidden Live page).
// - Closing: the tiles pause, then free their players one per frame (no ~1.6 s UI freeze), then Screens.close.
// - App quitting (Screens.quitting): the same, invisible (opacity 0, still rendering), then Screens.quitReleased.
// - Where it is (monitor, place, size, full screen) is reported to Screens, which brings it back after a restart.
ApplicationWindow {
    id: win
    objectName: "screenWindow"

    required property int slot
    readonly property var liveStore: Screens.storeFor(slot)
    property string protocol: Prefs.liveProtocol
    property bool showList: false
    property bool closing: false
    property bool quitting: false  // the app is closing: free the players, then report (Screens.quitReleased)
    property int releasedTiles: 0
    property bool placed: false
    property int visibilityBeforeFull: Window.Windowed
    readonly property bool minimized: visibility === Window.Minimized
    readonly property bool fullScreen: visibility === Window.FullScreen
    readonly property bool compact: width < 1250

    transientParent: null  // its own top-level window: not kept above, nor minimised with, the main window
    title: "Live " + slot + " · " + (liveStore.currentViewName !== "" ? liveStore.currentViewName : liveStore.layoutName)
    width: 1280
    height: 760
    minimumWidth: 720
    minimumHeight: 420
    color: Theme.background
    font.family: Theme.font
    visible: false  // shown once placed (Component.onCompleted)

    Component.onCompleted: {
        const p = Screens.placement(slot)
        x = p.x; y = p.y; width = p.width; height = p.height
        if (p.fullscreen)
            showFullScreen()
        else
            show()
        placed = true
        note()
        for (const id of liveStore.onView)
            liveStore.ensureUrls(id)
    }

    function note() {
        if (placed && !closing && !minimized)
            Screens.noteWindow(slot, screen ? screen.name : "", x, y, width, height, fullScreen)
    }
    onXChanged: note()
    onYChanged: note()
    onWidthChanged: note()
    onHeightChanged: note()
    onScreenChanged: note()
    onVisibilityChanged: {
        note()
        liveStore.setTourHidden(minimized)  // a minimised window: the tour keeps counting, loads nothing (D7)
        if (minimized)
            liveStore.muteAll()
    }

    function toggleFullScreen() {
        if (fullScreen) {
            visibility = visibilityBeforeFull === Window.FullScreen ? Window.Windowed : visibilityBeforeFull
        } else {
            visibilityBeforeFull = visibility
            showFullScreen()
        }
    }

    // "Show on": the middle of that monitor, at this size (full screen moves along)
    function moveTo(monitorName) {
        const wasFull = fullScreen
        if (wasFull)
            showNormal()
        const r = Screens.centeredOn(monitorName, width, height)
        if (!r)
            return
        x = r.x; y = r.y; width = r.width; height = r.height
        if (wasFull)
            Qt.callLater(showFullScreen)
    }

    onClosing: close => {
        if (releasedTiles >= 16)
            return  // players freed: really close (Screens.close destroys this window)
        close.accepted = false
        if (!closing) {
            closing = true
            expandDialog.close()
            liveStore.stopTour()
            liveStore.muteAll()
            releaseTimer.start()
        }
    }
    // app quitting: look closed at once, but keep rendering, so each player is freed on its own frame
    Connections {
        target: Screens
        function onQuitChanged() {
            if (!Screens.quitting || win.quitting)
                return
            win.quitting = true
            win.opacity = 0
            if (win.minimized)
                win.showNormal()  // a minimised window renders no frames
            if (!win.closing) {
                win.closing = true
                expandDialog.close()
                win.liveStore.stopTour()
                win.liveStore.muteAll()
                releaseTimer.start()
            }
        }
    }
    Timer {
        id: releaseTimer
        interval: win.quitting ? 30 : 60
        repeat: true
        onTriggered: {
            if (win.releasedTiles < 16) {
                win.releasedTiles++
                win.update()  // render one frame so this tile's GL context is freed now, on its own frame
            } else {
                stop()
                if (win.quitting)
                    Screens.quitReleased(win.slot)
                else
                    Screens.close(win.slot)
            }
        }
    }

    Connections {  // another application in front: no sound (same as the main Live page)
        target: Qt.application
        function onStateChanged() { if (Qt.application.state !== Qt.ApplicationActive) win.liveStore.muteAll() }
    }

    Shortcut { sequence: "F11"; onActivated: win.toggleFullScreen() }
    Shortcut { sequence: "Esc"; enabled: win.fullScreen; onActivated: win.toggleFullScreen() }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        // ------------------------------------------------------------------ slim toolbar
        Rectangle {
            visible: !win.fullScreen || topZoneHover.hovered
            Layout.fillWidth: true
            implicitHeight: 46
            color: Theme.alpha(Theme.card, 0.4)
            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.border }
            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 10
                anchors.rightMargin: 10
                spacing: 8
                AppButton {
                    objectName: "screenCameraList"
                    variant: win.showList ? "secondary" : "ghost"
                    size: "icon"
                    iconName: win.showList ? "panel-left-close" : "panel-left-open"
                    implicitHeight: 30
                    tip: win.showList ? "Hide the camera list" : "Cameras: click or drag onto a tile"
                    onClicked: {
                        win.showList = !win.showList
                        if (win.showList && cameraListStore)
                            cameraListStore.refresh()
                    }
                }
                AppText {
                    text: "Live " + win.slot
                    font.weight: Font.DemiBold
                }
                LayoutPicker {
                    liveStore: win.liveStore
                    onEditRequested: id => id === "" ? layoutEditor.openNew() : layoutEditor.openEdit(id)
                }
                ViewsMenu { liveStore: win.liveStore }
                // the played group / location: ✕ = back to all cameras
                Rectangle {
                    visible: win.liveStore.scopeId > 0 && !win.compact
                    implicitHeight: 30
                    implicitWidth: scopeRow.implicitWidth + 12
                    radius: Theme.radiusSm
                    color: Theme.alpha(Theme.accent, 0.5)
                    border.color: Theme.border
                    RowLayout {
                        id: scopeRow
                        anchors.verticalCenter: parent.verticalCenter
                        x: 8
                        spacing: 4
                        Icon { name: win.liveStore.scopeKind === "location" ? "map-pin" : "folder"; size: 14; color: Theme.alpha(Theme.primary, 0.85) }
                        AppText { text: win.liveStore.scopeName; Layout.maximumWidth: 140 }
                        AppButton {
                            variant: "ghost"; size: "icon"; iconName: "x"; implicitHeight: 24
                            tip: "Stop playing it"
                            onClicked: win.liveStore.clearScope()
                        }
                    }
                }
                RowLayout {
                    visible: win.liveStore.gridTotal > 0 && !win.liveStore.touring
                    spacing: 2
                    AppButton {
                        objectName: "screenPrev"
                        variant: "ghost"; size: "icon"; iconName: "chevron-left"; implicitHeight: 30
                        tip: "Previous cameras"
                        enabled: !win.liveStore.gridPaging
                        onClicked: win.liveStore.prevGridPage()
                    }
                    AppText {
                        text: win.liveStore.gridPaging ? "Loading…" : win.liveStore.gridPage > 0
                              ? win.liveStore.gridPage + " / " + win.liveStore.gridPages : win.liveStore.gridPages + " pages"
                        variant: "small"
                        horizontalAlignment: Text.AlignHCenter
                        Layout.minimumWidth: 56
                    }
                    AppButton {
                        objectName: "screenNext"
                        variant: "ghost"; size: "icon"; iconName: "chevron-right"; implicitHeight: 30
                        tip: "Next cameras"
                        enabled: !win.liveStore.gridPaging
                        onClicked: win.liveStore.nextGridPage()
                    }
                }
                TourControls { liveStore: win.liveStore; compact: true }
                Item { Layout.fillWidth: true }
                AppButton {
                    id: showOnButton
                    objectName: "screenShowOn"
                    text: win.compact ? "" : "Show on"
                    iconName: "monitor"
                    variant: "outline"
                    size: win.compact ? "icon" : "sm"
                    implicitHeight: 30
                    tip: "Move this window to another monitor"
                    onClicked: monitorMenu.visible ? monitorMenu.close() : monitorMenu.open()
                    Popup {
                        id: monitorMenu
                        objectName: "screenMonitorMenu"
                        y: showOnButton.height + 4
                        x: showOnButton.width - width
                        width: 260
                        padding: 6
                        background: Rectangle { color: Theme.popover; radius: Theme.radius; border.color: Theme.border }
                        contentItem: ColumnLayout {
                            spacing: 2
                            Repeater {
                                model: Screens.monitors
                                delegate: AppButton {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    text: modelData.label
                                    iconName: win.screen && win.screen.name === modelData.name ? "check" : "monitor"
                                    variant: "ghost"
                                    size: "sm"
                                    onClicked: { monitorMenu.close(); win.moveTo(modelData.name) }
                                }
                            }
                        }
                    }
                }
                AppButton {
                    text: win.compact ? "" : (win.fullScreen ? "Exit full screen" : "Full screen")
                    iconName: win.fullScreen ? "minimize" : "maximize"
                    variant: "outline"
                    size: win.compact ? "icon" : "sm"
                    implicitHeight: 30
                    tip: win.fullScreen ? "Esc" : "F11"
                    onClicked: win.toggleFullScreen()
                }
                AppButton {
                    objectName: "screenBackToMain"
                    text: win.compact ? "" : "Back to main window"
                    iconName: "undo-2"
                    variant: "outline"
                    size: win.compact ? "icon" : "sm"
                    implicitHeight: 30
                    tip: "Move this grid back into the main window (its grid must be empty) and close this one"
                    onClicked: {
                        const error = Screens.backToMain(win.slot)
                        if (error)
                            Toasts.error(error)
                    }
                }
                AppButton {
                    objectName: "screenClose"
                    variant: "ghost"; size: "icon"; iconName: "x"; implicitHeight: 30
                    tip: "Close this window"
                    onClicked: win.close()
                }
            }
        }

        // too many tiles in all Live windows together (D14): once per session
        Rectangle {
            objectName: "screenLoadBanner"
            visible: Screens.loadWarning
            Layout.fillWidth: true
            implicitHeight: 34
            color: Theme.alpha(Theme.warning, 0.12)
            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 12
                anchors.rightMargin: 8
                spacing: 8
                Icon { name: "triangle-alert"; color: Theme.warning }
                AppText {
                    text: Screens.totalTiles + " cameras are playing in all Live windows. Video may stutter on this PC."
                    color: Theme.warning
                    Layout.fillWidth: true
                    elide: Text.ElideRight
                }
                AppButton { variant: "ghost"; size: "icon"; iconName: "x"; implicitHeight: 24; onClicked: Screens.dismissLoadWarning() }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 0

            // ------------------------------------------------------------------ camera list (hidden by default)
            Rectangle {
                visible: win.showList
                Layout.preferredWidth: 240
                Layout.fillHeight: true
                color: Theme.alpha(Theme.card, 0.3)
                Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: Theme.border }
                ColumnLayout {
                    anchors.fill: parent
                    anchors.rightMargin: 1
                    spacing: 0
                    AppInput {
                        Layout.fillWidth: true
                        Layout.margins: 10
                        iconName: "search"
                        placeholderText: "Search cameras"
                        onTextChanged: if (cameraListStore) cameraListStore.setSearch(text)
                    }
                    ListView {
                        id: cameraList
                        objectName: "screenCameraListView"
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        leftMargin: 6
                        rightMargin: 6
                        clip: true
                        model: cameraListStore ? cameraListStore.listModel : null
                        ScrollBar.vertical: AppScrollBar {}
                        delegate: Rectangle {
                            id: entry
                            required property var model
                            width: cameraList.width - 12
                            height: 34
                            radius: Theme.radiusSm
                            color: entryArea.containsMouse && model.enabled ? Theme.accent : "transparent"
                            opacity: model.enabled ? 1 : 0.5
                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 8
                                anchors.rightMargin: 8
                                spacing: 8
                                StatusDot { status: entry.model.status }
                                AppText { text: entry.model.name; Layout.fillWidth: true }
                                AppText {
                                    visible: win.liveStore.onView.includes(entry.model.id)
                                    text: "on view"
                                    color: Theme.primary
                                    font.pixelSize: 10
                                }
                            }
                            MouseArea {
                                id: entryArea
                                anchors.fill: parent
                                enabled: entry.model.enabled
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                drag.target: ghost
                                drag.threshold: 6
                                onPressed: mouse => ghost.begin("camera", entry.model.id, entry.model.name,
                                                                entry.mapToItem(ghost.parent, mouse.x, mouse.y))
                                drag.onActiveChanged: {
                                    if (!drag.active)
                                        ghost.Drag.drop()
                                    ghost.dragging = drag.active
                                }
                                onClicked: win.liveStore.place(entry.model.id)
                            }
                        }
                        footer: AppButton {
                            visible: !!cameraListStore && cameraListStore.hasMore
                            width: visible ? cameraList.width - 12 : 0
                            height: visible ? 30 : 0
                            variant: "ghost"
                            size: "sm"
                            text: cameraListStore && cameraListStore.loadingMore ? "Loading…" : cameraListStore ? cameraListStore.moreLabel : ""
                            onClicked: cameraListStore.loadMore()
                        }
                    }
                }
            }

            // ------------------------------------------------------------------ the grid
            Item {
                Layout.fillWidth: true
                Layout.fillHeight: true
                LiveGrid {
                    id: screenGrid
                    objectName: "screenGrid"
                    anchors.fill: parent
                    anchors.margins: 4
                    liveStore: win.liveStore
                    protocol: win.protocol
                    suspended: expandDialog.visible || win.minimized || win.closing
                    releasedTiles: win.releasedTiles
                    onExpand: id => expandDialog.openFor(id)
                }
                // closing: the players are freed one by one
                Rectangle {
                    visible: win.closing
                    anchors.fill: parent
                    color: Theme.alpha(Theme.background, 0.7)
                    AppText { anchors.centerIn: parent; text: "Closing…"; variant: "muted" }
                }
            }
        }
    }

    readonly property var cameraListStore: Screens.cameraList(slot)

    // full screen: the toolbar shows while the mouse is at the top edge (and stays while it is over the toolbar)
    Item {
        visible: win.fullScreen
        anchors.top: parent.top
        width: parent.width
        height: topZoneHover.hovered ? 46 : 6
        z: 50
        HoverHandler { id: topZoneHover }
    }

    DragGhost { id: ghost }
    LayoutEditorDialog { id: layoutEditor; liveStore: win.liveStore }
    MainStreamDialog {
        id: expandDialog
        liveStore: win.liveStore
        protocol: win.protocol
        slot: win.slot
    }
}
