import QtQuick
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"

// Port of nvr_client/src/features/settings/SettingsPage.tsx (+ desktop: hardware decoding).
PageScroll {
    id: root

    // Integrations tab (server settings, docs/DESKTOP_PARITY_PLAN.md D2): perm 28, 23, 26 or 27 (the server's read rule)
    readonly property bool integrations: Auth.allowed["28"] === true || Auth.allowed["23"] === true
        || Auth.allowed["26"] === true || Auth.allowed["27"] === true
    // License tab (docs/LICENSING_PLAN.md L5) for everyone; Router.go("settings", 0, {tab: "license"}) opens it
    property string tab: (Router.params ?? {}).tab === "license" ? "license" : "app"
    readonly property bool appTab: tab === "app"

    PageHeader {
        title: "Settings"
        description: root.integrations ? "This computer's options, and the server's integration settings."
            : "Stored on this computer only."
    }
    AppTabs {
        objectName: "settingsTabs"
        options: [{ value: "app", label: "This app" }, { value: "license", label: "License" }]
            .concat(root.integrations ? [{ value: "integrations", label: "Integrations" }] : [])
        current: root.tab
        onPicked: v => root.tab = v
    }
    Loader {
        active: root.tab === "license"
        visible: active
        Layout.fillWidth: true
        sourceComponent: LicenseTab {}
    }
    Loader {
        active: root.integrations && root.tab === "integrations"
        visible: active
        Layout.fillWidth: true
        sourceComponent: IntegrationsTab {}
    }

    // signed-in user (docs/DESKTOP_AUTH_PLAN.md §8): who, roles, what they may do, which cameras
    Card {
        id: account
        objectName: "accountCard"
        visible: root.appTab && Auth.enabled && Auth.state === "signed_in"
        Layout.fillWidth: true
        Layout.maximumWidth: 820
        padding: 24
        spacing: 12

        RowLayout {
            Layout.fillWidth: true
            AppText { text: "Account"; font.pixelSize: Theme.textLg; font.weight: Font.Medium; Layout.fillWidth: true }
            AppButton { text: Auth.mode === "oidc" ? "Sign out" : "Sign out (all devices)"; iconName: "log-out"; variant: "outline"; onClicked: Auth.signOut() }
        }
        SettingRow {
            title: Auth.user.display_name || ""
            hint: (Auth.user.username || "") + " · signed in to " + Auth.serverUrl
            Flow {
                spacing: 6
                Repeater {
                    model: Auth.user.roles || []
                    delegate: StatusBadge { required property var modelData; status: modelData }
                }
            }
        }
        SettingRow {
            title: "Cameras"
            hint: "Set on the Access page by an administrator."
            AppText { text: Auth.scopeText }
        }
        AppText { text: "Permissions"; font.weight: Font.Medium }
        Flow {
            Layout.fillWidth: true
            spacing: 6
            Repeater {
                model: Auth.permissionLabels
                delegate: Rectangle {
                    required property var modelData
                    implicitWidth: label.implicitWidth + 16
                    implicitHeight: 24
                    radius: 12
                    color: Theme.muted
                    AppText { id: label; anchors.centerIn: parent; text: modelData; font.pixelSize: Theme.textXs }
                }
            }
        }
    }

    Card {
        visible: root.appTab
        Layout.fillWidth: true
        Layout.maximumWidth: 820
        padding: 24
        spacing: 12

        AppText { text: "Central manager"; font.pixelSize: Theme.textLg; font.weight: Font.Medium }
        AppText {
            text: "All data and actions go through this API. Media nodes are reached via the addresses they register."
            variant: "muted"
            wrapMode: Text.WordWrap
            elide: Text.ElideNone
            Layout.fillWidth: true
        }
        AppText { text: "API URL"; font.weight: Font.Medium }
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            AppInput {
                id: urlField
                text: Prefs.centralUrl
                placeholderText: "http://192.168.1.3:8000"
                Layout.fillWidth: true
                onAccepted: SettingsPage.saveCentralUrl(text)
            }
            AppButton {
                text: "Test"
                variant: "outline"
                enabled: SettingsPage.testState !== "testing"
                onClicked: SettingsPage.testConnection(urlField.text)
            }
            AppButton {
                text: "Save"
                enabled: urlField.text.replace(/\/+$/, "") !== Prefs.centralUrl
                onClicked: SettingsPage.saveCentralUrl(urlField.text)
            }
        }
        AppText {
            visible: Auth.enabled && urlField.text.replace(/\/+$/, "") !== Prefs.centralUrl
            text: "Saving another server signs you out of this one."
            color: Theme.warning
            variant: "small"
        }
        RowLayout {
            visible: SettingsPage.testState !== "idle"
            spacing: 8
            Spinner { visible: SettingsPage.testState === "testing" }
            Icon {
                visible: SettingsPage.testState === "ok" || SettingsPage.testState === "fail"
                name: SettingsPage.testState === "ok" ? "circle-check-big" : "circle-x"
                color: SettingsPage.testState === "ok" ? Theme.success : Theme.danger
            }
            AppText {
                text: SettingsPage.testState === "testing" ? "Testing…" : SettingsPage.testText
                color: SettingsPage.testState === "ok" ? Theme.success : SettingsPage.testState === "fail" ? Theme.danger : Theme.mutedForeground
            }
        }
    }

    Card {
        visible: root.appTab
        Layout.fillWidth: true
        Layout.maximumWidth: 820
        padding: 24
        spacing: 20

        AppText { text: "Display"; font.pixelSize: Theme.textLg; font.weight: Font.Medium }

        SettingRow {
            title: "Refresh interval"
            hint: "How often lists and statuses are refreshed."
            AppSelect {
                implicitWidth: 160
                options: [2, 5, 10, 30].map(s => ({ value: s, label: s + " seconds" }))
                value: Prefs.pollSeconds
                onPicked: v => Prefs.pollSeconds = v
            }
        }
        SettingRow {
            title: "Media-node route"
            hint: "Per workstation. Auto uses LAN when reachable, otherwise the node's configured public address. This choice is not shared with other users."
            AppSelect {
                implicitWidth: 220
                options: [
                    { value: "auto", label: "Auto (recommended)" },
                    { value: "lan", label: "Always LAN" },
                    { value: "public", label: "Prefer public" }
                ]
                value: Prefs.nodeAccess
                onPicked: v => Prefs.nodeAccess = v
            }
        }
        SettingRow {
            title: "Live video protocol"
            hint: "RTSP has the lowest delay; LL-HLS works through more networks. Auto tries RTSP first."
            AppSelect {
                implicitWidth: 220
                options: [
                    { value: "auto", label: "Auto (RTSP → LL-HLS)" },
                    { value: "rtsp", label: "RTSP only" },
                    { value: "hls", label: "LL-HLS only" }
                ]
                value: Prefs.liveProtocol
                onPicked: v => Prefs.liveProtocol = v
            }
        }
        SettingRow {
            title: "HLS stability buffer"
            hint: "More buffering absorbs network jitter but increases LL-HLS live delay. RTSP is unaffected."
            AppSelect {
                implicitWidth: 220
                options: [
                    { value: 2, label: "2 seconds" },
                    { value: 3, label: "3 seconds" },
                    { value: 5, label: "5 seconds (recommended)" },
                    { value: 8, label: "8 seconds" },
                    { value: 10, label: "10 seconds" }
                ]
                value: Prefs.hlsBufferSeconds
                onPicked: v => Prefs.hlsBufferSeconds = v
            }
        }
        SettingRow {
            title: "Video rendering"
            hint: "CPU draws video without any graphics card (like a web browser) and is the lightest choice for big grids "
                + "on PCs without a GPU. Auto uses the GPU when a real graphics driver is present. "
                + "Active now: " + Prefs.activeRenderMode.toUpperCase()
                + (Prefs.renderMode !== Prefs.renderModeAtStart ? " · restart the app to apply the change" : "")
            AppSelect {
                implicitWidth: 220
                options: [
                    { value: "auto", label: "Auto (recommended)" },
                    { value: "cpu", label: "CPU" },
                    { value: "gpu", label: "GPU (OpenGL)" }
                ]
                value: Prefs.renderMode
                onPicked: v => Prefs.renderMode = v
            }
        }
        SettingRow {
            visible: Prefs.gpuPreferenceSupported
            title: "Graphics card"
            hint: "On PCs with two GPUs (laptops), High performance runs video on the dedicated card: much lighter "
                + "for big grids. Same setting as Windows Settings → Display → Graphics. "
                + "Active now: " + (Prefs.activeGpu || "none (CPU rendering)")
                + (Prefs.gpuPreference !== Prefs.gpuPreferenceAtStart ? " · restart the app to apply the change" : "")
            AppSelect {
                implicitWidth: 220
                options: [
                    { value: "default", label: "Windows default" },
                    { value: "high", label: "High performance" },
                    { value: "power", label: "Power saving" }
                ]
                value: Prefs.gpuPreference
                onPicked: v => Prefs.gpuPreference = v
            }
        }
        SettingRow {
            title: "Hardware decoding"
            hint: Prefs.activeRenderMode === "cpu"
                ? "CPU rendering decodes on the processor; this applies in GPU rendering only."
                : "Decode video on the GPU (NVIDIA / Intel / AMD). Auto picks the best safe decoder and falls back to the CPU."
            AppSelect {
                enabled: Prefs.activeRenderMode !== "cpu"
                implicitWidth: 220
                options: [
                    { value: "auto-safe", label: "Auto (recommended)" },
                    { value: "nvdec", label: "NVIDIA NVDEC" },
                    { value: "d3d11va-copy", label: "Direct3D 11 (copy)" },
                    { value: "nvdec-copy", label: "NVIDIA NVDEC (copy)" },
                    { value: "no", label: "Off (CPU only)" }
                ]
                value: Prefs.hwdec
                onPicked: v => Prefs.hwdec = v
            }
        }
        // pop-out Live windows for other monitors (docs/CUSTOM_GRID_PLAN.md Phase 3, D8): per PC, off by default
        SettingRow {
            objectName: "extraLiveWindowsRow"
            title: "Extra Live windows"
            hint: "Each extra window can play up to 16 more cameras. How smooth the video stays depends on this PC's "
                + "processor, graphics card and network. On a weak PC, video may stutter or freeze. Small tiles use the "
                + "low-resolution stream." + (Screens.openCount > 0 ? " Open now: " + Screens.openCount + "." : "")
            AppSelect {
                objectName: "extraLiveWindows"
                implicitWidth: 220
                options: [
                    { value: 0, label: "Off" },
                    { value: 1, label: "1 window" },
                    { value: 2, label: "2 windows" },
                    { value: 3, label: "3 windows" },
                    { value: 4, label: "4 windows" }
                ]
                value: Prefs.liveExtraWindows
                onPicked: v => {
                    if (v < Screens.openCount) {
                        lowerWindows.target = v
                        lowerWindows.open()
                    } else {
                        Screens.setAllowed(v)
                    }
                }
            }
        }
    }

    // lowering "Extra Live windows" below the open windows closes the newest ones
    ConfirmDialog {
        id: lowerWindows
        property int target: 0
        title: target === 0 ? "Turn off extra Live windows?" : "Allow only " + target + (target === 1 ? " window?" : " windows?")
        description: (Screens.openCount - target) + (Screens.openCount - target === 1 ? " Live window is" : " Live windows are")
            + " open beyond this. The newest will close."
        confirmLabel: "Close windows"
        destructive: true
        onConfirmed: Screens.setAllowed(target)
    }

    // docs/VERSIONING_PLAN.md V1
    Card {
        objectName: "aboutCard"
        visible: root.appTab
        Layout.fillWidth: true
        Layout.maximumWidth: 820
        padding: 24
        spacing: 12

        Component.onCompleted: About.refresh()

        RowLayout {
            Layout.fillWidth: true
            AppText { text: "About"; font.pixelSize: Theme.textLg; font.weight: Font.Medium; Layout.fillWidth: true }
            AppButton {
                text: "Copy"
                iconName: "copy"
                variant: "outline"
                size: "sm"
                onClicked: Utils.copy(About.summary, "Version details copied")
            }
        }
        SettingRow {
            title: "Desktop app"
            hint: About.compatNote  // docs/V2_COMPAT_PLAN.md: does this app still fit the server?
            AppText {
                objectName: "appVersion"
                text: About.appVersion
                color: About.compatStatus === "needed" ? Theme.danger : About.compatStatus === "recommended" ? Theme.warning : Theme.foreground
            }
        }
        SettingRow {
            title: "Server"
            hint: About.serverStarted ? "Running since " + Fmt.dateTime(About.serverStarted) : ""
            AppText { objectName: "serverVersion"; text: About.serverVersion }
        }
    }

    AppButton {
        visible: root.appTab
        text: "Reset to defaults"
        variant: "outline"
        iconName: "rotate-ccw"
        onClicked: {
            Prefs.reset()
            urlField.text = Prefs.centralUrl
        }
    }

    component SettingRow: RowLayout {
        property string title: ""
        property string hint: ""
        default property alias control: slot.data
        Layout.fillWidth: true
        spacing: 16
        ColumnLayout {
            spacing: 2
            Layout.fillWidth: true
            AppText { text: title; font.weight: Font.Medium }
            AppText { text: hint; variant: "small"; wrapMode: Text.WordWrap; elide: Text.ElideNone; Layout.fillWidth: true }
        }
        Row { id: slot }
    }
}
