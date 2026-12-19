import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"

// Exports (port of nvr_client/src/features/exports/ExportsPage.tsx; docs/EVIDENCE_EXPORT_PLAN.md E1): evidence
// exports of several cameras over hours or days, one ZIP each with a manifest of SHA-256 hashes.
PageScroll {
    id: root
    objectName: "exportsPage"

    readonly property var columns: [
        { title: "Reference", width: 0 }, { title: "State", width: 170 }, { title: "Period", width: 330 },
        { title: "Cameras", width: 80 }, { title: "Size", width: 100 }
    ]

    Component.onCompleted: {
        Exports.setActive(true)
        Exports.refresh()
        const p = Router.params ?? {}
        if (p.new)
            dialog.openWith(p.camera ? [{ id: p.camera, name: p.cameraName || "" }] : [])
    }
    Component.onDestruction: { Exports.setActive(false); Exports.close() }

    Connections {
        target: Exports
        function onCreated(id) { if (id) sheet.open() }
    }

    PageHeader {
        title: "Exports"
        description: "Several cameras over hours or days in one signed ZIP. Quick clips are on Playback."
        AppButton { text: "Refresh"; variant: "outline"; iconName: "refresh-cw"; onClicked: Exports.refresh() }
        AppButton { objectName: "verifyPackage"; text: "Verify a package…"; variant: "outline"; iconName: "shield-check"
                    onClicked: verifyPicker.open() }
        AppButton { objectName: "evidenceNew"; text: "Evidence export"; iconName: "plus"; onClicked: dialog.openWith([]) }
    }

    AppText {
        objectName: "keyFingerprint"
        visible: Exports.keyFingerprint !== ""
        Layout.fillWidth: true
        variant: "small"
        wrapMode: Text.WordWrap; elide: Text.ElideNone
        text: "Packages are signed by this NVR. Signing key fingerprint: " + Exports.keyFingerprint
            + " (give it to receivers so they can check packages with the verify_export tool in each ZIP)."
    }

    LoadingState { visible: Exports.loading && Exports.error === "" && Exports.listModel.count === 0 }
    ErrorState { text: Exports.error }
    EmptyState {
        visible: !Exports.loading && Exports.error === "" && Exports.total === 0
        iconName: "file-archive"
        title: "No evidence exports yet"
        text: "Choose cameras and a period; each camera gets a folder with one file per hour."
    }

    Rectangle {
        visible: Exports.listModel.count > 0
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
                model: Exports.listModel
                delegate: TableRow {
                    required property var model
                    objectName: "packageRow"
                    clickable: true
                    onClicked: { Exports.open(model.id); sheet.open() }
                    ColumnLayout {
                        spacing: 1
                        Layout.fillWidth: true
                        AppText { text: model.reference; font.weight: Font.Medium; textFormat: Text.PlainText; Layout.fillWidth: true }
                        AppText { text: model.who; variant: "small"; textFormat: Text.PlainText; Layout.fillWidth: true }
                    }
                    ColumnLayout {
                        spacing: 3
                        Layout.preferredWidth: 170
                        Pill { text: model.stateLabel; tone: model.stateTone }
                        UsageBar { visible: model.active; percent: model.percent; warnAt: 101; dangerAt: 101; Layout.preferredWidth: 110 }
                    }
                    AppText { text: model.period; variant: "small"; Layout.preferredWidth: 330 }
                    AppText { text: model.cameras; variant: "small"; Layout.preferredWidth: 80 }
                    AppText { text: model.size; variant: "small"; Layout.preferredWidth: 100 }
                }
            }
        }
    }

    Pager {
        Layout.fillWidth: true
        store: Exports
        sizes: [25, 50, 100]
    }

    EvidenceExportDialog { id: dialog }

    FileDialog {
        id: verifyPicker
        title: "Verify an evidence package (the ZIP, or manifest.json of an unpacked one)"
        nameFilters: ["Evidence packages (*.zip manifest.json)", "All files (*)"]
        onAccepted: { Exports.verifyPackage(selectedFile.toString()); verifyDialog.open() }
    }

    AppDialog {
        id: verifyDialog
        objectName: "verifyDialog"
        readonly property var r: Exports.verifyResult || ({})
        title: "Verify evidence package"
        description: r.path || ""
        width: Math.min(640, parent ? parent.width - 40 : 640)
        onClosed: Exports.clearVerify()

        ColumnLayout {
            visible: Exports.verifyPct >= 0
            Layout.fillWidth: true
            AppText { text: "Checking SHA-256 of every file… " + Exports.verifyPct + "%" }
            UsageBar { percent: Exports.verifyPct; warnAt: 101; dangerAt: 101; Layout.fillWidth: true }
        }
        ColumnLayout {
            visible: Exports.verifyPct < 0 && verifyDialog.r.title !== undefined
            Layout.fillWidth: true
            spacing: 8
            RowLayout {
                spacing: 8
                Icon { name: verifyDialog.r.valid ? "shield-check" : "shield-alert"; size: 22
                       color: verifyDialog.r.valid ? Theme.success : Theme.danger }
                AppText { objectName: "verifyTitle"; text: verifyDialog.r.title || ""; font.pixelSize: 20; font.weight: Font.DemiBold
                          color: verifyDialog.r.valid ? Theme.success : Theme.danger }
            }
            AppText { text: verifyDialog.r.note || ""; wrapMode: Text.WordWrap; elide: Text.ElideNone; Layout.fillWidth: true }
            GridLayout {
                columns: 2; columnSpacing: 16; rowSpacing: 4; Layout.fillWidth: true
                Repeater {
                    model: verifyDialog.r.facts || []
                    delegate: AppText { required property var modelData; required property int index
                                        text: modelData.label; variant: "muted"; Layout.row: index; Layout.column: 0 }
                }
                Repeater {
                    model: verifyDialog.r.facts || []
                    delegate: AppText { required property var modelData; required property int index
                                        text: modelData.value; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere
                                        elide: Text.ElideNone; Layout.row: index; Layout.column: 1; Layout.fillWidth: true }
                }
            }
            Repeater {
                model: verifyDialog.r.problems || []
                delegate: AppText { required property var modelData; text: "• " + modelData; color: Theme.danger
                                    textFormat: Text.PlainText; wrapMode: Text.WordWrap; elide: Text.ElideNone; Layout.fillWidth: true }
            }
        }
        footer: [
            Item { Layout.fillWidth: true },
            AppButton { text: "Close"; variant: "outline"; onClicked: verifyDialog.close() }
        ]
    }

    // ------------------------------------------------------------------ one package
    Sheet {
        id: sheet
        objectName: "packageSheet"
        width: Math.min(parent ? parent.width * 0.92 : 720, 720)
        title: Exports.known ? Exports.dTitle : "Evidence export"
        description: Exports.dSubtitle
        onClosed: Exports.close()

        LoadingState { visible: !Exports.known }
        RowLayout {
            visible: Exports.known
            spacing: 8
            Pill { text: Exports.dStateLabel; tone: Exports.dStateTone }
            Item { Layout.fillWidth: true }
        }
        ColumnLayout {
            visible: Exports.dActive
            Layout.fillWidth: true
            spacing: 4
            RowLayout {
                Layout.fillWidth: true
                AppText { text: Exports.dProgressText; variant: "small"; Layout.fillWidth: true }
                AppText { text: Math.round(Exports.dPercent) + "%"; variant: "small" }
            }
            UsageBar { percent: Exports.dPercent; warnAt: 101; dangerAt: 101; Layout.fillWidth: true }
        }
        Rectangle {
            visible: Exports.dState === "PARTIAL"
            Layout.fillWidth: true
            implicitHeight: partialText.implicitHeight + 24
            radius: Theme.radiusLg
            color: Theme.alpha(Theme.warning, 0.1)
            border.color: Theme.alpha(Theme.warning, 0.4)
            AppText {
                id: partialText
                anchors.fill: parent
                anchors.margins: 12
                text: "Some files could not be exported. Try them again, or build the ZIP from the rest (the missing files "
                    + "are listed in its manifest)."
                wrapMode: Text.WordWrap
                elide: Text.ElideNone
            }
        }
        AppText {
            visible: Exports.known && (Exports.detail.error_message || "") !== ""
            text: Exports.detail.error_message || ""
            color: Theme.danger
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap; elide: Text.ElideNone; Layout.fillWidth: true
        }
        Flow {
            visible: Exports.known
            Layout.fillWidth: true
            spacing: 8
            AppButton {
                objectName: "packageDownload"
                visible: Exports.dState === "READY"
                enabled: Exports.downloadPct < 0
                text: Exports.downloadPct >= 0 ? "Downloading " + Exports.downloadPct + "%" : "Download ZIP (" + Exports.dZipSize + ")"
                iconName: Exports.downloadPct >= 0 ? "loader-circle" : "download"
                onClicked: Exports.download()
            }
            AppButton {
                visible: Exports.dState === "PARTIAL" || Exports.dState === "FAILED"
                text: "Retry failed"; iconName: "rotate-cw"; variant: "outline"
                onClicked: Exports.packageAction("retry")
            }
            AppButton {
                visible: Exports.dState === "PARTIAL"
                text: "Build ZIP without them"; iconName: "check"; variant: "outline"
                onClicked: Exports.packageAction("accept")
            }
            AppButton {
                visible: Exports.dActive
                text: "Cancel"; iconName: "ban"; variant: "outline"
                onClicked: cancelConfirm.open()
            }
        }
        GridLayout {
            visible: Exports.known
            Layout.fillWidth: true
            columns: 2
            columnSpacing: 16
            rowSpacing: 6
            Repeater {
                model: Exports.dFacts
                delegate: AppText {
                    required property var modelData
                    required property int index
                    text: modelData.label; variant: "muted"
                    Layout.row: index; Layout.column: 0; Layout.alignment: Qt.AlignTop
                }
            }
            Repeater {
                model: Exports.dFacts
                delegate: AppText {
                    required property var modelData
                    required property int index
                    text: modelData.value
                    font.family: modelData.label === "ZIP SHA-256" ? Theme.mono : Theme.font
                    textFormat: Text.PlainText
                    wrapMode: Text.WrapAnywhere; elide: Text.ElideNone
                    Layout.row: index; Layout.column: 1; Layout.fillWidth: true
                }
            }
        }
        AppText { visible: Exports.known; text: "Cameras"; font.weight: Font.DemiBold }
        Rectangle {
            visible: Exports.dCameras.length > 0
            Layout.fillWidth: true
            implicitHeight: camCol.implicitHeight
            radius: Theme.radiusLg
            color: "transparent"
            border.color: Theme.border
            ColumnLayout {
                id: camCol
                width: parent.width
                spacing: 0
                Repeater {
                    model: Exports.dCameras
                    delegate: RowLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        Layout.margins: 8
                        Layout.leftMargin: 12
                        spacing: 10
                        AppText { text: modelData.name; font.weight: Font.Medium; textFormat: Text.PlainText; Layout.fillWidth: true }
                        AppText { text: modelData.files; variant: "small" }
                        AppText { visible: modelData.failed > 0; text: modelData.failed + " failed"; variant: "small"; color: Theme.danger }
                        AppText { visible: modelData.gaps !== ""; text: modelData.gaps; variant: "small"; color: Theme.warning }
                    }
                }
            }
        }
        AppText { visible: Exports.dFailed.length > 0; text: "Failed files"; font.weight: Font.DemiBold }
        Repeater {
            model: Exports.dFailed
            delegate: ColumnLayout {
                required property var modelData
                Layout.fillWidth: true
                spacing: 1
                AppText { text: modelData.path; font.family: Theme.mono; variant: "small"; textFormat: Text.PlainText }
                AppText { visible: modelData.error !== ""; text: modelData.error; variant: "small"; color: Theme.danger; textFormat: Text.PlainText; wrapMode: Text.WordWrap; elide: Text.ElideNone; Layout.fillWidth: true }
            }
        }
    }

    ConfirmDialog {
        id: cancelConfirm
        title: "Cancel this export?"
        description: "Files not yet exported are dropped. The recordings themselves are not touched."
        confirmLabel: "Cancel export"
        destructive: true
        onConfirmed: Exports.packageAction("cancel")
    }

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
}
