import QtQuick
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"

// Settings -> Integrations (port of nvr_client/src/features/settings/IntegrationsTab.tsx): the outside services'
// server settings, added on top of central's .env with no restart. .env entries are locked; secrets only set / not set.
ColumnLayout {
    id: tab
    objectName: "integrationsTab"
    spacing: 16

    Component.onCompleted: { Integrations.setActive(true); Integrations.refresh() }
    Component.onDestruction: Integrations.setActive(false)

    function ask(title, description, label, destructive, run) {
        confirm.title = title
        confirm.description = description
        confirm.confirmLabel = label
        confirm.destructive = destructive
        confirm.run = run
        confirm.open()
    }

    LoadingState { visible: !Integrations.known && Integrations.error === "" }
    ErrorState { text: Integrations.error }

    // status
    Card {
        visible: Integrations.known
        Layout.fillWidth: true
        Layout.maximumWidth: 820
        padding: 24
        spacing: 12
        RowLayout {
            spacing: 8
            Icon { name: "shield-check"; size: 16; color: Theme.foreground }
            AppText { text: "Server integrations"; font.pixelSize: Theme.textLg; font.weight: Font.Medium }
        }
        AppText {
            text: "Saved on the server and used at once, no restart. Entries here are added to central's .env; the .env "
                + "values (with a lock) cannot be removed here. Secrets stay in .env."
            variant: "muted"
            wrapMode: Text.WordWrap
            elide: Text.ElideNone
            Layout.fillWidth: true
        }
        Notice {
            visible: Integrations.known && !Integrations.editEnabled
            text: "Read-only: " + Integrations.lockReason
            warn: true
        }
        Notice {
            visible: Integrations.viewOnly
            text: "You can view these settings. Changing them needs the permission \"Integrations manage\"."
        }
        Flow {
            Layout.fillWidth: true
            spacing: 6
            Repeater {
                model: Integrations.statusFlags
                delegate: Pill {
                    required property var modelData
                    text: modelData.text
                    icon: modelData.ok ? "check" : "circle-x"
                    tone: modelData.ok ? "success" : "muted"
                }
            }
        }
        AppText {
            visible: Integrations.lastChange !== ""
            text: Integrations.lastChange
            variant: "small"
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            elide: Text.ElideNone
            Layout.fillWidth: true
        }
    }

    // one card per service
    Repeater {
        model: Integrations.groups
        delegate: Card {
            id: groupCard
            required property var modelData
            Layout.fillWidth: true
            Layout.maximumWidth: 820
            padding: 24
            spacing: 18
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                ColumnLayout {
                    spacing: 2
                    Layout.fillWidth: true
                    AppText { text: groupCard.modelData.title; font.pixelSize: Theme.textLg; font.weight: Font.Medium }
                    AppText { text: groupCard.modelData.description; variant: "muted"; wrapMode: Text.WordWrap; elide: Text.ElideNone; Layout.fillWidth: true }
                }
                ColumnLayout {
                    visible: groupCard.modelData.test !== "" && Integrations.canManage
                    spacing: 4
                    readonly property var result: Integrations.tests[groupCard.modelData.test] || ({ state: "idle", text: "" })
                    AppButton {
                        objectName: "integrationsTest-" + groupCard.modelData.test
                        Layout.alignment: Qt.AlignRight
                        text: groupCard.modelData.test === "va" ? "Test login" : "Test connection"
                        iconName: parent.result.state === "testing" ? "loader-circle" : ""
                        size: "sm"
                        variant: "outline"
                        enabled: parent.result.state !== "testing"
                        onClicked: Integrations.test(groupCard.modelData.test)
                    }
                    AppText {
                        visible: parent.result.state === "ok" || parent.result.state === "fail"
                        Layout.alignment: Qt.AlignRight
                        Layout.maximumWidth: 260
                        text: (parent.result.state === "ok" ? "OK: " : "Failed: ") + parent.result.text
                        color: parent.result.state === "ok" ? Theme.success : Theme.danger
                        variant: "small"
                        textFormat: Text.PlainText
                        wrapMode: Text.WordWrap
                        elide: Text.ElideNone
                    }
                }
            }
            Repeater {
                model: groupCard.modelData.entries
                delegate: Loader {
                    required property var modelData
                    Layout.fillWidth: true
                    sourceComponent: modelData.kind === "switch" ? switchRow : modelData.kind === "list" ? listRow
                        : modelData.kind === "certs" ? certsRow : valueRow
                    onLoaded: item.e = modelData
                }
            }
        }
    }

    // ------------------------------------------------------------------ rows
    component Head: ColumnLayout {
        property var e: ({})
        spacing: 1
        Layout.fillWidth: true
        AppText { text: e.label || ""; font.weight: Font.Medium; textFormat: Text.PlainText }
        AppText { visible: (e.help || "") !== ""; text: e.help || ""; variant: "small"; textFormat: Text.PlainText; wrapMode: Text.WordWrap; elide: Text.ElideNone; Layout.fillWidth: true }
        RowLayout {
            visible: (e.reason || "") !== ""
            spacing: 4
            Layout.fillWidth: true
            Icon { name: "lock"; size: 12; color: Theme.mutedForeground }
            AppText { text: e.reason || ""; variant: "small"; textFormat: Text.PlainText; wrapMode: Text.WordWrap; elide: Text.ElideNone; Layout.fillWidth: true }
        }
    }

    component Pill: Rectangle {
        property string text: ""
        property string tone: "muted"
        property bool mono: false
        property string icon: ""
        readonly property color tc: Theme.toneColor(tone)
        implicitHeight: 22
        implicitWidth: pillRow.implicitWidth + 16
        radius: 11
        color: tone === "muted" ? Theme.muted : Theme.alpha(tc, 0.15)
        border.color: tone === "muted" ? Theme.border : Theme.alpha(tc, 0.35)
        default property alias extra: pillRow.data
        Row {
            id: pillRow
            anchors.centerIn: parent
            spacing: 4
            Icon {
                visible: parent.parent.icon !== ""
                name: parent.parent.icon || "check"
                size: 12
                color: parent.parent.tone === "muted" ? Theme.mutedForeground : parent.parent.tc
                anchors.verticalCenter: parent.verticalCenter
            }
            AppText {
                text: parent.parent.text
                textFormat: Text.PlainText
                color: parent.parent.tone === "muted" ? Theme.foreground : parent.parent.tc
                font.pixelSize: Theme.textXs
                font.family: parent.parent.mono ? "Consolas" : Theme.font
                anchors.verticalCenter: parent.verticalCenter
            }
        }
    }

    component Notice: Rectangle {
        property string text: ""
        property bool warn: false
        Layout.fillWidth: true
        implicitHeight: noticeText.implicitHeight + 16
        radius: Theme.radius
        color: warn ? Theme.alpha(Theme.warning, 0.1) : "transparent"
        border.color: warn ? Theme.alpha(Theme.warning, 0.4) : "transparent"
        Icon {
            id: noticeIcon
            x: 8; y: 9
            name: "lock"; size: 14
            color: parent.warn ? Theme.warning : Theme.mutedForeground
        }
        AppText {
            id: noticeText
            anchors.fill: parent
            anchors.margins: 8
            anchors.leftMargin: 28
            text: parent.text
            color: parent.warn ? Theme.warning : Theme.mutedForeground
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            elide: Text.ElideNone
        }
    }

    Component {
        id: switchRow
        RowLayout {
            property var e: ({})
            spacing: 10
            Head { e: parent.e }
            Pill { text: parent.e.state || ""; tone: parent.e.tone || "muted" }
            AppSwitch {
                checked: !!parent.e.on
                enabled: !!parent.e.canEdit
                onToggled: {
                    const key = parent.e.key, label = parent.e.label, help = parent.e.help
                    if (checked) { Integrations.setSwitch(key, true); return }
                    checked = true  // stays on until confirmed
                    tab.ask("Pause " + label + "?", help, "Pause", true, () => Integrations.setSwitch(key, false))
                }
            }
        }
    }

    Component {
        id: listRow
        ColumnLayout {
            id: listCol
            property var e: ({})
            spacing: 8
            Head { e: listCol.e }
            Flow {
                Layout.fillWidth: true
                spacing: 6
                Repeater {
                    model: listCol.e.envItems || []
                    delegate: Pill { required property string modelData; text: modelData; icon: "lock"; mono: true }
                }
                Repeater {
                    model: listCol.e.uiItems || []
                    delegate: Pill {
                        id: uiPill
                        required property string modelData
                        text: modelData
                        mono: true
                        tone: "info"
                        AppButton {
                            visible: !!listCol.e.canEdit
                            size: "icon"; variant: "ghost"; iconName: "x"
                            implicitWidth: 16; implicitHeight: 16
                            tip: "Remove " + uiPill.modelData
                            onClicked: tab.ask("Remove " + uiPill.modelData + "?",
                                "It stops being allowed at once. Entries from .env are not affected.", "Remove", true,
                                () => Integrations.removeItem(listCol.e.key, uiPill.modelData))
                        }
                    }
                }
                AppText {
                    visible: !(listCol.e.envItems || []).length && !(listCol.e.uiItems || []).length
                    text: "None"; variant: "muted"
                }
            }
            RowLayout {
                id: addRow
                visible: !!listCol.e.canEdit
                Layout.fillWidth: true
                AppInput {
                    id: draft
                    Layout.fillWidth: true
                    placeholderText: listCol.e.placeholder || ""
                    font.family: "Consolas"
                    onAccepted: addRow.add()
                }
                AppButton { text: "Add"; iconName: "plus"; variant: "outline"; enabled: draft.text.trim() !== ""; onClicked: addRow.add() }
                function add() {
                    const v = draft.text.trim(), key = listCol.e.key
                    if (!v) return
                    tab.ask("Allow " + v + "?", "It is added to \"" + listCol.e.label + "\" and used at once. The change is written to the audit log.",
                            "Allow", false, () => { Integrations.addItem(key, v); draft.text = "" })
                }
            }
        }
    }

    Component {
        id: certsRow
        ColumnLayout {
            id: certCol
            property var e: ({})
            spacing: 8
            Head { e: certCol.e }
            AppText {
                text: "A media node's own certificate file (in its .env) is still used too. Certificates here are added on top."
                variant: "small"; wrapMode: Text.WordWrap; elide: Text.ElideNone; Layout.fillWidth: true
            }
            Repeater {
                model: certCol.e.certRows || []
                delegate: CertRow {
                    required property var modelData
                    c: modelData
                    removable: !!certCol.e.canEdit
                    onRemoveClicked: tab.ask("Stop trusting this certificate?",
                        "Downloads from that ENS server fail until it has a trusted certificate again.", "Remove", true,
                        () => Integrations.removeCertificate(certCol.e.key, modelData.fingerprint))
                }
            }
            AppText { visible: !(certCol.e.certRows || []).length; text: "No certificate added here."; variant: "muted" }
            ColumnLayout {
                visible: !!certCol.e.canEdit
                Layout.fillWidth: true
                spacing: 8
                AppTextArea {
                    id: pem
                    Layout.fillWidth: true
                    Layout.preferredHeight: 90
                    font.family: "Consolas"
                    placeholderText: "-----BEGIN CERTIFICATE-----\n...\n-----END CERTIFICATE-----"
                    onTextChanged: Integrations.clearPreview()
                }
                Repeater {
                    model: Integrations.preview
                    delegate: Loader {
                        required property var modelData
                        Layout.fillWidth: true
                        sourceComponent: modelData.known ? knownText : previewRow
                        Component { id: knownText; AppText { text: "This certificate is already trusted."; variant: "small" } }
                        Component { id: previewRow; CertRow { c: modelData } }
                    }
                }
                RowLayout {
                    AppButton { text: "Check"; variant: "outline"; enabled: pem.text.trim() !== ""; onClicked: Integrations.checkCertificate(pem.text) }
                    AppButton {
                        text: "Trust"
                        enabled: Integrations.preview.some(c => !c.known)
                        onClicked: {
                            const key = certCol.e.key
                            tab.ask("Trust this certificate?",
                                "Every media node trusts it for ENS downloads within about 10 seconds. Only add a certificate you got from the ENS team.",
                                "Trust", false, () => { Integrations.trustCertificate(key); pem.text = "" })
                        }
                    }
                }
            }
        }
    }

    component CertRow: Rectangle {
        property var c: ({})
        property bool removable: false
        signal removeClicked()
        Layout.fillWidth: true
        implicitHeight: certInfo.implicitHeight + 16
        radius: Theme.radius
        color: "transparent"
        border.color: Theme.border
        RowLayout {
            anchors.fill: parent
            anchors.margins: 8
            anchors.leftMargin: 12
            ColumnLayout {
                id: certInfo
                spacing: 1
                Layout.fillWidth: true
                RowLayout {
                    spacing: 6
                    Layout.fillWidth: true
                    Icon { name: "key-round"; size: 14; color: Theme.foreground }
                    AppText { text: (c.subject || "") + (c.self_signed ? "  · self-signed" : ""); font.weight: Font.Medium; textFormat: Text.PlainText; Layout.fillWidth: true }
                }
                AppText { text: c.namesText || ""; variant: "small"; textFormat: Text.PlainText; Layout.fillWidth: true }
                RowLayout {
                    spacing: 4
                    Layout.fillWidth: true
                    Icon { visible: !!c.warn; name: "triangle-alert"; size: 12; color: Theme.warning }
                    AppText { text: c.validText || ""; variant: "small"; color: c.warn ? Theme.warning : Theme.mutedForeground; textFormat: Text.PlainText; Layout.fillWidth: true }
                }
            }
            AppButton { visible: parent.parent.removable; size: "icon"; variant: "ghost"; iconName: "x"; tip: "Stop trusting"; onClicked: parent.parent.removeClicked() }
        }
    }

    Component {
        id: valueRow
        ColumnLayout {
            id: valCol
            property var e: ({})
            spacing: 8
            onEChanged: if (field) field.text = e.uiText || ""
            RowLayout {
                Layout.fillWidth: true
                Head { e: valCol.e }
                ColumnLayout {
                    spacing: 0
                    Layout.alignment: Qt.AlignTop
                    AppText { text: "In use"; variant: "small"; Layout.alignment: Qt.AlignRight }
                    AppText { text: (valCol.e.effectiveText || "–") + "  (" + (valCol.e.sourceText || "") + ")"; textFormat: Text.PlainText; Layout.alignment: Qt.AlignRight; Layout.maximumWidth: 320 }
                }
            }
            RowLayout {
                visible: !!valCol.e.canEdit
                Layout.fillWidth: true
                AppSelect {
                    id: choice
                    visible: (valCol.e.choices || []).length > 0
                    implicitWidth: 200
                    options: valCol.e.choices || []
                    value: valCol.e.uiText || undefined
                    placeholder: "Choose"
                    onPicked: v => field.text = String(v)
                }
                AppInput {
                    id: field
                    visible: !choice.visible
                    Layout.fillWidth: true
                    Layout.maximumWidth: 380
                    font.family: "Consolas"
                    placeholderText: valCol.e.placeholder || ""
                    inputMethodHints: valCol.e.numeric ? Qt.ImhFormattedNumbersOnly : Qt.ImhNone
                    onAccepted: if (text !== (valCol.e.uiText || "")) Integrations.saveValue(valCol.e.key, text)
                }
                AppButton {
                    text: "Save"; variant: "outline"
                    enabled: field.text !== (valCol.e.uiText || "")
                    onClicked: Integrations.saveValue(valCol.e.key, field.text)
                }
                AppButton {
                    visible: (valCol.e.uiText || "") !== ""
                    text: "Clear"; variant: "ghost"
                    onClicked: { Integrations.clear(valCol.e.key); field.text = "" }
                }
                Item { Layout.fillWidth: true }
            }
        }
    }

    ConfirmDialog {
        id: confirm
        property var run: null
        onConfirmed: if (run) run()
    }
}
