import QtQuick
import QtQuick.Dialogs
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"

// CSV import (port of the web ImportDialog): choose a file, Check (the whole import, rolled back, so the report is
// exact), then Import. kind: "nodes" (locations) or "placements" (camera locations).
AppDialog {
    id: dialog

    property string kind: "nodes"
    property string csv: ""
    property string fileName: ""
    readonly property var result: Locations.importResult
    readonly property bool hasResult: !!result && result.rows !== undefined

    function openFor(k) {
        kind = k
        csv = ""
        fileName = ""
        Locations.clearImport()
        open()
    }

    title: kind === "nodes" ? "Import locations" : "Import camera locations"
    description: kind === "nodes"
        ? "One column per level key (the name) plus optional <key>_code, then lat, lon and the deepest level's fields. "
          + "Missing locations are created; existing ones are matched by code, else by name."
        : "Columns: camera (id or exact name), then the level columns down to where the camera sits, optional lat, lon, "
          + "heading. Tip: export \"Camera locations\" first, fill it in, import it back."
    width: Math.min(600, parent ? parent.width - 40 : 600)

    FileDialog {
        id: fileDialog
        title: "Open a CSV file"
        nameFilters: ["CSV files (*.csv)", "All files (*)"]
        onAccepted: {
            const url = selectedFile.toString()
            const text = Locations.readFile(url)
            if (text === "")
                return
            dialog.csv = text
            const rows = text.split("\n").filter(l => l.trim() !== "").length - 1
            dialog.fileName = decodeURIComponent(url.split("/").pop()) + " · " + Math.max(0, rows) + " rows"
            Locations.clearImport()
        }
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 10
        AppButton {
            objectName: "importChooseButton"
            text: "Choose CSV"
            iconName: "upload"
            variant: "outline"
            onClicked: fileDialog.open()
        }
        AppText {
            objectName: "importFileName"
            Layout.fillWidth: true
            text: dialog.fileName !== "" ? dialog.fileName : "No file"
            variant: "muted"
        }
    }

    Rectangle {
        visible: dialog.hasResult
        Layout.fillWidth: true
        implicitHeight: resultColumn.implicitHeight + 20
        radius: Theme.radiusSm
        color: "transparent"
        border.color: Theme.border
        ColumnLayout {
            id: resultColumn
            anchors.fill: parent
            anchors.margins: 10
            spacing: 6
            AppText {
                objectName: "importResultText"
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                elide: Text.ElideNone
                font.weight: Font.Medium
                text: dialog.hasResult
                      ? (dialog.result.dry_run ? "Check (nothing saved yet): " : "Imported: ") + dialog.result.rows + " rows · "
                        + dialog.result.created + " new · " + dialog.result.updated + " changed · " + dialog.result.unchanged
                        + " unchanged" + (dialog.result.errors.length ? " · " + dialog.result.errors.length + " errors" : "")
                      : ""
            }
            ListView {
                visible: dialog.hasResult && dialog.result.errors.length > 0
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(160, contentHeight)
                clip: true
                model: dialog.hasResult ? dialog.result.errors : []
                delegate: AppText {
                    required property var modelData
                    width: ListView.view.width
                    font.family: "Consolas"
                    font.pixelSize: 11
                    color: Theme.danger
                    text: "row " + modelData.row + ": " + modelData.message
                }
            }
        }
    }

    footer: [
        Item { Layout.fillWidth: true },
        AppButton {
            text: dialog.hasResult && !dialog.result.dry_run ? "Close" : "Cancel"
            variant: "outline"
            onClicked: dialog.close()
        },
        AppButton {
            objectName: "importCheckButton"
            text: "Check"
            variant: "outline"
            enabled: dialog.csv !== "" && !Locations.importBusy
            onClicked: Locations.importCsv(dialog.kind, dialog.csv, true)
        },
        AppButton {
            objectName: "importRunButton"
            text: Locations.importBusy ? "Working…" : "Import"
            enabled: dialog.csv !== "" && !Locations.importBusy && dialog.hasResult && dialog.result.dry_run
            onClicked: Locations.importCsv(dialog.kind, dialog.csv, false)
        }
    ]
}
