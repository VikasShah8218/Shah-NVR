import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"

// Layout editor (docs/CUSTOM_GRID_PLAN.md Phase 1): pick columns and rows (1–6), drag over cells to merge them into
// one tile, click a merged tile to split it. Tiles are numbered in reading order (tile 1 = top-left). Saving makes
// it the grid's layout; LiveStore checks it again (features/live/layouts.py validate_layout).
AppDialog {
    id: editor
    objectName: "layoutEditor"
    // the Live window this belongs to: the main one (Live) or a pop-out (Screens.storeFor(slot), Phase 3)
    property var liveStore: Live

    property string editId: ""  // the custom layout being edited; "" = a new one
    property int cols: 2
    property int rows: 2
    property var tiles: []      // [[row, col, rowSpan, colSpan]] in reading order
    property string error: ""
    // drag selection in cells (-1 = none)
    property int selR0: -1
    property int selC0: -1
    property int selR1: -1
    property int selC1: -1

    readonly property string problem: tiles.length > 16 ? "Up to 16 tiles: merge some cells (now " + tiles.length + ")."
                                     : nameField.text.trim() === "" ? "Enter a name." : ""

    width: Math.min(680, parent ? parent.width - 40 : 680)
    title: editId === "" ? "New layout" : "Edit layout"
    description: "Drag over cells to merge them into one tile. Click a big tile to split it again."

    function sorted(list) {
        return list.slice().sort((a, b) => a[0] - b[0] || a[1] - b[1])
    }
    function cells(c, r) {
        const out = []
        for (let rr = 0; rr < r; rr++)
            for (let cc = 0; cc < c; cc++)
                out.push([rr, cc, 1, 1])
        return out
    }
    function load(layout, name) {
        cols = layout ? layout.cols : 3
        rows = layout ? layout.rows : 3
        tiles = layout ? sorted(layout.tiles.map(t => [t[0], t[1], t[2], t[3]])) : cells(3, 3)
        nameField.text = name
        error = ""
        selR0 = -1
        open()
        nameField.forceActiveFocus()
    }
    // a new layout, starting from the current grid layout
    function openNew() {
        editId = ""
        const n = liveStore.layouts.filter(l => l.custom).length + 1
        load(liveStore.layoutById(liveStore.layoutId), "My layout " + n)
    }
    function openEdit(layoutId) {
        const layout = liveStore.layoutById(layoutId)
        if (!layout || !layout.custom)
            return openNew()
        editId = layoutId
        load(layout, layout.name)
    }
    function setSize(c, r) {
        if (c === cols && r === rows)
            return
        cols = c
        rows = r
        tiles = cells(c, r)
        error = ""
    }
    function tileAt(r, c) {
        return tiles.findIndex(t => r >= t[0] && r < t[0] + t[2] && c >= t[1] && c < t[1] + t[3])
    }
    // merge the selected cells; tiles cut by the selection are pulled in whole, so every tile stays a rectangle
    function merge(r0, c0, r1, c1) {
        let top = Math.min(r0, r1), bottom = Math.max(r0, r1), left = Math.min(c0, c1), right = Math.max(c0, c1)
        let grown = true
        while (grown) {
            grown = false
            for (const t of tiles) {
                const tb = t[0] + t[2] - 1, tr = t[1] + t[3] - 1
                const hits = !(tb < top || t[0] > bottom || tr < left || t[1] > right)
                const inside = t[0] >= top && tb <= bottom && t[1] >= left && tr <= right
                if (hits && !inside) {
                    top = Math.min(top, t[0]); bottom = Math.max(bottom, tb)
                    left = Math.min(left, t[1]); right = Math.max(right, tr)
                    grown = true
                }
            }
        }
        const keep = tiles.filter(t => !(t[0] >= top && t[0] + t[2] - 1 <= bottom && t[1] >= left && t[1] + t[3] - 1 <= right))
        tiles = sorted(keep.concat([[top, left, bottom - top + 1, right - left + 1]]))
        error = ""
    }
    function split(index) {
        const t = tiles[index]
        if (!t || (t[2] === 1 && t[3] === 1))
            return
        const parts = []
        for (let r = t[0]; r < t[0] + t[2]; r++)
            for (let c = t[1]; c < t[1] + t[3]; c++)
                parts.push([r, c, 1, 1])
        tiles = sorted(tiles.filter((_, i) => i !== index).concat(parts))
        error = ""
    }
    function layoutData(id) {
        return { id: id, name: nameField.text, cols: cols, rows: rows, tiles: tiles }
    }
    function save(asNew) {
        if (problem !== "")
            return
        error = liveStore.saveLayout(layoutData(asNew ? "" : editId))
        if (error === "")
            close()
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 16
        ColumnLayout {
            spacing: 5
            AppText { text: "Columns"; font.weight: Font.Medium }
            ToggleGroup {
                objectName: "editorCols"
                options: [1, 2, 3, 4, 5, 6]
                value: editor.cols
                onPicked: v => editor.setSize(v, editor.rows)
            }
        }
        ColumnLayout {
            spacing: 5
            AppText { text: "Rows"; font.weight: Font.Medium }
            ToggleGroup {
                objectName: "editorRows"
                options: [1, 2, 3, 4, 5, 6]
                value: editor.rows
                onPicked: v => editor.setSize(editor.cols, v)
            }
        }
        Item { Layout.fillWidth: true }
        AppButton {
            text: "Reset"
            iconName: "undo-2"
            variant: "ghost"
            size: "sm"
            tip: "Back to single cells"
            Layout.alignment: Qt.AlignBottom
            onClicked: { editor.tiles = editor.cells(editor.cols, editor.rows); editor.error = "" }
        }
    }

    // the grid being edited (16:9 like the Live grid)
    Rectangle {
        id: board
        Layout.fillWidth: true
        Layout.preferredHeight: width * 9 / 16
        color: Theme.video
        radius: Theme.radiusSm

        readonly property real gap: 4
        readonly property real cellW: (width - gap) / editor.cols
        readonly property real cellH: (height - gap) / editor.rows

        Repeater {
            model: editor.tiles
            delegate: Rectangle {
                id: tileRect
                required property var modelData
                required property int index
                readonly property bool merged: modelData[2] > 1 || modelData[3] > 1
                x: board.gap + modelData[1] * board.cellW
                y: board.gap + modelData[0] * board.cellH
                width: modelData[3] * board.cellW - board.gap
                height: modelData[2] * board.cellH - board.gap
                radius: Theme.radiusSm
                color: merged ? Theme.alpha(Theme.primary, 0.22) : Theme.alpha(Theme.card, 0.9)
                border.color: merged ? Theme.alpha(Theme.primary, 0.6) : Theme.border
                Text {
                    anchors.centerIn: parent
                    text: tileRect.index + 1
                    color: tileRect.merged ? Theme.primary : Theme.mutedForeground
                    font.family: Theme.font
                    font.pixelSize: Math.max(11, Math.min(22, tileRect.height / 3))
                    font.weight: Font.DemiBold
                }
            }
        }

        // the drag selection
        Rectangle {
            visible: editor.selR0 >= 0
            x: board.gap / 2 + Math.min(editor.selC0, editor.selC1) * board.cellW
            y: board.gap / 2 + Math.min(editor.selR0, editor.selR1) * board.cellH
            width: (Math.abs(editor.selC1 - editor.selC0) + 1) * board.cellW
            height: (Math.abs(editor.selR1 - editor.selR0) + 1) * board.cellH
            radius: Theme.radiusSm
            color: Theme.alpha(Theme.primary, 0.18)
            border.color: Theme.primary
            border.width: 2
        }

        MouseArea {
            objectName: "editorBoard"
            anchors.fill: parent
            cursorShape: Qt.CrossCursor
            function cellOf(x, y) {
                return [Math.max(0, Math.min(editor.rows - 1, Math.floor((y - board.gap / 2) / board.cellH))),
                        Math.max(0, Math.min(editor.cols - 1, Math.floor((x - board.gap / 2) / board.cellW)))]
            }
            onPressed: mouse => {
                const cell = cellOf(mouse.x, mouse.y)
                editor.selR0 = editor.selR1 = cell[0]
                editor.selC0 = editor.selC1 = cell[1]
            }
            onPositionChanged: mouse => {
                if (editor.selR0 < 0)
                    return
                const cell = cellOf(mouse.x, mouse.y)
                editor.selR1 = cell[0]
                editor.selC1 = cell[1]
            }
            onReleased: {
                if (editor.selR0 < 0)
                    return
                if (editor.selR0 === editor.selR1 && editor.selC0 === editor.selC1)
                    editor.split(editor.tileAt(editor.selR0, editor.selC0))  // a click: split a merged tile
                else
                    editor.merge(editor.selR0, editor.selC0, editor.selR1, editor.selC1)
                editor.selR0 = -1
            }
            onCanceled: editor.selR0 = -1
        }
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 12
        ColumnLayout {
            spacing: 5
            Layout.fillWidth: true
            AppText { text: "Name"; font.weight: Font.Medium }
            AppInput {
                id: nameField
                objectName: "layoutNameField"
                Layout.fillWidth: true
                placeholderText: "e.g. Gate + corridor"
                maximumLength: 40
                onAccepted: editor.save(false)
            }
        }
        AppText {
            text: editor.tiles.length + (editor.tiles.length === 1 ? " tile" : " tiles")
            variant: "muted"
            Layout.alignment: Qt.AlignBottom
            Layout.bottomMargin: 8
        }
    }
    AppText {
        visible: editor.error !== "" || editor.problem !== ""
        text: editor.error !== "" ? editor.error : editor.problem
        color: editor.error !== "" || editor.tiles.length > 16 ? Theme.danger : Theme.mutedForeground
        wrapMode: Text.WordWrap
        elide: Text.ElideNone
        Layout.fillWidth: true
    }

    footer: [
        AppButton {
            visible: editor.editId !== ""
            text: "Delete"
            iconName: "trash-2"
            variant: "outline"
            onClicked: deleteDialog.openFor(editor.editId)
        },
        Item { Layout.fillWidth: true },
        AppButton { text: "Cancel"; variant: "outline"; onClicked: editor.close() },
        AppButton {
            visible: editor.editId !== ""
            text: "Save as new"
            variant: "outline"
            enabled: editor.problem === ""
            onClicked: editor.save(true)
        },
        AppButton {
            objectName: "layoutSaveButton"
            text: "Save"
            enabled: editor.problem === ""
            onClicked: editor.save(false)
        }
    ]

    ConfirmDialog {
        id: deleteDialog
        property string layoutId: ""
        property int usedBy: 0
        function openFor(id) {
            layoutId = id
            usedBy = liveStore.viewsUsingLayout(id)
            open()
        }
        title: "Delete layout?"
        description: "\"" + nameField.text + "\" will be removed."
                     + (usedBy > 0 ? " " + usedBy + (usedBy === 1 ? " saved view uses" : " saved views use")
                                     + " it; they will open as 4 × 4." : "")
        confirmLabel: "Delete"
        destructive: true
        onConfirmed: {
            liveStore.deleteLayout(layoutId)
            editor.close()
        }
    }
}
