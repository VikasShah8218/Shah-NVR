import QtQuick
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"

// Add / edit a location (port of the web LocationFormDialog): name, code, lat / lon when the level has a point, and
// one control per field of the level (text / number / select). Validation: app/features/hierarchy/forms.py.
AppDialog {
    id: dialog

    property int nodeId: 0      // 0 = create
    property int parentId: 0    // create: 0 = top level
    property int depth: 0       // the level of the location being created / edited
    property var level: ({})
    property var attrs: ({})
    property var errors: []
    property bool pending: false
    property string context: ""

    function _start(levelDepth) {
        depth = levelDepth
        level = Locations.levelAt(levelDepth)
        errors = []
        pending = false
    }

    function openCreate(parent, levelDepth) {
        _start(levelDepth)
        nodeId = 0
        parentId = parent ? parent.id : 0
        context = parent ? "Inside " + (parent.pathLabel ?? parent.path_label) : "Top level"
        nameField.text = ""
        codeField.text = ""
        latField.text = ""
        lonField.text = ""
        attrs = ({})
        open()
        nameField.forceActiveFocus()
    }

    function openEdit(node) {
        _start(node.depth)
        nodeId = node.id
        parentId = node.parent_id || 0
        context = node.path_label ?? node.pathLabel ?? ""
        nameField.text = node.name
        codeField.text = node.code || ""
        latField.text = node.lat !== null && node.lat !== undefined ? String(node.lat) : ""
        lonField.text = node.lon !== null && node.lon !== undefined ? String(node.lon) : ""
        const a = {}
        for (const k in (node.attrs || {}))
            a[k] = String(node.attrs[k])
        attrs = a
        open()
        nameField.forceActiveFocus()
    }

    function form() {
        return { name: nameField.text, code: codeField.text, lat: latField.text, lon: lonField.text, attrs: attrs }
    }

    function setAttr(key, value) {
        const a = Object.assign({}, attrs)
        a[key] = value
        attrs = a
    }

    function submit() {
        if (pending)
            return
        errors = Locations.validateLocation(depth, form())
        if (errors.length)
            return
        pending = true
        if (nodeId > 0)
            Locations.updateLocation(nodeId, depth, form())
        else
            Locations.createLocation(parentId, depth, form())
    }

    readonly property string levelName: (level && level.name) ? level.name.toLowerCase() : "location"
    title: (nodeId > 0 ? "Edit " : "New ") + levelName
    description: context

    Connections {
        target: Locations
        function onFailed() { dialog.pending = false }
        function onSaved(id) {
            if (!dialog.pending)
                return
            dialog.pending = false
            dialog.close()
            Locations.select(id)
        }
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 10
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 5
            AppText { text: "Name"; font.weight: Font.Medium }
            AppInput {
                id: nameField
                objectName: "locationNameField"
                Layout.fillWidth: true
                maximumLength: 128
                onAccepted: dialog.submit()
            }
        }
        ColumnLayout {
            Layout.preferredWidth: 130
            spacing: 5
            AppText { text: "Code (optional)"; font.weight: Font.Medium }
            AppInput {
                id: codeField
                objectName: "locationCodeField"
                Layout.fillWidth: true
                maximumLength: 64
                placeholderText: "e.g. AN"
                onAccepted: dialog.submit()
            }
        }
    }

    RowLayout {
        visible: !!dialog.level && !!dialog.level.has_geo
        Layout.fillWidth: true
        spacing: 10
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 5
            AppText { text: "Latitude"; font.weight: Font.Medium }
            AppInput { id: latField; objectName: "locationLatField"; Layout.fillWidth: true; placeholderText: "34.0191716" }
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 5
            AppText { text: "Longitude"; font.weight: Font.Medium }
            AppInput { id: lonField; objectName: "locationLonField"; Layout.fillWidth: true; placeholderText: "75.3186801" }
        }
    }

    Repeater {
        model: dialog.level && dialog.level.fields ? dialog.level.fields : []
        ColumnLayout {
            id: fieldBox
            required property var modelData
            Layout.fillWidth: true
            spacing: 5
            AppText { text: fieldBox.modelData.label + (fieldBox.modelData.required ? " *" : ""); font.weight: Font.Medium }
            AppSelect {
                visible: fieldBox.modelData.type === "select"
                Layout.fillWidth: true
                options: [{ value: "", label: "—" }].concat((fieldBox.modelData.options || []).map(o => ({ value: o, label: o })))
                value: dialog.attrs[fieldBox.modelData.key] || ""
                onPicked: v => dialog.setAttr(fieldBox.modelData.key, v)
            }
            AppInput {
                visible: fieldBox.modelData.type !== "select"
                Layout.fillWidth: true
                text: dialog.attrs[fieldBox.modelData.key] || ""
                onTextEdited: dialog.setAttr(fieldBox.modelData.key, text)
            }
        }
    }

    Repeater {
        model: dialog.errors
        AppText {
            required property var modelData
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            elide: Text.ElideNone
            color: Theme.danger
            text: modelData
        }
    }

    footer: [
        Item { Layout.fillWidth: true },
        AppButton { text: "Cancel"; variant: "outline"; onClicked: dialog.close() },
        AppButton {
            objectName: "locationSaveButton"
            text: dialog.pending ? "Saving…" : dialog.nodeId > 0 ? "Save" : "Create"
            enabled: nameField.text.trim() !== "" && !dialog.pending
            onClicked: dialog.submit()
        }
    ]
}
