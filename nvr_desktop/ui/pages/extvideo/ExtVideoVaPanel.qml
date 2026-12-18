import QtQuick
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"

// Video Analytics of one meeting (port of VaSection in nvr_client/src/features/extvideo/VaPanel.tsx):
// one VA job per sent file, state + detections, Retry (failed / stopped) and Stop (still running), Send to VA.
ColumnLayout {
    id: panel
    objectName: "extVaPanel"
    Layout.fillWidth: true
    spacing: 8

    RowLayout {
        Layout.fillWidth: true
        AppText { text: "Video Analytics"; font.weight: Font.DemiBold; Layout.fillWidth: true }
        AppButton {
            visible: ExtVideoDetail.canManage
            objectName: "extVaSend"
            text: "Send to VA"
            iconName: "scan-search"
            size: "sm"
            variant: "outline"
            enabled: ExtVideoDetail.vaEnabled && ExtVideoDetail.vaReadyCount > 0
            tip: !ExtVideoDetail.vaEnabled ? "Video Analytics is off (Settings → Integrations)"
                : ExtVideoDetail.vaReadyCount === 0 ? "No stored file yet" : ""
            onClicked: sendDialog.openWith(ExtVideoDetail.vaChoices())
        }
    }
    AppText {
        visible: ExtVideoDetail.vaKnown && ExtVideoDetail.vaJobs.length === 0
        text: ExtVideoDetail.vaEnabled ? "Not sent to Video Analytics yet."
            : "Video Analytics is off on this server (Settings → Integrations)."
        variant: "muted"
        textFormat: Text.PlainText
    }
    Rectangle {
        visible: ExtVideoDetail.vaJobs.length > 0
        Layout.fillWidth: true
        implicitHeight: jobList.implicitHeight
        radius: Theme.radiusLg
        color: "transparent"
        border.color: Theme.border
        clip: true
        ColumnLayout {
            id: jobList
            width: parent.width
            spacing: 0
            Repeater {
                model: ExtVideoDetail.vaJobs
                delegate: Rectangle {
                    id: jobRow
                    required property var modelData
                    Layout.fillWidth: true
                    implicitHeight: jobContent.implicitHeight + 18
                    color: "transparent"
                    RowLayout {
                        id: jobContent
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.verticalCenter: parent.verticalCenter
                        anchors.leftMargin: 12
                        anchors.rightMargin: 12
                        spacing: 10
                        ColumnLayout {
                            spacing: 2
                            Layout.fillWidth: true
                            RowLayout {
                                spacing: 8
                                VaBadge { text: jobRow.modelData.badge; tone: jobRow.modelData.tone; busy: jobRow.modelData.active; tip: jobRow.modelData.tip }
                                AppText { text: jobRow.modelData.name; textFormat: Text.PlainText; Layout.fillWidth: true }
                            }
                            AppText { text: jobRow.modelData.meta; variant: "small"; textFormat: Text.PlainText; Layout.fillWidth: true }
                            AppText {
                                visible: jobRow.modelData.errorText !== ""
                                text: jobRow.modelData.errorText
                                variant: "small"
                                color: Theme.danger
                                textFormat: Text.PlainText
                                wrapMode: Text.WordWrap
                                elide: Text.ElideNone
                                Layout.fillWidth: true
                            }
                        }
                        AppButton {
                            visible: ExtVideoDetail.canManage && jobRow.modelData.canRetry
                            text: "Retry"; iconName: "rotate-cw"; size: "sm"; variant: "outline"
                            onClicked: ExtVideoDetail.retryVa(jobRow.modelData.id)
                        }
                        AppButton {
                            visible: ExtVideoDetail.canManage && jobRow.modelData.canStop
                            text: "Stop"; iconName: "square"; size: "sm"; variant: "ghost"
                            tip: "Stop following (VA has no cancel)"
                            onClicked: ExtVideoDetail.stopVa(jobRow.modelData.id)
                        }
                    }
                    Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.alpha(Theme.border, 0.7) }
                }
            }
        }
    }

    ExtVideoVaDialog { id: sendDialog }
}
