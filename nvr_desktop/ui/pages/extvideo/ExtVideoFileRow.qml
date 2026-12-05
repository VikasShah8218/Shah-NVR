import QtQuick
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"

// One file of a meeting (port of FileRow in ExternalVideosPage.tsx): scope + state, name, size · length · node,
// error text; Play / Download (ready), Retry (failed, manage), Delete (manage).
Rectangle {
    id: row

    required property var file
    property bool manage: false
    property bool active: false
    property int downloadPct: -1   // -1 = not downloading to this PC
    signal playClicked()
    signal downloadClicked()
    signal retryClicked()
    signal deleteClicked()

    Layout.fillWidth: true
    implicitHeight: content.implicitHeight + 20
    color: active ? Theme.alpha(Theme.accent, 0.45) : "transparent"

    RowLayout {
        id: content
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        anchors.leftMargin: 12
        anchors.rightMargin: 12
        spacing: 10

        Icon {
            name: row.file.icon || "video"
            size: 16
            color: Theme.mutedForeground
            Layout.alignment: Qt.AlignTop
            Layout.topMargin: 2
        }
        ColumnLayout {
            spacing: 2
            Layout.fillWidth: true
            RowLayout {
                spacing: 8
                AppText { text: row.file.label; font.weight: Font.Medium }
                Rectangle {  // state pill (same tones as the web)
                    readonly property color tc: Theme.toneColor(row.file.tone)
                    implicitHeight: 20
                    implicitWidth: pill.implicitWidth + 14
                    radius: 10
                    color: row.file.tone === "muted" ? Theme.muted : Theme.alpha(tc, 0.15)
                    border.color: row.file.tone === "muted" ? Theme.border : Theme.alpha(tc, 0.35)
                    AppText {
                        id: pill
                        anchors.centerIn: parent
                        text: row.file.statusLabel
                        color: parent.tc
                        font.pixelSize: Theme.textXs
                        font.weight: Font.Medium
                    }
                }
            }
            AppText {
                text: row.file.original_filename || ""
                variant: "small"
                Layout.fillWidth: true
                AppToolTip { visible: nameHover.hovered && parent.truncated; text: parent.text }
                HoverHandler { id: nameHover }
            }
            AppText { text: row.file.meta; variant: "small"; Layout.fillWidth: true }
            AppText {
                visible: row.file.errorText !== ""
                text: row.file.errorText
                variant: "small"
                color: Theme.danger
                wrapMode: Text.WordWrap
                elide: Text.ElideNone
                Layout.fillWidth: true
            }
        }
        Row {
            spacing: 4
            Layout.alignment: Qt.AlignVCenter
            AppButton {
                visible: row.file.ready
                objectName: "extPlay"
                text: "Play"
                iconName: "play"
                size: "sm"
                variant: row.active ? "secondary" : "outline"
                onClicked: row.playClicked()
            }
            AppButton {
                visible: row.file.ready
                objectName: "extDownload"
                variant: "ghost"
                size: row.downloadPct >= 0 ? "sm" : "icon"
                iconName: row.downloadPct >= 0 ? "loader-circle" : "download"
                text: row.downloadPct >= 0 ? row.downloadPct + "%" : ""
                enabled: row.downloadPct < 0
                tip: row.downloadPct >= 0 ? "Downloading to this PC" : "Download to the Downloads folder"
                onClicked: row.downloadClicked()
            }
            AppButton {
                visible: row.manage && row.file.failed
                text: "Retry"
                iconName: "rotate-cw"
                size: "sm"
                variant: "outline"
                onClicked: row.retryClicked()
            }
            AppButton {
                visible: row.manage
                objectName: "extDeleteFile"
                variant: "ghost"
                size: "icon"
                iconName: "trash-2"
                tip: "Delete file"
                onClicked: row.deleteClicked()
            }
        }
    }
    Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.alpha(Theme.border, 0.7) }
}
