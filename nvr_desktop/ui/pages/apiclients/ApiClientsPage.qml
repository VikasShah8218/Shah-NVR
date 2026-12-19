import QtQuick
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"

// Port of nvr_client/src/features/apiclients/ApiClientsPage.tsx: outside applications (Preksha, Video Analytics...)
// that get live and recorded video through the external API. Each has its own key, cameras, protocols and events.
PageScroll {
    id: root
    objectName: "apiClientsPage"

    readonly property var d: ApiClients.draft
    readonly property bool formShown: ApiClients.selectedId !== 0

    Component.onCompleted: ApiClients.refresh()

    PageHeader {
        title: "API clients"
        description: "Outside applications (Preksha, Video Analytics…) that get live and recorded video through the external API. "
            + "Each one has its own key, cameras and protocols; the links it gets are signed and expire."
        AppButton { text: "Refresh"; variant: "outline"; iconName: "refresh-cw"; onClicked: ApiClients.refresh() }
        AppButton { objectName: "apiClientNew"; text: "New API client"; iconName: "plus"; onClicked: ApiClients.select(-1) }
    }

    LoadingState { visible: !ApiClients.known && ApiClients.error === "" }
    ErrorState { text: ApiClients.error }

    RowLayout {
        visible: ApiClients.known
        Layout.fillWidth: true
        spacing: 16

        // ---------------------------------------------------------------- the list
        Card {
            Layout.preferredWidth: 320
            Layout.alignment: Qt.AlignTop
            padding: 8
            spacing: 2
            AppText { visible: ApiClients.clients.length === 0; text: "No API clients yet."; variant: "muted"; Layout.margins: 8 }
            Repeater {
                model: ApiClients.clients
                delegate: Rectangle {
                    id: clientRow
                    required property var modelData
                    objectName: "apiClient-" + modelData.name
                    Layout.fillWidth: true
                    implicitHeight: rowCol.implicitHeight + 16
                    radius: Theme.radiusSm
                    opacity: modelData.enabled ? 1 : 0.6
                    color: ApiClients.selectedId === modelData.id ? Theme.accent
                        : rowArea.containsMouse ? Theme.alpha(Theme.accent, 0.6) : "transparent"
                    RowLayout {
                        anchors.fill: parent
                        anchors.margins: 8
                        spacing: 10
                        Icon { name: "key-round"; size: 16; color: Theme.mutedForeground; Layout.alignment: Qt.AlignTop }
                        ColumnLayout {
                            id: rowCol
                            spacing: 1
                            Layout.fillWidth: true
                            RowLayout {
                                spacing: 6
                                AppText { text: clientRow.modelData.name; font.weight: Font.Medium; textFormat: Text.PlainText; Layout.fillWidth: true }
                                StatusBadge { visible: !clientRow.modelData.enabled; status: "DISABLED" }
                            }
                            AppText { text: clientRow.modelData.what; variant: "small"; Layout.fillWidth: true }
                            AppText { text: clientRow.modelData.used; variant: "small"; textFormat: Text.PlainText; Layout.fillWidth: true }
                        }
                    }
                    MouseArea { id: rowArea; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: ApiClients.select(clientRow.modelData.id) }
                }
            }
        }

        // ---------------------------------------------------------------- the form
        ColumnLayout {
            Layout.fillWidth: true
            Layout.alignment: Qt.AlignTop
            spacing: 16

            EmptyState {
                visible: !root.formShown
                iconName: "key-round"
                title: "Choose an API client, or make a new one"
                text: "The outside team gets the base URL /api/ext/v1 and the key. Their server sends the key as the "
                    + "X-API-Key header; players only ever get signed links."
            }

            Card {
                visible: root.formShown
                objectName: "apiClientForm"
                Layout.fillWidth: true
                padding: 20
                spacing: 16

                RowLayout {
                    Layout.fillWidth: true
                    ColumnLayout {
                        spacing: 1
                        Layout.fillWidth: true
                        AppText { text: ApiClients.kicker.toUpperCase(); variant: "small"; textFormat: Text.PlainText }
                        AppText { text: ApiClients.title; font.pixelSize: Theme.textLg; font.weight: Font.DemiBold; textFormat: Text.PlainText; Layout.fillWidth: true }
                        AppText { visible: ApiClients.headerText !== ""; text: ApiClients.headerText; variant: "small"; textFormat: Text.PlainText }
                    }
                    AppButton { visible: !ApiClients.isNew; text: "Reset"; variant: "outline"; enabled: ApiClients.isDirty; onClicked: ApiClients.reset() }
                    AppButton {
                        objectName: "apiClientSave"
                        text: ApiClients.isNew ? "Create and show key" : "Save"
                        iconName: "save"
                        enabled: ApiClients.canSave
                        onClicked: ApiClients.save()
                    }
                }

                GridLayout {
                    columns: 2; columnSpacing: 16; rowSpacing: 6; Layout.fillWidth: true
                    AppText { text: "Name"; font.weight: Font.Medium }
                    AppText { text: "Key expires (optional)"; font.weight: Font.Medium }
                    AppInput { objectName: "apiClientName"; Layout.fillWidth: true; maximumLength: 64; placeholderText: "Preksha"; text: root.d.name || ""; onTextEdited: ApiClients.setValue("name", text) }
                    AppInput { Layout.fillWidth: true; placeholderText: "yyyy-MM-dd"; text: root.d.expires || ""; onTextEdited: ApiClients.setValue("expires", text) }
                    AppText { text: "Description"; font.weight: Font.Medium; Layout.columnSpan: 2 }
                    AppInput { Layout.fillWidth: true; Layout.columnSpan: 2; placeholderText: "Who runs it, contact, purpose"; text: root.d.description || ""; onTextEdited: ApiClients.setValue("description", text) }
                }

                SwitchBox {
                    title: "Enabled"
                    hint: "Off: the key stops at once and the nodes refuse every link already issued."
                    checked: !!root.d.enabled
                    onToggled: v => ApiClients.setValue("enabled", v)
                }

                // protocols
                AppText { text: "Protocols"; font.weight: Font.Medium }
                Flow {
                    Layout.fillWidth: true
                    spacing: 8
                    Repeater {
                        model: ApiClients.protocols
                        delegate: Chip {
                            required property var modelData
                            label: modelData.label
                            hint: modelData.hint
                            on: (root.d.protocols || []).indexOf(modelData.key) >= 0
                            onClicked: ApiClients.setProtocol(modelData.key, !on)
                        }
                    }
                }

                // what the app may do (+ Field Streams options)
                AppText { text: "What the app may do"; font.weight: Font.Medium }
                GridLayout {
                    columns: 2; columnSpacing: 8; rowSpacing: 8; Layout.fillWidth: true
                    SwitchBox {
                        title: "View cameras"; hint: "Live and recorded links (/api/ext/v1)."
                        checked: (root.d.capabilities || []).indexOf("view") >= 0
                        onToggled: v => ApiClients.setCapability("view", v)
                    }
                    SwitchBox {
                        title: "Push video (Field streams)"; hint: "Phones, drones, body cams: live broadcast + clips (/api/field/v1)."
                        checked: (root.d.capabilities || []).indexOf("publish") >= 0
                        onToggled: v => ApiClients.setCapability("publish", v)
                    }
                }
                Rectangle {
                    visible: (root.d.capabilities || []).indexOf("publish") >= 0
                    Layout.fillWidth: true
                    implicitHeight: fieldGrid.implicitHeight + 24
                    radius: Theme.radius
                    color: "transparent"
                    border.color: Theme.border
                    GridLayout {
                        id: fieldGrid
                        anchors.fill: parent
                        anchors.margins: 12
                        columns: 2; columnSpacing: 16; rowSpacing: 8
                        SwitchBox { framed: false; title: "Register on the GIS map"; hint: "When a report with a location arrives."; checked: !!(root.d.field || {}).gis; onToggled: v => ApiClients.setValue("field.gis", v) }
                        SwitchBox { framed: false; title: "Video Analytics allowed"; hint: "The app (or its report) may ask for analysis."; checked: !!(root.d.field || {}).va; onToggled: v => ApiClients.setValue("field.va", v) }
                        LabeledInput { label: "Source name"; hint: "Shown in camera names (\"Satark · Officer Rao\") and groups."; placeholder: "Satark"; value: (root.d.field || {}).source_label || ""; onEdited: v => ApiClients.setValue("field.source_label", v) }
                        LabeledInput { label: "Default analytics"; hint: "Used when a request names none (anpr, frs, …)."; placeholder: "anpr, frs"; value: (root.d.field || {}).va_modes || ""; onEdited: v => ApiClients.setValue("field.va_modes", v) }
                        LabeledInput { label: "Generated by (VA)"; placeholder: "SATARK"; value: (root.d.field || {}).generated_by || ""; onEdited: v => ApiClients.setValue("field.generated_by", v) }
                        LabeledInput { label: "Keep recordings / clips (days)"; placeholder: "30"; value: (root.d.field || {}).retention_days || ""; onEdited: v => ApiClients.setValue("field.retention_days", v) }
                    }
                }

                // real-time events (SSE)
                AppText { text: "Real-time events (SSE)"; font.weight: Font.Medium }
                GridLayout {
                    columns: 2; columnSpacing: 8; rowSpacing: 8; Layout.fillWidth: true
                    Repeater {
                        model: ApiClients.eventGroups
                        delegate: SwitchBox {
                            required property var modelData
                            title: modelData.label + (modelData.extra ? "  (extra)" : "")
                            hint: modelData.hint + "\n/api/ext/v1/sse/" + modelData.key
                            checked: (root.d.capabilities || []).indexOf(modelData.key) >= 0
                            onToggled: v => ApiClients.setCapability(modelData.key, v)
                        }
                    }
                }
                Rectangle {
                    visible: ApiClients.eventGroups.some(g => (root.d.capabilities || []).indexOf(g.key) >= 0)
                    Layout.fillWidth: true
                    implicitHeight: evGrid.implicitHeight + 24
                    radius: Theme.radius
                    color: "transparent"
                    border.color: Theme.border
                    GridLayout {
                        id: evGrid
                        anchors.fill: parent
                        anchors.margins: 12
                        columns: 2; columnSpacing: 16; rowSpacing: 8
                        LabeledInput { label: "Only these event types (optional)"; hint: "Empty = every type of the allowed groups."; placeholder: "tamper, video_loss, camera.offline"; value: (root.d.events || {}).types || ""; onEdited: v => ApiClients.setValue("events.types", v) }
                        LabeledInput { label: "Open links at once"; hint: "Empty = server default. All groups in one connection: /api/ext/v1/sse/all."; placeholder: "5"; value: (root.d.events || {}).max_connections || ""; onEdited: v => ApiClients.setValue("events.max_connections", v) }
                        AppText {
                            Layout.columnSpan: 2
                            Layout.fillWidth: true
                            text: "Only this client's cameras are sent. A client that reconnects with Last-Event-ID gets what it missed (24 h history)."
                            variant: "small"; wrapMode: Text.WordWrap; elide: Text.ElideNone
                        }
                    }
                }

                // cameras
                SwitchBox {
                    title: "All cameras"
                    hint: "Every camera, including ones added later. Otherwise only the groups, locations and cameras below."
                    checked: !!root.d.all_cameras
                    onToggled: v => ApiClients.setValue("all_cameras", v)
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    enabled: !root.d.all_cameras
                    opacity: enabled ? 1 : 0.5
                    Flow {
                        Layout.fillWidth: true
                        spacing: 8
                        GroupPicker { implicitWidth: 230; placeholder: "Add a group…"; onPicked: (id, label) => ApiClients.addScope("group", id, label || ("Group #" + id)) }
                        LocationPicker { implicitWidth: 230; placeholder: "Add a location…"; onPicked: (id, label) => ApiClients.addScope("location", id, label || ("Location #" + id)) }
                        CameraPicker {
                            implicitWidth: 230
                            store: EncoderCameras
                            label: "Add a camera…"
                            onPicked: cameraId => {
                                const option = EncoderCameras.byId(cameraId)
                                ApiClients.addScope("camera", cameraId, option ? option.name : ("Camera #" + cameraId))
                            }
                        }
                    }
                    AppText {
                        visible: ApiClients.scopeRows.length === 0
                        text: "No cameras yet: this client sees nothing."
                        variant: "muted"
                    }
                    Rectangle {
                        visible: ApiClients.scopeRows.length > 0
                        Layout.fillWidth: true
                        implicitHeight: scopeCol.implicitHeight
                        radius: Theme.radius
                        color: "transparent"
                        border.color: Theme.border
                        ColumnLayout {
                            id: scopeCol
                            width: parent.width
                            spacing: 0
                            Repeater {
                                model: ApiClients.scopeRows
                                delegate: RowLayout {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    Layout.margins: 6
                                    Layout.leftMargin: 12
                                    spacing: 8
                                    Icon { name: modelData.icon; size: 15; color: Theme.mutedForeground }
                                    AppText { text: modelData.text; textFormat: Text.PlainText; Layout.fillWidth: true }
                                    AppText { text: modelData.hint; variant: "small" }
                                    AppButton { size: "icon"; variant: "ghost"; iconName: "x"; tip: "Remove"; onClicked: ApiClients.removeScope(modelData.kind, modelData.ref_id) }
                                }
                            }
                        }
                    }
                }

                // network
                GridLayout {
                    columns: 2; columnSpacing: 16; rowSpacing: 6; Layout.fillWidth: true
                    ColumnLayout {
                        Layout.fillWidth: true
                        Layout.alignment: Qt.AlignTop
                        spacing: 6
                        AppText { text: "Allowed server IPs (optional)"; font.weight: Font.Medium }
                        AppTextArea {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 76
                            placeholderText: "192.168.5.180\n10.10.0.0/16"
                            text: root.d.allowed_ips || ""
                            onTextChanged: if (activeFocus) ApiClients.setValue("allowed_ips", text)
                        }
                        AppText { text: "Empty = any address. Only for the API calls; players may be anywhere."; variant: "small"; wrapMode: Text.WordWrap; elide: Text.ElideNone; Layout.fillWidth: true }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        Layout.alignment: Qt.AlignTop
                        spacing: 6
                        LabeledInput { label: "Link lifetime (hours)"; hint: "How long a link can start playing. A stream that is playing keeps going."; placeholder: "2"; value: root.d.link_ttl_hours || ""; onEdited: v => ApiClients.setValue("link_ttl_hours", v) }
                        AppText { text: "Node addresses in links"; font.weight: Font.Medium; Layout.topMargin: 6 }
                        Row {
                            spacing: 6
                            AppButton { text: "LAN"; size: "sm"; variant: root.d.access === "lan" ? "default" : "outline"; onClicked: ApiClients.setValue("access", "lan") }
                            AppButton { text: "Public"; size: "sm"; variant: root.d.access === "public" ? "default" : "outline"; onClicked: ApiClients.setValue("access", "public") }
                        }
                    }
                }

                // key / links / delete
                Separator { visible: !ApiClients.isNew; Layout.fillWidth: true }
                Row {
                    visible: !ApiClients.isNew
                    spacing: 8
                    AppButton { text: "New key"; iconName: "rotate-cw"; variant: "outline"; onClicked: root.ask("rotate") }
                    AppButton { text: "Revoke issued links"; iconName: "shield-off"; variant: "outline"; onClicked: root.ask("revoke") }
                    AppButton { text: "Delete"; iconName: "trash-2"; variant: "outline"; onClicked: root.ask("delete") }
                }
            }

            // recent requests
            Card {
                visible: ApiClients.selectedId > 0
                Layout.fillWidth: true
                padding: 20
                title: "Recent requests"
                AppText { visible: ApiClients.usage.length === 0; text: "No live, playback or clip requests yet."; variant: "muted" }
                Repeater {
                    model: ApiClients.usage.slice(0, 50)
                    delegate: RowLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        spacing: 10
                        AppText { text: modelData.at; variant: "small"; Layout.preferredWidth: 150 }
                        AppText { text: modelData.action; font.weight: Font.Medium; color: modelData.ok ? Theme.foreground : Theme.danger; textFormat: Text.PlainText }
                        AppText { visible: modelData.camera !== ""; text: modelData.camera }
                        AppText { visible: modelData.ip !== ""; text: modelData.ip; variant: "small"; textFormat: Text.PlainText }
                        AppText { visible: modelData.error !== ""; text: modelData.error; variant: "small"; color: Theme.danger; textFormat: Text.PlainText }
                        Item { Layout.fillWidth: true }
                    }
                }
            }

            // duplicate camera names
            Card {
                visible: ApiClients.duplicates.length > 0
                Layout.fillWidth: true
                padding: 20
                border.color: Theme.alpha(Theme.warning, 0.5)
                RowLayout {
                    spacing: 8
                    Icon { name: "triangle-alert"; size: 16; color: Theme.warning }
                    AppText {
                        text: ApiClients.duplicates.length + (ApiClients.duplicates.length === 1 ? " camera name is" : " camera names are") + " used more than once"
                        font.weight: Font.Medium
                    }
                }
                AppText {
                    text: "Outside applications find cameras by name. For these names the API answers \"ambiguous\" and lists the ids; rename the cameras to fix it."
                    variant: "small"; wrapMode: Text.WordWrap; elide: Text.ElideNone; Layout.fillWidth: true
                }
                Repeater {
                    model: ApiClients.duplicates
                    delegate: AppText { required property var modelData; text: modelData.name + "   cameras " + modelData.ids; textFormat: Text.PlainText }
                }
            }
        }
    }

    // ------------------------------------------------------------------ dialogs
    function ask(what) {
        confirm.what = what
        confirm.open()
    }
    ConfirmDialog {
        id: confirm
        property string what: ""
        title: what === "rotate" ? "Make a new key?" : what === "revoke" ? "Revoke every issued link?" : "Delete " + ApiClients.title + "?"
        description: what === "rotate" ? "The current key stops working at once. Links already issued keep working until they expire."
            : what === "revoke" ? "Links issued so far stop working for new viewers within a few seconds. The key keeps working, so the client can ask for new links."
            : "The key stops at once and every link already issued is refused."
        confirmLabel: what === "rotate" ? "Make new key" : what === "revoke" ? "Revoke links" : "Delete"
        destructive: what === "delete"
        onConfirmed: what === "rotate" ? ApiClients.rotateKey() : what === "revoke" ? ApiClients.revokeLinks() : ApiClients.remove()
    }

    AppDialog {
        id: keyDialog
        objectName: "apiKeyDialog"
        property bool copied: false
        visible: ApiClients.newKey !== ""
        title: "API key for " + ApiClients.newKeyName
        description: "Copy it now and give it to the outside team. It is stored only as a hash: you will not see it again."
        onClosed: { copied = false; ApiClients.clearKey() }
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: keyText.implicitHeight + 16
            radius: Theme.radiusSm
            color: Theme.alpha(Theme.muted, 0.4)
            border.color: Theme.border
            TextEdit {
                id: keyText
                objectName: "apiKeyText"
                anchors.fill: parent
                anchors.margins: 8
                text: ApiClients.newKey
                readOnly: true
                selectByMouse: true
                wrapMode: TextEdit.WrapAnywhere
                color: Theme.foreground
                font.family: "Consolas"
                font.pixelSize: Theme.textSm
            }
        }
        footer: [
            Item { Layout.fillWidth: true },
            AppButton {
                text: keyDialog.copied ? "Copied" : "Copy"
                iconName: keyDialog.copied ? "check" : "copy"
                variant: "outline"
                onClicked: { Utils.copy(ApiClients.newKey, "API key copied"); keyDialog.copied = true }
            },
            AppButton { text: "Done"; onClicked: keyDialog.close() }
        ]
    }

    // ------------------------------------------------------------------ small parts
    component SwitchBox: Rectangle {
        id: box
        property string title: ""
        property string hint: ""
        property bool checked: false
        property bool framed: true
        signal toggled(bool value)
        Layout.fillWidth: true
        implicitHeight: boxRow.implicitHeight + (framed ? 20 : 0)
        radius: Theme.radius
        color: "transparent"
        border.color: framed ? Theme.border : "transparent"
        RowLayout {
            id: boxRow
            anchors.fill: parent
            anchors.margins: box.framed ? 10 : 0
            anchors.leftMargin: box.framed ? 12 : 0
            spacing: 12
            ColumnLayout {
                spacing: 1
                Layout.fillWidth: true
                AppText { text: box.title; font.weight: Font.Medium }
                AppText { text: box.hint; variant: "small"; wrapMode: Text.WordWrap; elide: Text.ElideNone; Layout.fillWidth: true }
            }
            AppSwitch { checked: box.checked; onToggled: box.toggled(checked) }
        }
    }

    component LabeledInput: ColumnLayout {
        id: li
        property string label: ""
        property string hint: ""
        property string placeholder: ""
        property string value: ""
        signal edited(string value)
        Layout.fillWidth: true
        spacing: 4
        AppText { text: li.label; font.weight: Font.Medium }
        AppInput { Layout.fillWidth: true; placeholderText: li.placeholder; text: li.value; onTextEdited: li.edited(text) }
        AppText { visible: li.hint !== ""; text: li.hint; variant: "small"; wrapMode: Text.WordWrap; elide: Text.ElideNone; Layout.fillWidth: true }
    }

    component Chip: Rectangle {
        id: chip
        property string label: ""
        property string hint: ""
        property bool on: false
        signal clicked()
        implicitHeight: 34
        implicitWidth: chipRow.implicitWidth + 20
        radius: Theme.radiusSm
        color: on ? Theme.alpha(Theme.primary, 0.12) : "transparent"
        border.color: on ? Theme.primary : Theme.border
        Row {
            id: chipRow
            anchors.centerIn: parent
            spacing: 6
            Icon { name: chip.on ? "check" : "x"; size: 14; color: chip.on ? Theme.primary : Theme.mutedForeground; anchors.verticalCenter: parent.verticalCenter }
            AppText { text: chip.label; font.weight: Font.Medium; color: chip.on ? Theme.foreground : Theme.mutedForeground; anchors.verticalCenter: parent.verticalCenter }
            AppText { text: chip.hint; variant: "small"; anchors.verticalCenter: parent.verticalCenter }
        }
        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: chip.clicked() }
    }
}
