import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"

// Saved views of the Live toolbar (docs/CUSTOM_GRID_PLAN.md Phase 1): a view = layout + the camera in each tile +
// the played group / location. Click = show it (the view itself never changes); "Update" writes the grid into the
// view last opened; Save view… / Rename… / Delete…
// A view can carry a camera tour (Phase 2): ▶ marks it, opening it starts the tour; "Save view" while a tour runs
// offers "Include the tour" (on by default).
AppButton {
    id: menu
    objectName: "liveViewsMenu"
    // the Live window this belongs to: the main one (Live) or a pop-out (Screens.storeFor(slot), Phase 3)
    property var liveStore: Live

    variant: "outline"
    size: "sm"
    iconName: "bookmark"
    // the view last opened (long names shortened: the toolbar has little room)
    text: liveStore.currentViewName === "" ? "Views"
          : liveStore.currentViewName.length > 22 ? liveStore.currentViewName.slice(0, 21) + "…" : liveStore.currentViewName
    tip: "Saved views: a layout with its cameras"
    onClicked: popup.opened ? popup.close() : popup.open()

    Popup {
        id: popup
        y: menu.height + 4
        width: 300
        padding: 6
        background: Rectangle {
            color: Theme.popover
            radius: Theme.radius
            border.color: Theme.border
        }

        contentItem: ColumnLayout {
            spacing: 2

            AppText {
                visible: liveStore.views.length === 0
                text: "No saved views yet. Arrange the grid, then save it as a view."
                variant: "muted"
                wrapMode: Text.WordWrap
                elide: Text.ElideNone
                Layout.fillWidth: true
                Layout.margins: 8
            }

            ListView {
                id: list
                visible: liveStore.views.length > 0
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(contentHeight, 10 * 40)
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                model: liveStore.views
                ScrollBar.vertical: AppScrollBar {}
                delegate: Rectangle {
                    id: row
                    required property var modelData
                    readonly property bool current: modelData.id === liveStore.currentViewId
                    objectName: "view-" + modelData.name
                    width: list.width
                    height: 40
                    radius: Theme.radiusSm
                    color: rowArea.containsMouse ? Theme.accent : "transparent"

                    MouseArea {
                        id: rowArea
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            popup.close()
                            liveStore.openView(row.modelData.id)
                        }
                    }
                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 8
                        anchors.rightMargin: 4
                        spacing: 8
                        Icon { name: row.current ? "check" : ""; size: 14; color: Theme.primary; Layout.preferredWidth: 14 }
                        Icon {
                            objectName: "viewTourMark"
                            visible: row.modelData.tour
                            name: "play"; size: 12; color: Theme.primary
                        }
                        LayoutThumb {
                            layout: liveStore.layoutById(row.modelData.layoutId) ?? liveStore.layoutById("4x4")
                            active: row.current
                            implicitWidth: 28
                            implicitHeight: 16
                        }
                        ColumnLayout {
                            spacing: 0
                            Layout.fillWidth: true
                            AppText { text: row.modelData.name; Layout.fillWidth: true }
                            AppText {
                                text: row.modelData.cameras + (row.modelData.cameras === 1 ? " camera" : " cameras")
                                      + (row.modelData.scopeName ? " · " + row.modelData.scopeName : "")
                                      + (row.modelData.tour ? " · tour every " + liveStore.formatSeconds(row.modelData.tourSeconds) : "")
                                variant: "small"
                                Layout.fillWidth: true
                            }
                        }
                        // a view in a pop-out window for another monitor (Phase 3; Settings → Extra Live windows)
                        AppButton {
                            objectName: "viewOpenInWindow"
                            visible: Screens.allowedWindows > 0 && (rowArea.containsMouse || hovered)
                            opacity: Screens.canPopOut ? 1 : 0.45  // stays hoverable so the tip says why
                            variant: "ghost"; size: "icon"; iconName: "external-link"; implicitHeight: 26
                            tip: Screens.canPopOut ? "Open in new window" : "All " + Screens.allowedWindows + " extra Live windows are open"
                            onClicked: {
                                popup.close()
                                const error = Screens.openView(row.modelData.id)
                                if (error)
                                    Toasts.error(error)
                            }
                        }
                        AppButton {
                            visible: rowArea.containsMouse || hovered
                            variant: "ghost"; size: "icon"; iconName: "pencil"; implicitHeight: 26
                            tip: "Rename"
                            onClicked: { popup.close(); nameDialog.openRename(row.modelData) }
                        }
                        AppButton {
                            visible: rowArea.containsMouse || hovered
                            variant: "ghost"; size: "icon"; iconName: "trash-2"; implicitHeight: 26
                            tip: "Delete"
                            onClicked: { popup.close(); deleteDialog.openFor(row.modelData) }
                        }
                    }
                }
            }

            Separator { Layout.topMargin: 4; Layout.bottomMargin: 4 }
            AppButton {
                objectName: "saveViewButton"
                Layout.fillWidth: true
                text: "Save view…"
                iconName: "bookmark-plus"
                variant: "ghost"
                size: "sm"
                enabled: liveStore.views.length < liveStore.maxViews
                tip: enabled ? "Save this layout and its cameras as a view" : "You can keep at most " + liveStore.maxViews + " views"
                onClicked: { popup.close(); nameDialog.openSave() }
            }
            AppButton {
                objectName: "updateViewButton"
                visible: liveStore.currentViewId !== ""
                Layout.fillWidth: true
                text: "Update \"" + liveStore.currentViewName + "\""
                iconName: "save"
                variant: "ghost"
                size: "sm"
                tip: "Save the grid as it is now into this view"
                onClicked: { popup.close(); liveStore.updateView(liveStore.currentViewId) }
            }
        }
    }

    // Save view… / Rename…
    AppDialog {
        id: nameDialog
        objectName: "viewNameDialog"
        property string viewId: ""  // "" = save a new view
        property string error: ""

        function openSave() {
            viewId = ""
            includeTour.checked = true
            error = ""
            nameField.text = ""
            open()
            nameField.forceActiveFocus()
        }
        function openRename(view) {
            viewId = view.id
            error = ""
            nameField.text = view.name
            open()
            nameField.forceActiveFocus()
        }
        function submit() {
            error = viewId === "" ? liveStore.saveView(nameField.text, liveStore.touring && includeTour.checked)
                                  : liveStore.renameView(viewId, nameField.text)
            if (error === "")
                close()
        }

        title: viewId === "" ? "Save view" : "Rename view"
        description: viewId === "" ? "Saves the layout, the camera in each tile and the played group or location." : ""

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 5
            AppText { text: "Name"; font.weight: Font.Medium }
            AppInput {
                id: nameField
                objectName: "viewNameField"
                Layout.fillWidth: true
                placeholderText: "e.g. Main gate"
                maximumLength: 40
                onAccepted: nameDialog.submit()
            }
            AppCheckBox {
                id: includeTour
                objectName: "viewIncludeTour"
                visible: nameDialog.viewId === "" && liveStore.touring
                text: "Include the tour (" + liveStore.tourLabel + ", every " + liveStore.formatSeconds(liveStore.tourSettings.seconds) + ")"
                checked: true
                Layout.topMargin: 4
            }
            AppText { visible: nameDialog.error !== ""; text: nameDialog.error; color: Theme.danger; Layout.fillWidth: true }
        }

        footer: [
            Item { Layout.fillWidth: true },
            AppButton { text: "Cancel"; variant: "outline"; onClicked: nameDialog.close() },
            AppButton {
                text: nameDialog.viewId === "" ? "Save" : "Rename"
                enabled: nameField.text.trim() !== ""
                onClicked: nameDialog.submit()
            }
        ]
    }

    ConfirmDialog {
        id: deleteDialog
        property var view: ({})
        function openFor(v) {
            view = v
            open()
        }
        title: "Delete view?"
        description: "\"" + (view.name ?? "") + "\" will be removed. The cameras and recordings are not touched."
        confirmLabel: "Delete"
        destructive: true
        onConfirmed: liveStore.deleteView(view.id)
    }
}
