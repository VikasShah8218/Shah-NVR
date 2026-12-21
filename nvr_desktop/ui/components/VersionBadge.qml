import QtQuick
import "../theme"

// Yellow / red pill when a node's version does not fit the server's (docs/V2_COMPAT_PLAN.md; port of
// VersionBadge.tsx). Hidden when it fits. The note (why) shows as a tooltip.
Rectangle {
    id: badge

    property string status: ""
    property string note: ""
    readonly property bool danger: status === "needed"
    readonly property string label: status === "needed" ? "Update needed"
                                  : status === "recommended" ? "Update recommended"
                                  : status === "unknown" ? "Old version" : ""
    readonly property color toneColor: danger ? Theme.danger : Theme.warning

    objectName: "versionBadge"
    visible: label !== ""
    implicitHeight: 22
    implicitWidth: text.implicitWidth + 16
    radius: height / 2
    color: Theme.alpha(toneColor, 0.15)
    border.width: 1
    border.color: Theme.alpha(toneColor, 0.35)

    Text {
        id: text
        anchors.centerIn: parent
        text: badge.label
        color: badge.toneColor
        font.family: Theme.font
        font.pixelSize: Theme.textXs
        font.weight: Font.Medium
    }
    HoverHandler { id: hover }
    AppToolTip { visible: hover.hovered && badge.note !== ""; text: badge.note }
}
