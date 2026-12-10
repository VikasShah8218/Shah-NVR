import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window
import App
import "../../theme"
import "../../components"

// External videos (port of nvr_client/src/features/extvideo/ExternalVideosPage.tsx;
// docs/ESSI-Service-doc/32_EXTERNAL_VIDEO_DESKTOP_PLAN.md): files from other systems, kept apart from camera
// recordings. First source: ENS meeting recordings.
PageScroll {
    id: root

    readonly property var columns: [
        { title: "Meeting", width: 0 }, { title: "Source", width: 110 }, { title: "Started", width: 170 },
        { title: "Files", width: 130 }, { title: "Size", width: 90 }
    ]

    Component.onCompleted: { ExtVideos.setActive(true); ExtVideos.refreshAll() }
    Component.onDestruction: { ExtVideos.setActive(false); ExtVideoDetail.close() }

    PageHeader {
        title: "External videos"
        description: "Video files from other systems, kept apart from camera recordings. ENS sends its meeting recordings here."
        AppButton { text: "Refresh"; variant: "outline"; iconName: "refresh-cw"; onClicked: ExtVideos.refreshAll() }
    }

    Flow {
        Layout.fillWidth: true
        spacing: 8
        AppInput {
            objectName: "extSearch"
            width: 220
            iconName: "search"
            placeholderText: "Title or room"
            text: ExtVideos.search
            onTextChanged: ExtVideos.setSearch(text)
        }
        AppSelect {
            objectName: "extSource"
            implicitWidth: 180
            options: ExtVideos.sources
            value: ExtVideos.source
            onPicked: v => ExtVideos.setSource(v)
        }
        AppSelect {
            objectName: "extState"
            implicitWidth: 170
            options: ExtVideos.states
            value: ExtVideos.state
            onPicked: v => ExtVideos.setState(v)
        }
    }

    // module off / missing
    Rectangle {
        visible: ExtVideos.missing || (ExtVideos.statusKnown && !ExtVideos.enabled)
        Layout.fillWidth: true
        implicitHeight: offText.implicitHeight + 24
        radius: Theme.radiusLg
        color: Theme.alpha(Theme.warning, 0.1)
        border.color: Theme.alpha(Theme.warning, 0.4)
        RowLayout {
            anchors.fill: parent
            anchors.margins: 12
            spacing: 8
            Icon { name: "triangle-alert"; size: 16; color: Theme.warning; Layout.alignment: Qt.AlignTop }
            AppText {
                id: offText
                objectName: "extOff"
                text: ExtVideos.missing
                    ? "This central server has no External Video Store (update the server)."
                    : "The External Video Store is off. Set EXTVIDEO_ENABLED=true (and the ENS key and origins) in the central "
                      + "server's .env, and EXTVIDEO_ENABLED=true on the storing media node."
                wrapMode: Text.WordWrap
                elide: Text.ElideNone
                Layout.fillWidth: true
            }
        }
    }

    // status tiles
    GridLayout {
        visible: ExtVideos.cards.length > 0
        Layout.fillWidth: true
        columns: root.width > 1100 ? 4 : 2
        columnSpacing: 12
        rowSpacing: 12
        Repeater {
            model: ExtVideos.cards
            delegate: KpiCard {
                required property var modelData
                Layout.fillWidth: true
                iconName: modelData.icon
                label: modelData.label
                value: modelData.value
                hint: modelData.hint
                tone: modelData.tone
                AppToolTip { visible: kpiHover.hovered; text: modelData.hint }
                HoverHandler { id: kpiHover }
            }
        }
    }

    LoadingState { visible: ExtVideos.loading && ExtVideos.error === "" && ExtVideos.listModel.count === 0 && !ExtVideos.missing }
    ErrorState { text: ExtVideos.missing ? "" : ExtVideos.error }
    EmptyState {
        objectName: "extEmpty"
        visible: !ExtVideos.loading && ExtVideos.error === "" && ExtVideos.total === 0 && !ExtVideos.missing
        iconName: "film"
        title: "No meetings yet"
        text: ExtVideos.enabled ? "When an ENS meeting ends, its recordings appear here within a minute."
                                : "The External Video Store is off on the central server."
    }

    Rectangle {
        visible: ExtVideos.listModel.count > 0
        Layout.fillWidth: true
        implicitHeight: table.implicitHeight
        radius: Theme.radiusLg
        color: Theme.card
        border.color: Theme.border
        clip: true

        ColumnLayout {
            id: table
            width: parent.width
            spacing: 0
            TableHeader { columns: root.columns }
            Repeater {
                model: ExtVideos.listModel
                delegate: TableRow {
                    required property var model
                    objectName: "extRow"
                    clickable: true
                    onClicked: sheet.openMeeting(model.id)
                    ColumnLayout {
                        spacing: 1
                        Layout.fillWidth: true
                        AppText { text: model.titleText; font.weight: Font.Medium; Layout.fillWidth: true }
                        AppText { text: model.subText; variant: "small"; Layout.fillWidth: true }
                    }
                    AppText { text: model.sourceLabel; variant: "small"; Layout.preferredWidth: 110 }
                    AppText { text: model.startedAt ? Fmt.dateTime(model.startedAt) : "—"; variant: "small"; Layout.preferredWidth: 170 }
                    Row {
                        spacing: 6
                        Layout.preferredWidth: 130
                        AppText { text: model.items_ready + "/" + model.items_total; font.family: Theme.mono; anchors.verticalCenter: parent.verticalCenter }
                        Spinner { visible: model.items_active > 0; size: 14; anchors.verticalCenter: parent.verticalCenter }
                        AppText {
                            visible: model.items_failed > 0
                            text: model.items_failed + " failed"
                            color: Theme.danger
                            variant: "small"
                            anchors.verticalCenter: parent.verticalCenter
                        }
                    }
                    AppText { text: Fmt.bytes(model.total_bytes); variant: "small"; horizontalAlignment: Text.AlignRight; Layout.preferredWidth: 90 }
                }
            }
        }
    }

    Pager {
        Layout.fillWidth: true
        store: ExtVideos
        sizes: [25, 50, 100]
    }

    ExtVideoSheet {
        id: sheet
        largeOpen: large.opened
        onLargeRequested: position => large.open()
    }

    // Large view: the file over the whole window; F11 = full screen. The panel player steps aside meanwhile.
    Popup {
        id: large
        objectName: "extLargeView"
        parent: Overlay.overlay
        x: 0; y: 0
        width: parent ? parent.width : 800
        height: parent ? parent.height : 600
        modal: true
        padding: 16
        closePolicy: Popup.CloseOnEscape
        property int visibilityBefore: Window.Windowed
        Overlay.modal: Rectangle { color: Qt.rgba(0, 0, 0, 0.75) }
        background: Rectangle { color: Theme.background }

        function toggleFullScreen() {
            const w = root.Window.window
            if (!w) return
            if (w.visibility === Window.FullScreen) {
                w.visibility = visibilityBefore === Window.FullScreen ? Window.Windowed : visibilityBefore
            } else {
                visibilityBefore = w.visibility
                w.showFullScreen()
            }
        }
        onClosed: {
            const w = root.Window.window
            if (w && w.visibility === Window.FullScreen)
                toggleFullScreen()
        }

        contentItem: ColumnLayout {
            spacing: 8
            RowLayout {
                Layout.fillWidth: true
                AppText { text: ExtVideoDetail.title + " · " + ExtVideoDetail.playingLabel; variant: "heading"; Layout.fillWidth: true }
                AppButton { text: "Full screen (F11)"; iconName: "maximize"; size: "sm"; variant: "ghost"; onClicked: large.toggleFullScreen() }
                AppButton { variant: "ghost"; size: "icon"; iconName: "x"; tip: "Close (Esc)"; onClicked: large.close() }
            }
            Loader {
                id: largeLoader
                Layout.fillWidth: true
                Layout.fillHeight: true
                active: large.opened && ExtVideoDetail.playingUrl !== ""
                sourceComponent: ExtVideoPlayer {
                    large: true
                    url: ExtVideoDetail.playingUrl
                    seq: ExtVideoDetail.playingSeq
                    startAt: ExtVideoDetail.resumeAt
                    label: ExtVideoDetail.playingLabel
                    onCloseRequested: { ExtVideoDetail.stopPlaying(); large.close() }
                    onLargeRequested: { ExtVideoDetail.setResume(position); large.close() }
                    Component.onCompleted: forceActiveFocus()
                    Component.onDestruction: ExtVideoDetail.setResume(position)
                }
            }
        }
        Shortcut { sequence: "F11"; enabled: large.opened; onActivated: large.toggleFullScreen() }
    }
}
