import QtQuick
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"
import "../../video"

// One camera of synchronized playback (port of nvr_client SyncTile.tsx). Slot `index` shows camera
// Sync.order[index]; its geometry, playlist URL and state come from Sync.tiles[index]. The player itself is
// steered by SyncStore._tick (seek / speed nudge / pause / suspend): this file only draws it.
// Click = ★ (focus: panels, markers, audio), double-click = enlarge, drag onto another tile = swap.
Item {
    id: tile

    required property int index
    property real gridWidth: 0
    property real gridHeight: 0
    property bool dragging: false
    property bool ready: true          // SyncGrid creates players one per 150 ms (a burst froze the UI ~1.5 s)
    signal dragMoved(point p)       // in tile coordinates
    signal dropped(int cameraId, point p)

    readonly property var info: index < Sync.tiles.length ? Sync.tiles[index] : null
    readonly property int cameraId: info ? info.cameraId : 0
    readonly property var player: videoLoader.item ? videoLoader.item.player : null
    property double frameTime: 0

    visible: !!info && info.visible
    x: info ? info.x * gridWidth + 1 : 0
    y: info ? info.y * gridHeight + 1 : 0
    width: info ? Math.max(0, info.w * gridWidth - 2) : 0
    height: info ? Math.max(0, info.h * gridHeight - 2) : 0

    // (onPlayerChanged does not fire for a player that already exists when the tile is created)
    onPlayerChanged: player ? Sync.registerTile(index, player) : Sync.unregisterTile(index)
    Component.onCompleted: if (player) Sync.registerTile(index, player)
    Component.onDestruction: Sync.unregisterTile(index)

    Rectangle { anchors.fill: parent; color: Theme.video; radius: Theme.radiusSm }

    // R5: no camera in this slot = no player at all
    Loader {
        id: videoLoader
        anchors.fill: parent
        active: !!tile.info && tile.ready
        sourceComponent: VideoView {
            mode: "playback"
            source: tile.info ? tile.info.url : ""
            player.trickSource: tile.info ? tile.info.trickUrl : ""   // SyncStore turns player.trick on above 4x
            showInfo: false
            player.volume: Prefs.playbackVolume
        }
    }

    // the time of the frame on screen (4 Hz)
    Timer {
        interval: 250
        repeat: true
        running: tile.visible && !!tile.player && !!tile.info && tile.info.state === "playing"
        onTriggered: tile.frameTime = tile.player.wallClockMs()
    }

    // waiting for the timeline / the playlist
    Spinner {
        visible: !!tile.info && tile.info.state === "loading" && (!tile.player || tile.player.playState !== "connecting")
        anchors.centerIn: parent
    }

    // a recording gap of this camera
    Rectangle {
        visible: !!tile.info && tile.info.state === "gap"
        anchors.fill: parent
        color: Theme.alpha(Theme.video, 0.8)
        AppText {
            anchors.centerIn: parent
            width: parent.width - 16
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.WordWrap
            variant: "small"
            text: !tile.info ? "" : tile.info.edge ? "Waiting for new recordings…"
                : "No recording" + (tile.info.nextAt > 0 ? " · next at " + Fmt.time(tile.info.nextAt) : " for the rest of the day")
        }
    }

    // ↻ on a failed tile (VideoView shows the error text)
    RefreshButton {
        visible: !!tile.info && tile.info.state === "error"
        anchors.top: parent.top
        anchors.right: parent.right
        anchors.topMargin: 30
        anchors.rightMargin: 6
        z: 6
        player: tile.player
    }

    // header: ★ name 🔊 ... frame time
    Rectangle {
        width: parent.width
        height: 26
        z: 2
        radius: Theme.radiusSm
        gradient: Gradient {
            GradientStop { position: 0; color: Qt.rgba(0, 0, 0, 0.6) }
            GradientStop { position: 1; color: "transparent" }
        }
        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 8
            anchors.rightMargin: 8
            spacing: 5
            Icon { visible: !!tile.info && tile.info.focused; name: "star"; size: 13; color: Theme.warning }
            Text {
                text: tile.info ? tile.info.name : ""
                color: "white"
                font.family: Theme.font
                font.pixelSize: tile.info && tile.info.big ? Theme.textSm : Theme.textXs
                font.weight: Font.Medium
                elide: Text.ElideRight
                Layout.fillWidth: true
            }
            Icon { visible: !!tile.info && tile.info.audible; name: "volume-2"; size: 13; color: "white" }
            Text {
                visible: !!tile.info && tile.info.state === "playing" && tile.frameTime > 0
                text: Fmt.time(tile.frameTime)
                color: Qt.rgba(1, 1, 1, 0.9)
                font.family: Theme.font
                font.pixelSize: Theme.textXs
            }
        }
    }

    // focus ring
    Rectangle {
        anchors.fill: parent
        z: 4
        color: "transparent"
        radius: Theme.radiusSm
        border.width: tile.info && tile.info.focused ? 2 : 1
        border.color: tile.info && tile.info.focused ? Theme.primary : Theme.border
    }

    MouseArea {
        id: area
        objectName: "syncTileArea"
        anchors.fill: parent
        z: 5
        cursorShape: tile.dragging ? Qt.ClosedHandCursor : Qt.PointingHandCursor
        property point pressAt
        onPressed: mouse => { pressAt = Qt.point(mouse.x, mouse.y); tile.dragging = false }
        onPositionChanged: mouse => {
            if (!pressed || Sync.enlargedId > 0)
                return
            if (!tile.dragging && Math.abs(mouse.x - pressAt.x) + Math.abs(mouse.y - pressAt.y) > 12)
                tile.dragging = true
            if (tile.dragging)
                tile.dragMoved(Qt.point(mouse.x, mouse.y))
        }
        onReleased: mouse => {
            if (tile.dragging) {
                tile.dragging = false
                tile.dropped(tile.cameraId, Qt.point(mouse.x, mouse.y))
            }
        }
        onClicked: if (!tile.dragging) Sync.setFocus(tile.cameraId)
        onDoubleClicked: Sync.toggleEnlarge(tile.cameraId)
    }
}
