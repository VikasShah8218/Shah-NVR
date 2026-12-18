import QtQuick
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"

// "Send to Video Analytics" (port of SendDialog in VaPanel.tsx): files (the main recording chosen), analytics,
// plate alerts, district, landmark, analyse again.
AppDialog {
    id: dialog
    objectName: "extVaDialog"

    property var files: []          // [{id, label, filename, chosen, sent, sentTone}]
    property var chosen: ({})       // file id -> true
    property var modes: ({ "anpr": true })
    property string backfill: "match"
    property bool rerun: false
    readonly property int chosenCount: Object.keys(chosen).filter(k => chosen[k]).length
    readonly property int modeCount: Object.keys(modes).filter(k => modes[k]).length
    readonly property bool anySent: files.some(f => f.sent !== "" && chosen[f.id])

    function openWith(choices) {
        files = choices.files || []
        const c = {}
        for (const f of files) if (f.chosen) c[f.id] = true
        chosen = c
        modes = { "anpr": true }
        backfill = "match"
        rerun = false
        districtField.text = choices.district || ""
        landmarkField.text = choices.landmark || ""
        open()
    }
    function flip(map, key) { const m = Object.assign({}, map); m[key] = !m[key]; return m }
    function send() {
        ExtVideoDetail.sendVa(Object.keys(chosen).filter(k => chosen[k]), Object.keys(modes).filter(k => modes[k]),
                              backfill, districtField.text, landmarkField.text, rerun)
        close()
    }

    width: 560
    title: "Send to Video Analytics"
    description: "VA downloads each chosen file once and reports its detections. The whole-meeting recording already "
        + "shows every participant: extra files are analysed again and can give duplicate alerts."

    AppText { text: "Files"; font.weight: Font.Medium }
    Repeater {
        model: dialog.files
        delegate: RowLayout {
            required property var modelData
            Layout.fillWidth: true
            spacing: 8
            AppCheckBox {
                checked: !!dialog.chosen[modelData.id]
                onToggled: dialog.chosen = dialog.flip(dialog.chosen, modelData.id)
            }
            ColumnLayout {
                spacing: 0
                Layout.fillWidth: true
                RowLayout {
                    spacing: 8
                    AppText { text: modelData.label; font.weight: Font.Medium; textFormat: Text.PlainText }
                    VaBadge { visible: modelData.sent !== ""; text: modelData.sent; tone: modelData.sentTone }
                }
                AppText { text: modelData.filename; variant: "small"; textFormat: Text.PlainText; Layout.fillWidth: true }
            }
        }
    }
    AppText { text: "Analytics"; font.weight: Font.Medium; Layout.topMargin: 6 }
    GridLayout {
        columns: 2; columnSpacing: 16; rowSpacing: 6; Layout.fillWidth: true
        Repeater {
            model: ExtVideoDetail.vaModes
            delegate: AppCheckBox {
                required property var modelData
                text: modelData.label
                checked: !!dialog.modes[modelData.value]
                onToggled: dialog.modes = dialog.flip(dialog.modes, modelData.value)
            }
        }
    }
    GridLayout {
        columns: 2; columnSpacing: 12; rowSpacing: 6; Layout.fillWidth: true; Layout.topMargin: 6
        AppText { text: "Plate alerts"; font.weight: Font.Medium }
        AppText { text: "District"; font.weight: Font.Medium }
        AppSelect {
            Layout.fillWidth: true
            options: ExtVideoDetail.vaBackfillOptions
            value: dialog.backfill
            onPicked: v => dialog.backfill = String(v)
        }
        AppInput { id: districtField; Layout.fillWidth: true; placeholderText: "Name or VA district id" }
    }
    AppText { text: "Landmark"; font.weight: Font.Medium }
    AppInput { id: landmarkField; Layout.fillWidth: true; placeholderText: "Where the video was taken" }
    Rectangle {
        visible: dialog.backfill === "blacklist"
        Layout.fillWidth: true
        implicitHeight: warn.implicitHeight + 16
        radius: Theme.radius
        color: Theme.alpha(Theme.warning, 0.1)
        border.color: Theme.alpha(Theme.warning, 0.4)
        AppText {
            id: warn
            anchors.fill: parent
            anchors.margins: 8
            text: "Every plate VA reads in these files is added to its live watchlist."
            variant: "small"
            wrapMode: Text.WordWrap
            elide: Text.ElideNone
        }
    }
    AppCheckBox {
        visible: dialog.anySent
        text: "Analyse again (a file already sent gets a new pass; otherwise its existing job is kept)"
        checked: dialog.rerun
        onToggled: dialog.rerun = checked
    }

    footer: [
        Item { Layout.fillWidth: true },
        AppButton { text: "Cancel"; variant: "outline"; onClicked: dialog.close() },
        AppButton {
            objectName: "extVaSubmit"
            text: "Send " + dialog.chosenCount + " file" + (dialog.chosenCount === 1 ? "" : "s")
            iconName: "scan-search"
            enabled: dialog.chosenCount > 0 && dialog.modeCount > 0
            onClicked: dialog.send()
        }
    ]
}
