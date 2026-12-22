import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"

// Layout dropdown of the Live toolbar (docs/CUSTOM_GRID_PLAN.md Phase 1): the ready-made layouts, the user's own
// ("My layouts", ✎ edits one) and "Custom layouts…" (the editor, starting from the current layout).
AppButton {
    id: picker
    objectName: "livelayoutPicker"
    // the Live window this belongs to: the main one (Live) or a pop-out (Screens.storeFor(slot), Phase 3)
    property var liveStore: Live

    signal editRequested(string layoutId)  // "" = a new layout

    variant: "outline"
    size: "sm"
    implicitWidth: pickerRow.implicitWidth + 20
    tip: "Grid layout"
    onClicked: popup.opened ? popup.close() : popup.open()

    contentItem: Item {
        RowLayout {
            id: pickerRow
            anchors.centerIn: parent
            spacing: 8
            LayoutThumb { layout: liveStore.layoutById(liveStore.layoutId); active: true; implicitWidth: 28; implicitHeight: 16 }
            Text {
                text: liveStore.layoutName
                color: Theme.foreground
                font: picker.font
                elide: Text.ElideRight
                Layout.maximumWidth: 140
            }
            Icon { name: "chevron-down"; size: 14; color: Theme.mutedForeground }
        }
    }

    component LayoutCell: Rectangle {
        id: cell
        required property var modelData
        readonly property bool current: modelData.id === liveStore.layoutId
        objectName: "layout-" + modelData.id
        width: 86
        height: 66
        radius: Theme.radiusSm
        color: current ? Theme.alpha(Theme.primary, 0.16) : cellArea.containsMouse ? Theme.accent : "transparent"
        border.color: current ? Theme.alpha(Theme.primary, 0.6) : "transparent"

        MouseArea {
            id: cellArea
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: {
                popup.close()
                liveStore.setLayoutId(cell.modelData.id)
            }
        }
        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 6
            spacing: 4
            LayoutThumb {
                layout: cell.modelData
                active: cell.current
                Layout.preferredWidth: 56
                Layout.preferredHeight: 32
                Layout.alignment: Qt.AlignHCenter
            }
            Text {
                text: cell.modelData.name
                color: cell.current ? Theme.primary : Theme.foreground
                font.family: Theme.font
                font.pixelSize: Theme.textXs
                elide: Text.ElideRight
                horizontalAlignment: Text.AlignHCenter
                Layout.fillWidth: true
            }
        }
        // ✎ on the user's own layouts
        AppButton {
            visible: cell.modelData.custom && cellArea.containsMouse || hovered
            anchors.top: parent.top
            anchors.right: parent.right
            anchors.margins: 2
            variant: "secondary"; size: "icon"; iconName: "pencil"; implicitHeight: 22
            tip: "Edit this layout"
            onClicked: {
                popup.close()
                picker.editRequested(cell.modelData.id)
            }
        }
    }

    Popup {
        id: popup
        y: picker.height + 4
        width: 4 * 86 + 3 * 4 + 24
        padding: 12
        background: Rectangle {
            color: Theme.popover
            radius: Theme.radius
            border.color: Theme.border
        }

        contentItem: ColumnLayout {
            spacing: 8
            AppText { text: "READY-MADE"; variant: "small"; font.letterSpacing: 0.6 }
            Flow {
                Layout.fillWidth: true
                spacing: 4
                Repeater {
                    model: liveStore.layouts.filter(l => !l.custom)
                    delegate: LayoutCell {}
                }
            }
            AppText {
                visible: liveStore.layouts.some(l => l.custom)
                text: "MY LAYOUTS"
                variant: "small"
                font.letterSpacing: 0.6
                Layout.topMargin: 4
            }
            Flickable {
                visible: liveStore.layouts.some(l => l.custom)
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(myFlow.implicitHeight, 3 * 70)
                contentHeight: myFlow.implicitHeight
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: AppScrollBar {}
                Flow {
                    id: myFlow
                    width: parent.width
                    spacing: 4
                    Repeater {
                        model: liveStore.layouts.filter(l => l.custom)
                        delegate: LayoutCell {}
                    }
                }
            }
            Separator {}
            AppButton {
                objectName: "customLayoutsButton"
                Layout.fillWidth: true
                text: "Custom layouts…"
                iconName: "plus"
                variant: "ghost"
                size: "sm"
                enabled: liveStore.layouts.filter(l => l.custom).length < liveStore.maxCustomLayouts
                tip: enabled ? "Make your own layout: merge cells into bigger tiles"
                             : "You can keep at most " + liveStore.maxCustomLayouts + " layouts"
                onClicked: {
                    popup.close()
                    picker.editRequested("")
                }
            }
        }
    }
}
