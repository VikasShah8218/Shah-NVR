import QtQuick
import App
import "../../theme"
import "../../components"

// Shown while fast playback (above 4x) or scrubbing plays the keyframes-only playlist
// (docs/IFRAME_SCRUBBING_PLAN.md). Information only: the switch is automatic.
Rectangle {
    id: chip
    objectName: "keyframesChip"

    implicitHeight: 22
    implicitWidth: label.implicitWidth + 16
    radius: height / 2
    color: Theme.alpha(Theme.primary, 0.15)
    border.width: 1
    border.color: Theme.alpha(Theme.primary, 0.35)

    Text {
        id: label
        anchors.centerIn: parent
        text: "Keyframes"
        color: Theme.primary
        font.family: Theme.font
        font.pixelSize: Theme.textXs
        font.weight: Font.Medium
    }

    HoverHandler { id: hover }
    AppToolTip {
        visible: hover.hovered
        text: "Fast playback shows keyframes only, to save decoding and network"
    }
}
