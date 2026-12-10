import QtQuick
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"

// Delete a location: cameras are never deleted, they move up to the parent location (D3). A location with
// locations below it needs "also delete the locations below".
AppDialog {
    id: dialog

    property var node: ({})
    property bool pending: false
    readonly property int below: node.child_nodes ?? node.childNodes ?? 0
    readonly property int cameras: node.cameras_total ?? node.camerasTotal ?? 0

    function openFor(n) {
        node = n
        subtreeSwitch.checked = false
        pending = false
        open()
    }

    title: "Delete " + ((node.level_name ?? node.levelName ?? "location") + "").toLowerCase() + " " + (node.name || "") + "?"
    description: node.path_label ?? node.pathLabel ?? ""

    Connections {
        target: Locations
        function onFailed() { dialog.pending = false }
        function onDeleted(_parentId) {
            if (dialog.pending) {
                dialog.pending = false
                dialog.close()
            }
        }
    }

    AppText {
        Layout.fillWidth: true
        wrapMode: Text.WordWrap
        elide: Text.ElideNone
        text: "Cameras are never deleted. The " + dialog.cameras + " camera" + (dialog.cameras === 1 ? "" : "s") + " here"
              + (dialog.below > 0 ? " and below" : "") + " move up to "
              + ((dialog.node.parent_id ?? dialog.node.parentId) ? "the parent location." : "no location.")
    }
    RowLayout {
        visible: dialog.below > 0
        Layout.fillWidth: true
        spacing: 10
        AppSwitch { id: subtreeSwitch; objectName: "deleteSubtreeSwitch" }
        AppText {
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            elide: Text.ElideNone
            text: "Also delete the " + dialog.below + " location" + (dialog.below === 1 ? "" : "s") + " below it (and theirs)"
        }
    }

    footer: [
        Item { Layout.fillWidth: true },
        AppButton { text: "Cancel"; variant: "outline"; onClicked: dialog.close() },
        AppButton {
            objectName: "deleteLocationButton"
            text: dialog.pending ? "Deleting…" : "Delete"
            variant: "destructive"
            enabled: !dialog.pending && (dialog.below === 0 || subtreeSwitch.checked)
            onClicked: {
                dialog.pending = true
                Locations.deleteLocation(dialog.node.id, (dialog.node.parent_id ?? dialog.node.parentId) || 0, subtreeSwitch.checked)
            }
        }
    ]
}
