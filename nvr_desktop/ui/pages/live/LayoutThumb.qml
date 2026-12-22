import QtQuick
import "../../theme"

// Small picture of a grid layout ({cols, rows, tiles: [[row, col, rowSpan, colSpan]]}), used by the layout and
// views pickers (docs/CUSTOM_GRID_PLAN.md Phase 1).
Item {
    id: thumb

    property var layout: null
    property bool active: false
    property real gap: 1.5

    implicitWidth: 40
    implicitHeight: 24

    Repeater {
        model: thumb.layout ? thumb.layout.tiles : []
        delegate: Rectangle {
            required property var modelData
            readonly property real stepX: (thumb.width + thumb.gap) / thumb.layout.cols
            readonly property real stepY: (thumb.height + thumb.gap) / thumb.layout.rows
            x: modelData[1] * stepX
            y: modelData[0] * stepY
            width: modelData[3] * stepX - thumb.gap
            height: modelData[2] * stepY - thumb.gap
            radius: 1.5
            color: thumb.active ? Theme.alpha(Theme.primary, 0.6) : Theme.alpha(Theme.foreground, 0.25)
        }
    }
}
