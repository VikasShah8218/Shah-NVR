import QtQuick
import App
import "../../theme"
import "../../components"

// "VA Analysing · 3" pill in the web's VA tones; a spinner dot while the job is still going.
Rectangle {
    id: badge
    property string text: ""
    property string tone: "muted"
    property bool busy: false
    property string tip: ""
    readonly property color tc: Theme.toneColor(tone)

    implicitHeight: 20
    implicitWidth: row.implicitWidth + 14
    radius: 10
    color: tone === "muted" ? Theme.muted : Theme.alpha(tc, 0.15)
    border.color: tone === "muted" ? Theme.border : Theme.alpha(tc, 0.35)

    Row {
        id: row
        anchors.centerIn: parent
        spacing: 5
        Spinner { visible: badge.busy; size: 10; anchors.verticalCenter: parent.verticalCenter }
        AppText {
            text: badge.text
            textFormat: Text.PlainText
            color: badge.tone === "muted" ? Theme.mutedForeground : badge.tc
            font.pixelSize: Theme.textXs
            font.weight: Font.Medium
        }
    }
    HoverHandler { id: hover }
    AppToolTip { visible: hover.hovered && badge.tip !== ""; text: badge.tip }
}
