import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"

// Pick cameras (paged, searchable, "Unplaced" by default) and put them on a location. The selection survives
// paging (at most 500 at a time). Store: Locations.placePicker (PlaceCamerasStore).
AppDialog {
    id: dialog

    property var node: ({})  // {id, name, path_label}
    property bool pending: false
    readonly property var picker: Locations.placePicker

    function openFor(n) {
        node = n
        pending = false
        search.text = ""
        picker.start(n.id)
        open()
    }

    width: Math.min(640, parent ? parent.width - 40 : 640)
    title: "Place cameras"
    description: "On " + (node.path_label ?? node.pathLabel ?? "") + ". A camera has one location: cameras placed elsewhere are moved."

    Connections {
        target: Locations
        function onFailed() { dialog.pending = false }  // the toast says why; try again
        function onSaved(id) {
            if (dialog.pending && id === dialog.node.id) {
                dialog.pending = false
                dialog.close()
            }
        }
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 8
        AppInput {
            id: search
            Layout.fillWidth: true
            iconName: "search"
            placeholderText: "Search name or #id"
            onTextChanged: dialog.picker.setSearch(text)
        }
        ToggleGroup {
            options: [{ value: "unplaced", label: "Unplaced" }, { value: "all", label: "All" }]
            value: dialog.picker.onlyUnplaced ? "unplaced" : "all"
            onPicked: v => dialog.picker.setOnlyUnplaced(v === "unplaced")
        }
    }

    Rectangle {
        Layout.fillWidth: true
        Layout.preferredHeight: 330
        radius: Theme.radiusSm
        color: "transparent"
        border.color: Theme.border
        clip: true

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 1
            spacing: 0
            // "select this page"
            Rectangle {
                visible: list.count > 0
                Layout.fillWidth: true
                implicitHeight: 34
                color: "transparent"
                Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.border }
                AppCheckBox {
                    anchors.verticalCenter: parent.verticalCenter
                    x: 12
                    checkable: false
                    checked: dialog.picker.pageAllSelected
                    text: "Select this page"
                    onClicked: dialog.picker.togglePage()
                }
            }
            ListView {
                id: list
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                model: dialog.picker.listModel
                ScrollBar.vertical: AppScrollBar {}
                delegate: Rectangle {
                    id: item
                    required property var model
                    readonly property bool here: model.location_node_id === dialog.node.id
                    width: list.width
                    height: 34
                    color: itemHover.hovered && !here ? Theme.alpha(Theme.accent, 0.6) : "transparent"
                    opacity: here ? 0.5 : 1
                    HoverHandler { id: itemHover }
                    MouseArea {
                        anchors.fill: parent
                        enabled: !item.here
                        cursorShape: Qt.PointingHandCursor
                        onClicked: dialog.picker.toggleSelected(item.model.id)
                    }
                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 12
                        anchors.rightMargin: 12
                        spacing: 10
                        AppCheckBox {
                            checkable: false
                            enabled: !item.here
                            checked: item.here || item.model.selected
                            onClicked: dialog.picker.toggleSelected(item.model.id)
                        }
                        StatusDot { status: item.model.status }
                        AppText { text: item.model.name; Layout.fillWidth: true }
                        AppText {
                            text: item.here ? "already here" : item.model.location_path ?? ""
                            variant: "small"
                            Layout.maximumWidth: 220
                        }
                    }
                }
                AppText {
                    visible: !dialog.picker.loading && list.count === 0
                    width: list.width - 24
                    x: 12
                    y: 12
                    wrapMode: Text.WordWrap
                    elide: Text.ElideNone
                    variant: "muted"
                    text: dialog.picker.query !== "" ? "No cameras match."
                        : dialog.picker.onlyUnplaced ? "Every camera already has a location. Choose “All” to move cameras from other locations."
                        : "No cameras."
                }
            }
        }
    }

    Pager { Layout.fillWidth: true; store: dialog.picker }

    footer: [
        AppText {
            text: dialog.picker.selectedCount + " selected"
                  + (dialog.picker.selectedCount >= dialog.picker.maxPick ? " (max " + dialog.picker.maxPick + " at a time)" : "")
            variant: "small"
        },
        LinkText {
            visible: dialog.picker.selectedCount > 0
            text: "clear"
            onActivated: dialog.picker.clearSelection()
        },
        Item { Layout.fillWidth: true },
        AppButton { text: "Cancel"; variant: "outline"; onClicked: dialog.close() },
        AppButton {
            objectName: "placeCamerasConfirm"
            text: dialog.pending ? "Placing…" : "Place " + (dialog.picker.selectedCount || "") + " camera" + (dialog.picker.selectedCount === 1 ? "" : "s")
            enabled: dialog.picker.selectedCount > 0 && !dialog.pending
            onClicked: {
                dialog.pending = true
                Locations.placePickedCameras()
            }
        }
    ]
}
