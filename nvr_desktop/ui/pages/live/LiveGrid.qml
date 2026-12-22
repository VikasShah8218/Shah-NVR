import QtQuick
import App

// The tile area of one Live window (the main Live page or a pop-out window, docs/CUSTOM_GRID_PLAN.md Phase 3).
// A plain Item, not a Grid: each tile is placed from liveStore.tileRects (fractions of this area), so any layout
// (1+5, corridors, custom) is drawn by moving and resizing the same 16 tiles. They are never re-created when the
// layout changes or a camera is placed, so the other tiles keep playing (docs/memory/11 §8).
// A hidden tile has no camera, which stops its video.
Item {
    id: grid
    objectName: "liveGrid"

    property var liveStore: Live
    property string protocol: "auto"
    property bool suspended: false   // main-stream view open, page hidden, window minimised / closing: pause
    property int releasedTiles: 0    // tiles [0, releasedTiles) have destroyed their players (one per frame)
    readonly property real spacing: 4
    signal expand(int cameraId)

    Repeater {
        model: 16
        delegate: LiveTile {
            liveStore: grid.liveStore
            readonly property var rect: index < grid.liveStore.tileCount ? grid.liveStore.tileRects[index] : null
            visible: !!rect
            cameraId: rect ? grid.liveStore.tiles[index] ?? null : null
            gridProtocol: grid.protocol
            suspended: grid.suspended
            released: index < grid.releasedTiles
            // a cell is (area + spacing) × fraction; each tile gives back one spacing as the gap
            x: rect ? Math.round(rect.x * (grid.width + grid.spacing)) : 0
            y: rect ? Math.round(rect.y * (grid.height + grid.spacing)) : 0
            width: rect ? Math.max(0, Math.round((rect.x + rect.w) * (grid.width + grid.spacing)) - grid.spacing - x) : 0
            height: rect ? Math.max(0, Math.round((rect.y + rect.h) * (grid.height + grid.spacing)) - grid.spacing - y) : 0
            onExpand: id => grid.expand(id)
        }
    }
}
