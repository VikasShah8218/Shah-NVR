import QtQuick
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"

// Settings -> License (port of nvr_client/src/features/license/LicenseTab.tsx, docs/LICENSING_PLAN.md L5):
// tier, days left, usage, features, and installing a key (applies at once, no restart).
ColumnLayout {
    id: tab
    objectName: "licenseTab"
    spacing: 16

    readonly property color toneColor: License.tone === "ok" ? Theme.success
        : License.tone === "warn" ? Theme.warning : Theme.danger

    Component.onCompleted: License.refresh()

    LoadingState { visible: !License.loaded && License.error === "" }
    ErrorState { text: License.loaded ? "" : License.error }

    Card {
        visible: License.loaded
        Layout.fillWidth: true
        Layout.maximumWidth: 820
        padding: 24
        spacing: 14

        RowLayout {
            Layout.fillWidth: true
            spacing: 12
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                AppText { text: "License"; font.pixelSize: Theme.textLg; font.weight: Font.Medium }
                AppText {
                    text: License.message
                    variant: "muted"
                    wrapMode: Text.WordWrap
                    elide: Text.ElideNone
                    Layout.fillWidth: true
                }
            }
            Rectangle {
                objectName: "licenseState"
                implicitWidth: stateLabel.implicitWidth + 18
                implicitHeight: 24
                radius: 12
                color: Theme.alpha(tab.toneColor, 0.12)
                border.color: Theme.alpha(tab.toneColor, 0.4)
                AppText { id: stateLabel; anchors.centerIn: parent; text: License.stateText; color: tab.toneColor; font.pixelSize: Theme.textXs; font.weight: Font.Medium }
            }
        }

        GridLayout {
            Layout.fillWidth: true
            columns: 2
            columnSpacing: 24
            rowSpacing: 12
            Fact { label: "Edition"; value: License.tier; objectName: "licenseTier" }
            Fact { label: "Valid until"; value: License.expiresText }
            ColumnLayout {
                spacing: 2
                Layout.fillWidth: true
                AppText { text: "This server's machine code"; variant: "muted" }
                RowLayout {
                    spacing: 6
                    AppText { text: License.machineCode; font.family: Theme.mono; font.weight: Font.Medium }
                    AppButton {
                        iconName: "copy"
                        variant: "ghost"
                        size: "sm"
                        onClicked: Utils.copy(License.machineCode, "Machine code copied")
                    }
                }
            }
            Fact { visible: License.hasKey; label: "Key"; value: License.keyText; mono: true }
        }

        GridLayout {
            Layout.fillWidth: true
            columns: 2
            columnSpacing: 24
            Usage { label: "Cameras"; text: License.camerasText; percent: License.camerasPercent }
            Usage { label: "Nodes"; text: License.nodesText; percent: License.nodesPercent }
        }
        AppText { text: "Recording and live view never stop because of the license."; variant: "small" }
    }

    Card {
        visible: License.loaded
        Layout.fillWidth: true
        Layout.maximumWidth: 820
        padding: 24
        spacing: 12

        AppText { text: "Features"; font.pixelSize: Theme.textLg; font.weight: Font.Medium }
        AppText {
            text: "Live view, recording, playback, clip export, cameras, users and schedules are always included."
            variant: "muted"
            wrapMode: Text.WordWrap
            elide: Text.ElideNone
            Layout.fillWidth: true
        }
        GridLayout {
            Layout.fillWidth: true
            columns: 2
            columnSpacing: 24
            rowSpacing: 8
            Repeater {
                model: License.features
                delegate: RowLayout {
                    required property var modelData
                    objectName: "feature-" + modelData.key
                    spacing: 8
                    Layout.fillWidth: true
                    Icon {
                        name: modelData.enabled ? "circle-check-big" : "circle-x"
                        color: modelData.enabled ? Theme.success : Theme.mutedForeground
                    }
                    AppText {
                        text: modelData.label
                        color: modelData.enabled ? Theme.foreground : Theme.mutedForeground
                        Layout.fillWidth: true
                    }
                }
            }
        }
    }

    Card {
        visible: License.loaded
        Layout.fillWidth: true
        Layout.maximumWidth: 820
        padding: 24
        spacing: 12

        AppText { text: "Install a license key"; font.pixelSize: Theme.textLg; font.weight: Font.Medium }
        AppText {
            visible: Auth.isAdmin
            text: "Paste the key you received. Upper or lower case, with or without dashes. It applies at once, no restart."
            variant: "muted"
            wrapMode: Text.WordWrap
            elide: Text.ElideNone
            Layout.fillWidth: true
        }
        AppText {
            visible: !Auth.isAdmin
            text: "Only an administrator can install a license key."
            variant: "muted"
        }
        AppTextArea {
            id: keyField
            objectName: "licenseKey"
            visible: Auth.isAdmin
            Layout.fillWidth: true
            Layout.preferredHeight: 96
            font.family: Theme.mono
            font.pixelSize: Theme.textXs
            placeholderText: "XXXXX-XXXXX-XXXXX-…"
            onTextChanged: License.clearKeyError()
        }
        AppText {
            objectName: "licenseError"
            visible: License.keyError !== ""
            text: License.keyError
            color: Theme.danger
            wrapMode: Text.WordWrap
            elide: Text.ElideNone
            Layout.fillWidth: true
        }
        RowLayout {
            visible: Auth.isAdmin
            spacing: 8
            AppButton {
                objectName: "licenseActivate"
                text: License.busy ? "Activating…" : "Activate"
                iconName: "key-round"
                enabled: keyField.text.trim() !== "" && !License.busy
                onClicked: License.activate(keyField.text)
            }
            AppButton {
                visible: License.hasKey
                text: "Remove key"
                variant: "outline"
                enabled: !License.busy
                onClicked: removeConfirm.open()
            }
        }
        Connections {
            target: License
            function onActivated() { keyField.text = "" }
        }
    }

    ConfirmDialog {
        id: removeConfirm
        title: "Remove the license key?"
        description: "The server goes back to the trial, or to restricted mode if the trial has ended. Recording and live view keep running."
        confirmLabel: "Remove"
        destructive: true
        onConfirmed: License.remove()
    }

    component Fact: ColumnLayout {
        property string label: ""
        property string value: ""
        property bool mono: false
        spacing: 2
        Layout.fillWidth: true
        AppText { text: label; variant: "muted" }
        AppText { text: value; font.weight: Font.Medium; font.family: mono ? Theme.mono : Theme.font; Layout.fillWidth: true }
    }

    component Usage: ColumnLayout {
        id: usage
        property string label: ""
        property string text: ""
        property int percent: 0
        spacing: 6
        Layout.fillWidth: true
        RowLayout {
            Layout.fillWidth: true
            AppText { text: usage.label; Layout.fillWidth: true }
            AppText { text: usage.text; variant: "muted"; objectName: "usage-" + usage.label.toLowerCase() }
        }
        UsageBar { percent: usage.percent; warnAt: 90; dangerAt: 100; Layout.fillWidth: true }
    }
}
