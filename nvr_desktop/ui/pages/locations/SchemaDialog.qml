import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"

// The levels of the location hierarchy (port of the web SchemaDialog): start from a template, upload a YAML / JSON
// file or edit the text, Check (dry run: changes and errors), Save. The file is read in Python (Locations.readFile).
AppDialog {
    id: dialog

    function openDialog() {
        Locations.loadTemplates()
        Locations.clearPlan()
        editor.text = Locations.schemaText()
        open()
    }

    function edit(text) {
        editor.text = text
        Locations.clearPlan()
    }

    readonly property var plan: Locations.plan
    readonly property bool hasPlan: !!plan && plan.applied === false && plan.levels !== undefined

    title: "Location hierarchy"
    description: "The levels of this site, top down, e.g. Region › District › Landmark › Pole or Building › Floor › Room. "
                 + "Start from a template, upload a YAML / JSON file, or edit below."
    width: Math.min(680, parent ? parent.width - 40 : 680)

    Connections {
        target: Locations
        function onSchemaSaved() { dialog.close() }
    }

    FileDialog {
        id: fileDialog
        title: "Open a schema file"
        nameFilters: ["Schema files (*.yaml *.yml *.json *.txt)", "All files (*)"]
        onAccepted: {
            const text = Locations.readFile(selectedFile.toString())
            if (text !== "")
                dialog.edit(text)
        }
    }

    Flow {
        Layout.fillWidth: true
        spacing: 6
        AppText { text: "Template:"; variant: "muted"; height: 30; verticalAlignment: Text.AlignVCenter }
        Repeater {
            model: Locations.templates
            AppButton {
                required property var modelData
                text: modelData.name.split(" (")[0]
                tip: modelData.description || ""
                variant: "outline"
                size: "sm"
                onClicked: dialog.edit(modelData.text)
            }
        }
        AppButton {
            objectName: "schemaUploadButton"
            text: "Upload file"
            iconName: "upload"
            variant: "outline"
            size: "sm"
            onClicked: fileDialog.open()
        }
    }

    ScrollView {
        Layout.fillWidth: true
        Layout.preferredHeight: 240
        AppTextArea {
            id: editor
            objectName: "schemaEditor"
            font.family: "Consolas"
            font.pixelSize: 12
            wrapMode: TextEdit.NoWrap
            placeholderText: "levels:\n  - {key: building, name: Building}\n  - {key: floor, name: Floor}\n  - {key: room, name: Room, has_geo: true}"
            onTextChanged: if (dialog.hasPlan || Locations.planError !== "") Locations.clearPlan()
        }
    }

    AppText {
        Layout.fillWidth: true
        wrapMode: Text.WordWrap
        elide: Text.ElideNone
        variant: "small"
        text: "Each level: key (lowercase, also the CSV column), name, optional has_geo (its locations carry lat / lon) and "
              + "fields ({key, label, type: text | number | select, options, required})."
              + ((Locations.schema.nodes || 0) > 0
                 ? " A level that already has locations keeps its key and position; rename it, add fields or add levels below." : "")
    }

    AppText {
        visible: Locations.planError !== ""
        Layout.fillWidth: true
        wrapMode: Text.WordWrap
        elide: Text.ElideNone
        color: Theme.danger
        text: Locations.planError
    }

    Rectangle {
        visible: dialog.hasPlan
        Layout.fillWidth: true
        implicitHeight: planColumn.implicitHeight + 20
        radius: Theme.radiusSm
        color: "transparent"
        border.color: Theme.border
        ColumnLayout {
            id: planColumn
            anchors.fill: parent
            anchors.margins: 10
            spacing: 4
            AppText {
                objectName: "schemaPlanTitle"
                Layout.fillWidth: true
                font.weight: Font.Medium
                text: dialog.hasPlan ? "Check: " + (dialog.plan.levels || []).map(lv => lv.name).join(" › ") : ""
            }
            Repeater {
                model: dialog.hasPlan ? dialog.plan.errors : []
                AppText {
                    required property var modelData
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    elide: Text.ElideNone
                    color: Theme.danger
                    text: "⚠ " + modelData
                }
            }
            Repeater {
                model: dialog.hasPlan ? dialog.plan.changes : []
                AppText {
                    required property var modelData
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    elide: Text.ElideNone
                    variant: "muted"
                    text: "• " + modelData
                }
            }
            AppText {
                visible: dialog.hasPlan && dialog.plan.errors.length === 0 && dialog.plan.changes.length === 0
                text: "No changes."
                variant: "muted"
            }
        }
    }

    footer: [
        Item { Layout.fillWidth: true },
        AppButton { text: "Cancel"; variant: "outline"; onClicked: dialog.close() },
        AppButton {
            objectName: "schemaCheckButton"
            text: "Check"
            variant: "outline"
            enabled: editor.text.trim() !== "" && !Locations.busy
            onClicked: Locations.putSchema(editor.text, true)
        },
        AppButton {
            objectName: "schemaSaveButton"
            text: Locations.busy ? "Saving…" : "Save hierarchy"
            enabled: editor.text.trim() !== "" && !Locations.busy && !(dialog.hasPlan && dialog.plan.errors.length > 0)
            onClicked: Locations.putSchema(editor.text, false)
        }
    ]
}
