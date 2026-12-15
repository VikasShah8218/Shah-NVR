import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"

// One meeting (port of CollectionSheet in ExternalVideosPage.tsx): player, facts, files, participants, delete.
Sheet {
    id: sheet
    objectName: "extSheet"

    property bool largeOpen: false   // the large view shows the file: the panel player steps aside
    signal largeRequested(real position)

    width: Math.min(parent ? parent.width * 0.92 : 760, 760)
    title: ExtVideoDetail.title
    description: ExtVideoDetail.subtitle

    onClosed: ExtVideoDetail.close()

    function openMeeting(id) {
        ExtVideoDetail.open(id)
        open()
    }

    LoadingState { visible: ExtVideoDetail.loading && ExtVideoDetail.error === "" && !ExtVideoDetail.missing }
    ErrorState { text: ExtVideoDetail.missing ? "" : ExtVideoDetail.error }
    EmptyState {
        visible: ExtVideoDetail.missing
        iconName: "film"
        title: "Meeting not found"
        text: "It was deleted."
    }

    // player
    Loader {
        id: playerLoader
        Layout.fillWidth: true
        active: ExtVideoDetail.playingUrl !== "" && !sheet.largeOpen
        visible: active
        sourceComponent: ExtVideoPlayer {
            url: ExtVideoDetail.playingUrl
            seq: ExtVideoDetail.playingSeq
            startAt: ExtVideoDetail.resumeAt
            label: ExtVideoDetail.playingLabel
            onCloseRequested: ExtVideoDetail.stopPlaying()
            onLargeRequested: { ExtVideoDetail.setResume(position); sheet.largeRequested(position) }
            Component.onCompleted: forceActiveFocus()
        }
    }
    AppText {
        visible: playerLoader.active
        text: ExtVideoDetail.playingLabel
        variant: "small"
        Layout.fillWidth: true
    }

    // facts
    GridLayout {
        visible: ExtVideoDetail.facts.length > 0
        Layout.fillWidth: true
        columns: 2
        columnSpacing: 16
        rowSpacing: 6
        Repeater {
            model: ExtVideoDetail.facts
            delegate: AppText {
                required property var modelData
                required property int index
                text: modelData.label
                variant: "muted"
                Layout.row: index
                Layout.column: 0
                Layout.alignment: Qt.AlignTop
            }
        }
        Repeater {
            model: ExtVideoDetail.facts
            delegate: AppText {
                required property var modelData
                required property int index
                text: modelData.kind === "time" ? (modelData.value ? Fmt.dateTime(modelData.value) : "—") : modelData.value
                wrapMode: Text.WordWrap
                elide: Text.ElideNone
                Layout.row: index
                Layout.column: 1
                Layout.fillWidth: true
            }
        }
    }

    // files
    AppText { visible: ExtVideoDetail.detail.id !== undefined; text: "Files"; font.weight: Font.DemiBold }
    AppText {
        visible: ExtVideoDetail.detail.id !== undefined && ExtVideoDetail.fileCount === 0
        text: "No files."
        variant: "muted"
    }
    Rectangle {
        visible: ExtVideoDetail.fileCount > 0
        Layout.fillWidth: true
        implicitHeight: fileList.implicitHeight
        radius: Theme.radiusLg
        color: "transparent"
        border.color: Theme.border
        clip: true
        ColumnLayout {
            id: fileList
            width: parent.width
            spacing: 0
            Repeater {
                model: ExtVideoDetail.fileModel
                delegate: ExtVideoFileRow {
                    required property var model
                    file: model
                    manage: ExtVideoDetail.canManage
                    active: ExtVideoDetail.playingId === model.id
                    downloadPct: ExtVideoDetail.downloads[model.id] !== undefined ? ExtVideoDetail.downloads[model.id] : -1
                    onPlayClicked: ExtVideoDetail.play(model.id)
                    onDownloadClicked: ExtVideoDetail.download(model.id)
                    onRetryClicked: ExtVideoDetail.retry(model.id)
                    onDeleteClicked: { confirm.itemId = model.id; confirm.open() }
                }
            }
        }
    }
    RowLayout {
        visible: ExtVideoDetail.lastSaved !== ""
        Layout.fillWidth: true
        AppText { text: "Last saved: " + ExtVideoDetail.lastSaved; variant: "small"; Layout.fillWidth: true }
        AppButton {
            text: "Open folder"; iconName: "folder-open"; size: "sm"; variant: "ghost"
            onClicked: Utils.openFolderOf(ExtVideoDetail.lastSaved)
        }
    }

    // Video Analytics (ENS recordings -> VA)
    ExtVideoVaPanel { visible: ExtVideoDetail.detail.id !== undefined }

    // participants
    AppText {
        visible: ExtVideoDetail.participants.length > 0
        text: "Participants (" + ExtVideoDetail.participants.length + ")"
        font.weight: Font.DemiBold
    }
    ColumnLayout {
        visible: ExtVideoDetail.participants.length > 0
        Layout.fillWidth: true
        spacing: 0
        TableHeader {
            sidePadding: 8
            columns: [{ title: "Name", width: 0 }, { title: "Role", width: 110 }, { title: "Joined", width: 150 }, { title: "Left", width: 150 }]
        }
        Repeater {
            model: ExtVideoDetail.participants
            delegate: TableRow {
                required property var modelData
                sidePadding: 8
                verticalPadding: 6
                AppText { text: modelData.name; Layout.fillWidth: true }
                AppText { text: modelData.role; variant: "small"; Layout.preferredWidth: 110 }
                AppText { text: modelData.joined_at ? Fmt.dateTime(modelData.joined_at) : "—"; variant: "small"; Layout.preferredWidth: 150 }
                AppText { text: modelData.left_at ? Fmt.dateTime(modelData.left_at) : "—"; variant: "small"; Layout.preferredWidth: 150 }
            }
        }
    }

    footer: [
        Item { Layout.fillWidth: true },
        AppButton {
            visible: ExtVideoDetail.canManage && ExtVideoDetail.detail.id !== undefined
            objectName: "extDeleteMeeting"
            text: "Delete meeting"
            iconName: "trash-2"
            variant: "outline"
            onClicked: { confirm.itemId = ""; confirm.open() }
        }
    ]

    ConfirmDialog {
        id: confirm
        property string itemId: ""
        title: itemId === "" ? "Delete this meeting?" : "Delete this file?"
        description: itemId === ""
            ? "Every file of this meeting is removed from the storing node. ENS keeps no copy once it has handed them over."
            : "The file is removed from the storing node."
        confirmLabel: "Delete"
        destructive: true
        onConfirmed: itemId === "" ? ExtVideoDetail.removeAll() : ExtVideoDetail.remove(itemId)
    }
}
