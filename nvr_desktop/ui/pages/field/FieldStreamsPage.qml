import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"
import "../extvideo"

// Field streams (port of nvr_client/src/features/field/FieldStreamsPage.tsx; docs/DESKTOP_PARITY_PLAN.md D4):
// phones, drones and body cams push a live broadcast, then the full clip; the report puts it on the GIS map and can
// send the clip to Video Analytics.
PageScroll {
    id: root
    objectName: "fieldPage"

    readonly property var columns: [
        { title: "Broadcast", width: 0 }, { title: "State", width: 170 }, { title: "Started", width: 160 },
        { title: "Live", width: 90 }, { title: "Clip", width: 90 }, { title: "GIS / VA", width: 190 }
    ]

    Component.onCompleted: { Field.setActive(true); Field.refreshAll() }
    Component.onDestruction: { Field.setActive(false); FieldDetail.close() }

    PageHeader {
        title: "Field streams"
        description: "Live video pushed in by phones, drones and body cams (Satark and other apps), the clips they upload, "
            + "and what was sent to the GIS map and Video Analytics."
        AppButton { text: "Refresh"; variant: "outline"; iconName: "refresh-cw"; onClicked: Field.refreshAll() }
    }

    Flow {
        Layout.fillWidth: true
        spacing: 8
        AppInput {
            objectName: "fieldSearch"
            width: 220
            iconName: "search"
            placeholderText: "Officer, device, name"
            text: Field.search
            onTextChanged: Field.setSearch(text)
        }
        AppSelect {
            objectName: "fieldState"
            implicitWidth: 210
            options: Field.states
            value: Field.state
            onPicked: v => Field.setState(v)
        }
    }

    // module off
    Rectangle {
        visible: Field.statusKnown && !Field.enabled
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
                objectName: "fieldOff"
                text: "Field streams are off. Set FIELD_ENABLED=true in the central server's .env (and EXTVIDEO_ENABLED=true "
                    + "for the clips), then give an API client the \"Push video\" right."
                wrapMode: Text.WordWrap
                elide: Text.ElideNone
                Layout.fillWidth: true
            }
        }
    }

    // status tiles
    GridLayout {
        visible: Field.cards.length > 0
        Layout.fillWidth: true
        columns: root.width > 1100 ? 4 : 2
        columnSpacing: 12
        rowSpacing: 12
        Repeater {
            model: Field.cards
            delegate: Rectangle {
                required property var modelData
                Layout.fillWidth: true
                implicitHeight: tileRow.implicitHeight + 24
                radius: Theme.radiusLg
                color: Theme.card
                border.color: Theme.border
                RowLayout {
                    id: tileRow
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 12
                    Icon { name: modelData.icon; size: 20; color: modelData.tone === "muted" ? Theme.mutedForeground : Theme.toneColor(modelData.tone) }
                    ColumnLayout {
                        spacing: 1
                        Layout.fillWidth: true
                        AppText { text: modelData.title; font.weight: Font.Medium; Layout.fillWidth: true }
                        AppText {
                            text: modelData.hint
                            variant: "small"
                            color: modelData.hintTone === "muted" ? Theme.mutedForeground : Theme.toneColor(modelData.hintTone)
                            Layout.fillWidth: true
                        }
                    }
                }
            }
        }
    }

    LoadingState { visible: Field.loading && Field.error === "" && Field.listModel.count === 0 }
    ErrorState { text: Field.error }
    EmptyState {
        objectName: "fieldEmpty"
        visible: !Field.loading && Field.error === "" && Field.total === 0
        iconName: "smartphone"
        title: Field.state === "open" ? "Nobody is broadcasting" : "No broadcasts"
        text: Field.state === "open" ? "When a phone starts a live broadcast it appears here and on the Live page."
                                     : "Nothing matches these filters."
    }

    Rectangle {
        visible: Field.listModel.count > 0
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
                model: Field.listModel
                delegate: TableRow {
                    required property var model
                    objectName: "fieldRow"
                    clickable: true
                    onClicked: sheet.openBroadcast(model.id)
                    ColumnLayout {
                        spacing: 1
                        Layout.fillWidth: true
                        AppText { text: model.title; font.weight: Font.Medium; textFormat: Text.PlainText; Layout.fillWidth: true }
                        AppText { text: model.sub; variant: "small"; textFormat: Text.PlainText; Layout.fillWidth: true }
                    }
                    ColumnLayout {
                        spacing: 2
                        Layout.preferredWidth: 170
                        StateTag { state: model.state; tone: model.stateTone }
                        AppText { visible: model.endReason !== ""; text: model.endReason; variant: "small"; Layout.fillWidth: true }
                    }
                    AppText { text: model.started; variant: "small"; Layout.preferredWidth: 160 }
                    AppText { text: model.live; variant: "small"; font.family: Theme.mono; Layout.preferredWidth: 90 }
                    AppText { text: model.clip; variant: "small"; Layout.preferredWidth: 90 }
                    Row {
                        spacing: 4
                        Layout.preferredWidth: 190
                        Pill { text: model.gis.text; tone: model.gis.tone }
                        Pill { text: model.va.text; tone: model.va.tone }
                    }
                }
            }
        }
    }

    Pager {
        Layout.fillWidth: true
        store: Field
        sizes: [25, 50, 100]
    }

    // ------------------------------------------------------------------ one broadcast
    Sheet {
        id: sheet
        objectName: "fieldSheet"
        width: Math.min(parent ? parent.width * 0.92 : 760, 760)
        title: FieldDetail.bTitle
        description: FieldDetail.bSubtitle
        onClosed: FieldDetail.close()

        function openBroadcast(id) {
            FieldDetail.openBroadcast(id)
            FieldDetail.refresh()
            open()
        }

        LoadingState { visible: FieldDetail.loading && FieldDetail.error === "" && !FieldDetail.gone }
        ErrorState { text: FieldDetail.gone ? "" : FieldDetail.error }
        EmptyState { visible: FieldDetail.gone; iconName: "smartphone"; title: "Broadcast not found"; text: "It was deleted." }

        RowLayout {
            visible: FieldDetail.known
            spacing: 8
            StateTag { state: FieldDetail.bState; tone: FieldDetail.bStateTone }
            Item { Layout.fillWidth: true }
        }

        // player (a clip)
        Loader {
            id: playerLoader
            Layout.fillWidth: true
            active: FieldDetail.playingUrl !== ""
            visible: active
            sourceComponent: ExtVideoPlayer {
                store: FieldDetail
                url: FieldDetail.playingUrl
                seq: FieldDetail.playingSeq
                startAt: FieldDetail.resumeAt
                label: FieldDetail.playingLabel
                onCloseRequested: FieldDetail.stopPlaying()
                onLargeRequested: FieldDetail.setResume(position)
                Component.onCompleted: forceActiveFocus()
            }
        }

        Flow {
            visible: FieldDetail.known && FieldDetail.cameraId > 0
            Layout.fillWidth: true
            spacing: 8
            AppButton {
                visible: FieldDetail.isOpen
                text: "Watch live"; iconName: "monitor-play"; size: "sm"; variant: "outline"
                onClicked: { sheet.close(); Router.go("camera", FieldDetail.cameraId) }
            }
            AppButton {
                objectName: "fieldRecording"
                text: "Recording"; iconName: "play"; size: "sm"; variant: "outline"
                onClicked: {
                    const camera = FieldDetail.cameraId, at = Date.parse(FieldDetail.recordingAt)
                    sheet.close()
                    Router.go("playback", 0, isNaN(at) ? { camera: camera } : { camera: camera, t: at })
                }
            }
        }

        Facts { visible: FieldDetail.known; rows: FieldDetail.bFacts }

        // report
        AppText {
            visible: FieldDetail.known && FieldDetail.reportRows.length === 0
            text: "No report yet (the officer sends it when the broadcast ends)."
            variant: "muted"
            wrapMode: Text.WordWrap; elide: Text.ElideNone; Layout.fillWidth: true
        }
        Heading { visible: FieldDetail.reportRows.length > 0; text: "Report" }
        Rectangle {
            visible: FieldDetail.reportRows.length > 0
            Layout.fillWidth: true
            implicitHeight: reportFacts.implicitHeight + 24
            radius: Theme.radiusLg
            color: "transparent"
            border.color: Theme.border
            Facts { id: reportFacts; anchors.fill: parent; anchors.margins: 12; rows: FieldDetail.reportRows }
        }

        // clips
        Heading { visible: FieldDetail.known; text: "Clips" }
        AppText { visible: FieldDetail.known && FieldDetail.clips.length === 0; text: "No clip uploaded yet."; variant: "muted" }
        Box {
            visible: FieldDetail.clips.length > 0
            Repeater {
                model: FieldDetail.clips
                delegate: Rectangle {
                    required property var modelData
                    required property int index
                    Layout.fillWidth: true
                    implicitHeight: clipRow.implicitHeight + 20
                    color: FieldDetail.playingId === modelData.id ? Theme.alpha(Theme.accent, 0.4) : "transparent"
                    Rectangle { visible: index > 0; width: parent.width; height: 1; color: Theme.border }
                    RowLayout {
                        id: clipRow
                        anchors.fill: parent
                        anchors.margins: 10
                        anchors.leftMargin: 12
                        spacing: 8
                        ColumnLayout {
                            spacing: 2
                            Layout.fillWidth: true
                            RowLayout {
                                spacing: 8
                                AppText { text: modelData.filename; font.weight: Font.Medium; textFormat: Text.PlainText; Layout.fillWidth: true }
                                Pill { text: modelData.statusLabel; tone: modelData.tone }
                            }
                            AppText { text: modelData.meta; variant: "small"; Layout.fillWidth: true }
                            AppText { visible: modelData.error !== ""; text: modelData.error; variant: "small"; color: Theme.danger; textFormat: Text.PlainText; wrapMode: Text.WordWrap; elide: Text.ElideNone; Layout.fillWidth: true }
                        }
                        AppButton {
                            visible: modelData.ready && FieldDetail.canPlay
                            objectName: "fieldClipPlay"
                            text: "Play"; iconName: "play"; size: "sm"; variant: "outline"
                            onClicked: FieldDetail.play(modelData.id)
                        }
                        AppButton {
                            visible: modelData.ready && FieldDetail.canPlay
                            size: "icon"; variant: "ghost"; tip: "Download to the Downloads folder"
                            iconName: FieldDetail.downloads[modelData.id] !== undefined ? "loader-circle" : "download"
                            enabled: FieldDetail.downloads[modelData.id] === undefined
                            onClicked: FieldDetail.download(modelData.id)
                        }
                        AppButton {
                            visible: modelData.ready && FieldDetail.canManageField
                            text: "Analyse"; iconName: "scan-search"; size: "sm"; variant: "outline"
                            onClicked: FieldDetail.analyse(modelData.id)
                        }
                    }
                }
            }
        }

        // hand-offs
        Heading { visible: FieldDetail.known; text: "Hand-offs" }
        AppText { visible: FieldDetail.known && FieldDetail.jobs.length === 0; text: "Nothing sent to GIS or Video Analytics."; variant: "muted" }
        Box {
            visible: FieldDetail.jobs.length > 0
            Repeater {
                model: FieldDetail.jobs
                delegate: Rectangle {
                    required property var modelData
                    required property int index
                    Layout.fillWidth: true
                    implicitHeight: jobRow.implicitHeight + 20
                    color: "transparent"
                    Rectangle { visible: index > 0; width: parent.width; height: 1; color: Theme.border }
                    RowLayout {
                        id: jobRow
                        anchors.fill: parent
                        anchors.margins: 10
                        anchors.leftMargin: 12
                        spacing: 8
                        ColumnLayout {
                            spacing: 2
                            Layout.fillWidth: true
                            RowLayout {
                                spacing: 8
                                AppText { text: modelData.name; font.weight: Font.Medium }
                                Pill { text: modelData.status; tone: modelData.tone }
                                AppText { visible: modelData.extra !== ""; text: modelData.extra; variant: "small"; textFormat: Text.PlainText; Layout.fillWidth: true }
                                Item { visible: modelData.extra === ""; Layout.fillWidth: true }
                            }
                            AppText { text: modelData.meta; variant: "small"; textFormat: Text.PlainText; Layout.fillWidth: true }
                            AppText { visible: modelData.error !== ""; text: modelData.error; variant: "small"; color: Theme.danger; textFormat: Text.PlainText; wrapMode: Text.WordWrap; elide: Text.ElideNone; Layout.fillWidth: true }
                        }
                        AppButton {
                            visible: FieldDetail.canManageField && modelData.canRetry
                            text: "Retry"; iconName: "rotate-cw"; size: "sm"; variant: "outline"
                            onClicked: FieldDetail.retryJob(modelData.id)
                        }
                        AppButton {
                            visible: FieldDetail.canManageField && modelData.canStop
                            text: "Stop"; iconName: "square"; size: "sm"; variant: "outline"
                            onClicked: FieldDetail.stopJob(modelData.id)
                        }
                    }
                }
            }
        }

        // connections
        Heading { visible: FieldDetail.sessions.length > 0; text: "Connections (" + FieldDetail.sessions.length + ")" }
        Box {
            visible: FieldDetail.sessions.length > 0
            Repeater {
                model: FieldDetail.sessions
                delegate: RowLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    Layout.margins: 8
                    Layout.leftMargin: 12
                    spacing: 8
                    Icon { name: modelData.open ? "radio" : "wifi-off"; size: 14; color: modelData.open ? Theme.success : Theme.mutedForeground }
                    AppText { text: modelData.text; Layout.fillWidth: true }
                    AppText { text: modelData.state; variant: "small"; textFormat: Text.PlainText }
                }
            }
        }

        // end / delete
        Separator { visible: FieldDetail.known && FieldDetail.canManageField; Layout.fillWidth: true }
        RowLayout {
            visible: FieldDetail.known && FieldDetail.canManageField
            Layout.fillWidth: true
            spacing: 8
            Item { Layout.fillWidth: true }
            AppButton {
                visible: FieldDetail.isOpen
                objectName: "fieldEnd"
                text: "End broadcast"; iconName: "circle-stop"; variant: "outline"
                onClicked: { confirm.what = "end"; confirm.open() }
            }
            AppButton {
                objectName: "fieldDelete"
                text: "Delete"; iconName: "trash-2"; variant: "outline"
                onClicked: { confirm.what = "delete"; confirm.open() }
            }
        }
    }

    ConfirmDialog {
        id: confirm
        property string what: ""
        title: what === "end" ? "End this broadcast?" : "Delete this broadcast?"
        description: what === "end"
            ? "The phone's stream is cut and a reconnect starts a new broadcast. The recording and any clip are kept."
            : "The mobile camera, its recordings and the uploaded clips are removed. GIS and Video Analytics keep what they already have."
        confirmLabel: what === "end" ? "End" : "Delete"
        destructive: what === "delete"
        onConfirmed: {
            if (what === "end") FieldDetail.endBroadcast()
            else { FieldDetail.deleteBroadcast(); sheet.close() }
        }
    }

    // ------------------------------------------------------------------ small parts
    component Pill: Rectangle {
        id: pill
        property string text: ""
        property string tone: "muted"
        readonly property color c: tone === "muted" ? Theme.mutedForeground : Theme.toneColor(tone)
        implicitHeight: 20
        implicitWidth: pillText.implicitWidth + 14
        radius: 10
        color: tone === "muted" ? Theme.alpha(Theme.muted, 0.6) : Theme.alpha(c, 0.15)
        border.color: tone === "muted" ? Theme.border : Theme.alpha(c, 0.35)
        AppText { id: pillText; anchors.centerIn: parent; text: pill.text; variant: "small"; color: pill.c; textFormat: Text.PlainText }
    }

    component StateTag: Pill {
        property string state: ""
        text: state
    }

    component Heading: AppText { font.weight: Font.DemiBold; Layout.topMargin: 4 }

    component Box: Rectangle {
        default property alias content: boxCol.data
        Layout.fillWidth: true
        implicitHeight: boxCol.implicitHeight
        radius: Theme.radiusLg
        color: "transparent"
        border.color: Theme.border
        clip: true
        ColumnLayout { id: boxCol; width: parent.width; spacing: 0 }
    }

    component Facts: GridLayout {
        id: facts
        property var rows: []
        Layout.fillWidth: true
        columns: 2
        columnSpacing: 16
        rowSpacing: 6
        Repeater {
            model: facts.rows
            delegate: AppText {
                required property var modelData
                required property int index
                text: modelData.label
                variant: "muted"
                Layout.row: index; Layout.column: 0; Layout.alignment: Qt.AlignTop
            }
        }
        Repeater {
            model: facts.rows
            delegate: AppText {
                required property var modelData
                required property int index
                text: modelData.value
                color: modelData.danger ? Theme.danger : Theme.foreground
                textFormat: Text.PlainText
                wrapMode: Text.WordWrap; elide: Text.ElideNone
                Layout.row: index; Layout.column: 1; Layout.fillWidth: true
            }
        }
    }
}
