import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"

// Evidence export (port of nvr_client/src/features/exports/EvidenceExportDialog.tsx): several cameras x a long
// range, one ZIP of hour files + a manifest of SHA-256 hashes. No case management: one free-text reference.
AppDialog {
    id: dialog
    objectName: "evidenceDialog"
    property double startMs: 0
    property double endMs: 0
    property string mode: "original"
    property string quality: "balanced"
    readonly property string problem: startMs, endMs, Exports.dialogCameras, Exports.problem(startMs, endMs)

    title: "Evidence export"
    description: "Several cameras over hours or days, in one ZIP: one folder per camera, one file per hour, and a manifest "
        + "with each file's SHA-256 hash and the recording gaps. Original quality keeps the recording as it is."
    width: Math.min(640, parent ? parent.width - 40 : 640)

    function openWith(cameras) {
        Exports.startDialog(cameras)
        endMs = Date.now()
        startMs = endMs - 3600000
        startField.text = Qt.formatDateTime(new Date(startMs), "yyyy-MM-dd HH:mm")
        endField.text = Qt.formatDateTime(new Date(endMs), "yyyy-MM-dd HH:mm")
        mode = "original"
        quality = "balanced"
        referenceField.text = ""
        open()
    }
    function parseLocal(text) {
        const value = Date.fromLocaleString(Qt.locale(), text.trim(), "yyyy-MM-dd HH:mm")
        return value && !isNaN(value.getTime()) ? value.getTime() : 0
    }

    AppText { text: "Cameras (" + Exports.dialogCameras.length + "/" + Exports.maxCameras + ")"; font.weight: Font.Medium }
    Flow {
        Layout.fillWidth: true
        spacing: 6
        Repeater {
            model: Exports.dialogCameras
            delegate: Rectangle {
                required property var modelData
                implicitHeight: 28
                implicitWidth: chipRow.implicitWidth + 16
                radius: Theme.radiusSm
                color: Theme.alpha(Theme.muted, 0.4)
                border.color: Theme.border
                Row {
                    id: chipRow
                    anchors.centerIn: parent
                    spacing: 4
                    AppText { text: modelData.name; textFormat: Text.PlainText; anchors.verticalCenter: parent.verticalCenter }
                    AppButton { size: "icon"; variant: "ghost"; iconName: "x"; tip: "Remove"; implicitWidth: 22; implicitHeight: 22
                                onClicked: Exports.removeCamera(modelData.id) }
                }
            }
        }
        CameraPicker {
            visible: Exports.dialogCameras.length < Exports.maxCameras
            exclude: Exports.dialogCameras.map(c => c.id)
            implicitWidth: 230
            store: EncoderCameras
            label: "Add a camera…"
            onPicked: cameraId => {
                const option = EncoderCameras.byId(cameraId)
                Exports.addCamera(cameraId, option ? option.name : "")
            }
        }
    }

    GridLayout {
        columns: 2; columnSpacing: 12; rowSpacing: 6; Layout.fillWidth: true
        AppText { text: "From (yyyy-MM-dd HH:mm)"; font.weight: Font.Medium }
        AppText { text: "To"; font.weight: Font.Medium }
        AppInput { id: startField; objectName: "evidenceStart"; Layout.fillWidth: true
                   onTextEdited: { dialog.startMs = dialog.parseLocal(text); Exports.invalidate() } }
        AppInput { id: endField; objectName: "evidenceEnd"; Layout.fillWidth: true
                   onTextEdited: { dialog.endMs = dialog.parseLocal(text); Exports.invalidate() } }
        AppText { text: "Quality"; font.weight: Font.Medium }
        AppText { text: dialog.mode === "compressed" ? "Compression" : ""; font.weight: Font.Medium }
        AppSelect { Layout.fillWidth: true; options: Exports.modes; value: dialog.mode
                    onPicked: v => { dialog.mode = v; Exports.invalidate() } }
        AppSelect { Layout.fillWidth: true; visible: dialog.mode === "compressed"; options: Exports.qualities
                    value: dialog.quality; onPicked: v => dialog.quality = v }
    }
    AppText { text: "Reference (optional)"; font.weight: Font.Medium }
    AppInput { id: referenceField; objectName: "evidenceReference"; Layout.fillWidth: true; maximumLength: 200
               placeholderText: "e.g. SIA-K FIR 02/2026, letter 7240-43" }
    AppText { text: "Written into the package and the audit log."; variant: "small" }

    Rectangle {
        visible: Exports.estimateTotal !== ""
        Layout.fillWidth: true
        implicitHeight: estCol.implicitHeight + 16
        radius: Theme.radiusLg
        color: "transparent"
        border.color: Theme.border
        ColumnLayout {
            id: estCol
            anchors.fill: parent
            anchors.margins: 8
            spacing: 4
            AppText { text: Exports.estimateTotal; font.weight: Font.Medium; Layout.fillWidth: true }
            Repeater {
                model: Exports.estimateRows
                delegate: RowLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    spacing: 10
                    AppText { text: modelData.name; textFormat: Text.PlainText; Layout.fillWidth: true }
                    AppText { text: modelData.text; variant: "small"; color: modelData.tone === "danger" ? Theme.danger : Theme.mutedForeground }
                    AppText { visible: modelData.gaps !== ""; text: modelData.gaps; variant: "small"; color: Theme.warning }
                }
            }
        }
    }
    AppText { visible: dialog.problem !== ""; text: dialog.problem; variant: "small"; color: Theme.danger }

    footer: [
        Item { Layout.fillWidth: true },
        AppButton { text: "Cancel"; variant: "outline"; onClicked: dialog.close() },
        AppButton {
            objectName: "evidenceCheck"
            text: "Check coverage"; iconName: "search"; variant: "outline"
            enabled: dialog.problem === "" && !Exports.busy
            onClicked: Exports.estimate(dialog.startMs, dialog.endMs, dialog.mode, dialog.quality, referenceField.text)
        },
        AppButton {
            objectName: "evidenceCreate"
            text: "Queue export"
            enabled: dialog.problem === "" && !Exports.busy
            onClicked: {
                Exports.create(dialog.startMs, dialog.endMs, dialog.mode, dialog.quality, referenceField.text)
                dialog.close()
            }
        }
    ]
}
