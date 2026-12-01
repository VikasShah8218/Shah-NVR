import QtQuick
import App
import "../../theme"
import "../../components"

// The synchronized-playback grid (port of nvr_client SyncGrid.tsx). A plain Item (no Layout sizing from its own
// width, R8) holding a FIXED Repeater of 6 tiles (an integer model that changes would recreate every tile =
// every player reconnects). Each tile places itself from Sync.tiles[index] (fractions of the grid).
Item {
    id: wrap
    objectName: "syncGrid"

    // Players are created one per 150 ms (each costs ~0.35 s of GUI time: mpv + render context; four at once
    // froze the UI ~1.5 s, measured 2026-11-30). Tiles [0, readyTiles) may have a player.
    property int readyTiles: 0
    Timer {
        interval: 150
        repeat: true
        running: wrap.readyTiles < Sync.tiles.length
        triggeredOnStart: true
        onTriggered: wrap.readyTiles++
    }

    readonly property real gridWidth: Sync.aspect > 0 ? Math.max(0, Math.min(width, height * Sync.aspect)) : 0
    readonly property real gridHeight: Sync.aspect > 0 ? gridWidth / Sync.aspect : 0

    // camera id of the visible tile under a point (grid coordinates), 0 = none
    function cameraAt(px, py) {
        for (const t of Sync.tiles) {
            if (t.visible && px >= t.x * grid.width && px < (t.x + t.w) * grid.width
                    && py >= t.y * grid.height && py < (t.y + t.h) * grid.height)
                return t.cameraId
        }
        return 0
    }

    Item {
        id: grid
        width: wrap.gridWidth
        height: wrap.gridHeight
        anchors.centerIn: parent

        Repeater {
            model: 6
            SyncTile {
                id: syncTile
                ready: index < wrap.readyTiles
                gridWidth: grid.width
                gridHeight: grid.height
                onDragMoved: p => {
                    const g = mapToItem(grid, p.x, p.y)
                    ghost.x = g.x - ghost.width / 2
                    ghost.y = g.y - ghost.height / 2
                    ghost.label = info ? info.name : ""
                    ghost.visible = true
                }
                onDropped: (cameraId, p) => {
                    ghost.visible = false
                    const g = mapToItem(grid, p.x, p.y)
                    const target = wrap.cameraAt(g.x, g.y)
                    if (target > 0 && target !== cameraId)
                        Sync.swap(cameraId, target)
                }
            }
        }

        // swap: the dragged camera's name follows the mouse
        Rectangle {
            id: ghost
            property string label: ""
            visible: false
            z: 10
            width: ghostText.implicitWidth + 24
            height: 28
            radius: Theme.radiusSm
            color: Theme.popover
            border.color: Theme.primary
            Text {
                id: ghostText
                anchors.centerIn: parent
                text: "⇄ " + ghost.label
                color: Theme.foreground
                font.family: Theme.font
                font.pixelSize: Theme.textXs
            }
        }
    }

    // before the first timeline click
    Rectangle {
        visible: !Sync.started
        anchors.centerIn: parent
        z: 20
        radius: Theme.radius
        color: Qt.rgba(0, 0, 0, 0.6)
        implicitWidth: startText.implicitWidth + 24
        implicitHeight: startText.implicitHeight + 14
        Text {
            id: startText
            anchors.centerIn: parent
            text: "Click on the timeline to start playback"
            color: "white"
            font.family: Theme.font
            font.pixelSize: Theme.textSm
        }
    }
}
