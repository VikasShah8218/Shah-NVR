import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"

// Camera tour of the Live toolbar (docs/CUSTOM_GRID_PLAN.md Phase 2): ▶ Tour starts the last used settings, ⚙ opens
// them. While a tour runs: "Tour · All cameras · page 3 / 7 · 42 s" with ⏸ / ▶, ⏭ and ⏹. The rules (pages, the
// countdown, pause while the operator uses the grid) live in LiveStore / features/live/tour.py.
RowLayout {
    id: root
    objectName: "liveTourControls"
    // the Live window this belongs to: the main one (Live) or a pop-out (Screens.storeFor(slot), Phase 3)
    property var liveStore: Live

    property bool compact: false  // narrow toolbar: countdown and buttons only
    spacing: 4

    function start() {
        const error = liveStore.startTour(liveStore.tourSettings)
        if (error !== "")
            settingsDialog.openWith(error)
    }

    // ---- not touring: ▶ Tour + ⚙
    AppButton {
        objectName: "tourStart"
        visible: !liveStore.touring
        text: "Tour"
        iconName: "play"
        variant: "outline"
        size: "sm"
        tip: "Camera tour: show the next cameras every " + liveStore.formatSeconds(liveStore.tourSettings.seconds)
             + ", forever"
        onClicked: root.start()
    }

    // ---- touring: status chip
    Rectangle {
        objectName: "tourChip"
        visible: liveStore.touring
        implicitHeight: 30
        implicitWidth: chipRow.implicitWidth + 16
        radius: Theme.radiusSm
        color: liveStore.tourError !== "" ? Theme.alpha(Theme.danger, 0.18)
               : liveStore.tourPaused !== "" ? Theme.alpha(Theme.warning, 0.16) : Theme.alpha(Theme.primary, 0.14)
        border.color: liveStore.tourError !== "" ? Theme.alpha(Theme.danger, 0.5) : Theme.alpha(Theme.primary, 0.4)

        HoverHandler { id: chipHover }
        ToolTip.visible: chipHover.hovered && (liveStore.tourError !== "" || root.compact)
        ToolTip.delay: 400
        ToolTip.text: liveStore.tourError !== "" ? liveStore.tourError : "Tour · " + liveStore.tourLabel

        RowLayout {
            id: chipRow
            anchors.centerIn: parent
            spacing: 6
            Icon {
                name: liveStore.tourPaused !== "" ? "pause" : "play"
                size: 13
                color: liveStore.tourError !== "" ? Theme.danger : Theme.primary
            }
            AppText {
                visible: !root.compact
                text: "Tour · " + liveStore.tourLabel
                font.weight: Font.Medium
                Layout.maximumWidth: 150
            }
            AppText {
                objectName: "tourStatus"
                text: (root.compact ? "" : "· ")
                      + (liveStore.tourPages > 0 ? "page " + liveStore.tourPage + " / " + liveStore.tourPages + " · " : "")
                      + (liveStore.tourPaused === "manual" ? "paused"
                         : liveStore.tourPaused === "use" ? "paused while in use (" + liveStore.tourResumeIn + " s)"
                         : liveStore.tourLeftText)
                variant: "small"
            }
        }
    }
    AppButton {
        objectName: "tourPause"
        visible: liveStore.touring
        variant: "ghost"; size: "icon"; implicitHeight: 30
        iconName: liveStore.tourPaused !== "" ? "play" : "pause"
        tip: liveStore.tourPaused !== "" ? "Resume the tour" : "Pause the tour"
        onClicked: liveStore.tourPaused !== "" ? liveStore.resumeTour() : liveStore.pauseTour()
    }
    AppButton {
        objectName: "tourNext"
        visible: liveStore.touring
        variant: "ghost"; size: "icon"; implicitHeight: 30
        iconName: "skip-forward"
        tip: "Next cameras now"
        onClicked: liveStore.nextTourPage()
    }
    AppButton {
        objectName: "tourStop"
        visible: liveStore.touring
        variant: "ghost"; size: "icon"; implicitHeight: 30
        iconName: "square"
        tip: "Stop the tour (the cameras on screen stay)"
        onClicked: liveStore.stopTour()
    }
    AppButton {
        objectName: "tourSettingsButton"
        variant: "ghost"; size: "icon"; implicitHeight: 30
        iconName: "settings"
        tip: "Tour settings"
        onClicked: settingsDialog.openWith("")
    }

    // ---- settings
    AppDialog {
        id: settingsDialog
        objectName: "tourSettingsDialog"
        title: "Camera tour"
        description: "The grid shows the next cameras every few seconds and starts again after the last ones."

        property string source: "all"
        property int groupId: 0
        property string groupLabel: ""
        property int locationId: 0
        property string locationLabel: ""
        property var cameras: []      // [{id, name}] in the user's order
        property int seconds: 60
        property bool skipOffline: true
        property bool pauseOnUse: true
        property string error: ""

        function nameOf(id) {
            const option = EncoderCameras.byId(id)
            if (option)
                return option.name
            const camera = Cameras.byId(id)
            return camera ? camera.name : "Camera #" + id
        }
        function openWith(message) {
            const s = liveStore.tourSettings
            source = s.source
            groupId = s.source === "group" ? s.groupId : 0
            groupLabel = s.source === "group" ? (s.name || "") : ""
            locationId = s.source === "location" ? s.locationId : 0
            locationLabel = s.source === "location" ? (s.name || "") : ""
            cameras = s.source === "list" ? s.ids.map(id => ({ id: id, name: nameOf(id) })) : []
            seconds = s.seconds
            secondsField.text = String(s.seconds)
            skipOffline = s.skipOffline
            pauseOnUse = s.pauseOnUse
            error = message
            open()
        }
        function settings() {
            const s = { source: source, seconds: seconds, skipOffline: skipOffline, pauseOnUse: pauseOnUse }
            if (source === "group") { s.groupId = groupId > 0 ? groupId : null; s.name = groupLabel }
            if (source === "location") { s.locationId = locationId > 0 ? locationId : null; s.name = locationLabel }
            if (source === "list") s.ids = cameras.map(c => c.id)
            return s
        }
        function submit() {
            error = liveStore.startTour(settings())
            if (error === "")
                close()
        }

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 14

            ColumnLayout {
                spacing: 6
                Layout.fillWidth: true
                AppText { text: "Cameras"; font.weight: Font.Medium }
                ToggleGroup {
                    objectName: "tourSource"
                    options: Locations.hasLevels
                             ? [{ value: "all", label: "All" }, { value: "group", label: "Group" },
                                { value: "location", label: "Location" }, { value: "list", label: "Camera list" }]
                             : [{ value: "all", label: "All" }, { value: "group", label: "Group" },
                                { value: "list", label: "Camera list" }]
                    value: settingsDialog.source
                    onPicked: v => { settingsDialog.source = v; settingsDialog.error = "" }
                }
                AppText {
                    visible: settingsDialog.source === "all"
                    text: "Every camera you can see, by name."
                    variant: "muted"
                }
                GroupPicker {
                    visible: settingsDialog.source === "group"
                    Layout.fillWidth: true
                    value: settingsDialog.groupId
                    label: settingsDialog.groupLabel
                    placeholder: "Select group (its sub-groups are included)"
                    onPicked: (id, label) => { settingsDialog.groupId = id; settingsDialog.groupLabel = label; settingsDialog.error = "" }
                }
                LocationPicker {
                    visible: settingsDialog.source === "location"
                    Layout.fillWidth: true
                    value: settingsDialog.locationId
                    label: settingsDialog.locationLabel
                    placeholder: "Select location (everything below it is included)"
                    onPicked: (id, label) => { settingsDialog.locationId = id; settingsDialog.locationLabel = label; settingsDialog.error = "" }
                }
                ColumnLayout {
                    visible: settingsDialog.source === "list"
                    Layout.fillWidth: true
                    spacing: 6
                    CameraPicker {
                        objectName: "tourCameraPicker"
                        enabled: settingsDialog.cameras.length < liveStore.tourMaxList
                        store: EncoderCameras
                        triggerText: "Add a camera"
                        exclude: settingsDialog.cameras.map(c => c.id)
                        onPicked: cameraId => {
                            settingsDialog.cameras = settingsDialog.cameras.concat([{ id: cameraId, name: settingsDialog.nameOf(cameraId) }])
                            settingsDialog.error = ""
                        }
                    }
                    AppText {
                        visible: settingsDialog.cameras.length === 0
                        text: "Add cameras: the tour shows them in this order."
                        variant: "muted"
                    }
                    ListView {
                        id: cameraList
                        visible: settingsDialog.cameras.length > 0
                        Layout.fillWidth: true
                        Layout.preferredHeight: Math.min(contentHeight, 6 * 34)
                        clip: true
                        boundsBehavior: Flickable.StopAtBounds
                        model: settingsDialog.cameras
                        ScrollBar.vertical: AppScrollBar {}
                        delegate: Rectangle {
                            id: camRow
                            required property var modelData
                            required property int index
                            width: cameraList.width
                            height: 34
                            radius: Theme.radiusSm
                            color: camHover.hovered ? Theme.accent : "transparent"
                            HoverHandler { id: camHover }
                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 8
                                anchors.rightMargin: 4
                                spacing: 6
                                AppText { text: (camRow.index + 1) + "."; variant: "small"; Layout.preferredWidth: 22 }
                                AppText { text: camRow.modelData.name; Layout.fillWidth: true }
                                AppButton {
                                    variant: "ghost"; size: "icon"; iconName: "chevron-up"; implicitHeight: 24
                                    enabled: camRow.index > 0
                                    tip: "Earlier"
                                    onClicked: settingsDialog.move(camRow.index, camRow.index - 1)
                                }
                                AppButton {
                                    variant: "ghost"; size: "icon"; iconName: "chevron-down"; implicitHeight: 24
                                    enabled: camRow.index < settingsDialog.cameras.length - 1
                                    tip: "Later"
                                    onClicked: settingsDialog.move(camRow.index, camRow.index + 1)
                                }
                                AppButton {
                                    variant: "ghost"; size: "icon"; iconName: "x"; implicitHeight: 24
                                    tip: "Remove"
                                    onClicked: settingsDialog.cameras = settingsDialog.cameras.filter((_, i) => i !== camRow.index)
                                }
                            }
                        }
                    }
                }
            }

            ColumnLayout {
                spacing: 6
                Layout.fillWidth: true
                AppText { text: "Time per page (" + liveStore.tourMinSeconds + " s – " + (liveStore.tourMaxSeconds / 60) + " min)"; font.weight: Font.Medium }
                RowLayout {
                    spacing: 8
                    ToggleGroup {
                        objectName: "tourSeconds"
                        options: liveStore.tourPresets.map(s => ({ value: s, label: s < 60 ? s + " s" : (s / 60) + " min" }))
                        value: settingsDialog.seconds
                        onPicked: v => { settingsDialog.seconds = v; secondsField.text = String(v); settingsDialog.error = "" }
                    }
                    AppInput {
                        id: secondsField
                        objectName: "tourSecondsField"
                        implicitWidth: 60
                        validator: IntValidator { bottom: 1; top: 3600 }
                        onTextEdited: { settingsDialog.seconds = parseInt(text) || 0; settingsDialog.error = "" }
                    }
                    AppText { text: "s"; variant: "muted" }
                }
            }

            ColumnLayout {
                spacing: 8
                Layout.fillWidth: true
                AppSwitch {
                    objectName: "tourSkipOffline"
                    text: "Skip offline cameras"
                    checked: settingsDialog.skipOffline
                    onToggled: settingsDialog.skipOffline = checked
                }
                AppSwitch {
                    objectName: "tourPauseOnUse"
                    text: "Pause while I use the grid (resumes after one quiet interval)"
                    checked: settingsDialog.pauseOnUse
                    onToggled: settingsDialog.pauseOnUse = checked
                }
            }

            AppText {
                visible: settingsDialog.error !== ""
                text: settingsDialog.error
                color: Theme.danger
                wrapMode: Text.WordWrap
                elide: Text.ElideNone
                Layout.fillWidth: true
            }
        }

        function move(from, to) {
            const list = cameras.slice()
            const item = list.splice(from, 1)[0]
            list.splice(to, 0, item)
            cameras = list
        }

        footer: [
            Item { Layout.fillWidth: true },
            AppButton { text: "Cancel"; variant: "outline"; onClicked: settingsDialog.close() },
            AppButton {
                objectName: "tourStartButton"
                text: liveStore.touring ? "Restart tour" : "Start tour"
                iconName: "play"
                onClicked: settingsDialog.submit()
            }
        ]
    }
}
