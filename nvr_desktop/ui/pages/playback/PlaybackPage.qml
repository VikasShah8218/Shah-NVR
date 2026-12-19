import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"
import "../../video"
import "../events"

// Port of nvr_client/src/features/playback/PlaybackPage.tsx (+ VodPlayer.tsx):
// camera / profile / day pickers, HH:MM:SS go-to, VLC URL, the recording player with its wall clock,
// frame step / reverse / speed, the day timeline (zoom, pan, click-to-play, bookmark markers, hover
// previews), bookmarks (add, search, open) and the chunks in view (click to play, download MP4).
// Synchronized playback (2-6 cameras, store `Sync`, docs/DESKTOP_PARITY_IMPLEMENTATION.md): "+ Add camera" turns
// the player into SyncGrid with its own control bar; the ★ camera stays `Playback.cameraId`, so the panels,
// markers, bookmarks, exports and chunks below follow it.
PageScroll {
    id: root
    objectName: "playbackPage"

    readonly property var appWindow: ApplicationWindow.window
    readonly property bool fullscreen: !!appWindow && appWindow.immersive
    readonly property var player: video.player
    readonly property bool hasSource: !Sync.active && Playback.playlistUrl !== ""
    property bool scrubbing: false  // the playhead is being dragged (keyframes-only playlist)
    readonly property bool syncReady: Sync.active && Sync.started
    // the moment shown (bookmark / mark event): the sync clock or the single player's playhead
    readonly property double currentT: root.syncReady ? Sync.displayT : root.hasSource ? Playback.playhead : 0
    readonly property var zooms: [
        { value: 86400000, label: "24h" }, { value: 21600000, label: "6h" },
        { value: 3600000, label: "1h" }, { value: 600000, label: "10m" }
    ]

    function openFromRouter() {
        const p = Router.params ?? {}
        if (p.cameras && p.cameras.length) {      // Live "Playback these cameras"
            Sync.openMany(p.cameras, p.t ?? 0)
        } else if (p.camera) {
            Sync.clear()
            Playback.openAt(p.camera, p.profile ?? "", p.t ?? 0)
        }
    }

    Component.onCompleted: { openFromRouter(); Sync.setPageShown(true); Events.setScope("camera"); Events.setActive(true) }
    property string panelTab: "bookmarks"  // bookmarks | events

    // , / . step one frame, K / Space play-pause (text fields keep their own typing). Arrows stay with zoom.
    Shortcut { sequence: ","; enabled: root.hasSource; onActivated: video.player.frameBackStep() }
    Shortcut { sequence: "."; enabled: root.hasSource; onActivated: video.player.frameStep() }
    Shortcut { sequences: ["K", "Space"]; enabled: root.hasSource; onActivated: root.togglePlay() }
    // sync mode: the same keys drive the master clock; ← / → 10 s (no digital zoom there); Esc leaves the enlarged tile
    Shortcut { sequence: ","; enabled: root.syncReady; onActivated: Sync.stepFrame(-1) }
    Shortcut { sequence: "."; enabled: root.syncReady; onActivated: Sync.stepFrame(1) }
    Shortcut { sequences: ["K", "Space"]; enabled: root.syncReady; onActivated: Sync.toggle() }
    Shortcut { sequence: "Left"; enabled: root.syncReady; onActivated: Sync.seekBy(-10) }
    Shortcut { sequence: "Right"; enabled: root.syncReady; onActivated: Sync.seekBy(10) }
    // (not in fullscreen: Main.qml owns Esc there; two enabled Shortcuts with one key would both stay silent)
    Shortcut { sequence: "Esc"; enabled: Sync.active && Sync.enlargedId > 0 && !root.fullscreen; onActivated: Sync.clearEnlarge() }

    function togglePlay() {
        if (video.player.reversing)
            video.player.stopReverse()
        else
            video.player.paused = !video.player.paused
    }
    Component.onDestruction: { Sync.setPageShown(false); Events.setActive(false); if (appWindow) appWindow.immersive = false }
    Connections {
        target: Router
        function onChanged() { if (Router.page === "playback") root.openFromRouter() }
    }

    PageHeader { title: "Playback"; description: "Browse and play recordings. Click the timeline to play from that moment." }

    // there are cameras at all (first page of the picker list)
    readonly property bool hasCameras: PlaybackCameras.total > 0 || PlaybackCameras.query !== ""

    EmptyState {
        visible: !PlaybackCameras.loading && PlaybackCameras.error === "" && !root.hasCameras
        iconName: "film"
        title: "No cameras yet"
        text: "Add a camera first; its recordings will appear here."
    }

    // ================================================================= toolbar
    RowLayout {
        visible: root.hasCameras
        Layout.fillWidth: true
        spacing: 8

        CameraPicker {
            objectName: "playbackCameraPicker"
            visible: !Sync.active
            store: PlaybackCameras
            value: Playback.cameraId
            label: Playback.cameraName
            onPicked: id => Playback.setCamera(id)
        }
        CameraPicker {
            objectName: "syncAddCamera"
            visible: !Sync.active && Playback.cameraId > 0
            store: PlaybackCameras
            triggerText: "Add camera"
            tip: "Play more cameras in sync (up to " + Sync.maxCameras + ")"
            exclude: [Playback.cameraId]
            onPicked: id => Sync.addCamera(id)
        }
        AppSelect {
            visible: !Sync.active
            implicitWidth: 112
            options: Playback.profiles
            value: Playback.profile
            onPicked: v => Playback.setProfile(v)
        }

        // day: ‹ [calendar] ›
        Row {
            spacing: -1
            AppButton { variant: "outline"; size: "icon"; iconName: "chevron-left"; tip: "Previous day"; onClicked: Playback.previousDay() }
            AppButton {
                id: dayButton
                variant: "outline"
                iconName: "calendar-days"
                text: Fmt.day(Playback.day)
                onClicked: calendar.open()
                CalendarPopup {
                    id: calendar
                    y: dayButton.height + 4
                    selected: new Date(Playback.day)
                    onPicked: d => { Playback.setDay(d.getTime()); calendar.close() }
                }
            }
            AppButton {
                variant: "outline"; size: "icon"; iconName: "chevron-right"; tip: "Next day"
                enabled: !Playback.isToday
                onClicked: Playback.nextDay()
            }
        }

        AppInput {
            id: gotoField
            implicitWidth: 112
            placeholderText: "HH:MM:SS"
            onAccepted: Playback.goTo(text)
        }
        AppButton { text: "Go"; variant: "outline"; onClicked: Playback.goTo(gotoField.text) }

        Item { Layout.fillWidth: true }
        AppButton {
            objectName: "addBookmarkButton"
            visible: Auth.allowed["4"] === true
            text: "Bookmark"
            iconName: "bookmark-plus"
            variant: "outline"
            enabled: Playback.cameraId > 0
            onClicked: bookmarkDialog.openAdd(root.currentT)
        }
        AppButton {
            objectName: "markEventButton"
            visible: Auth.allowed["4"] === true
            text: "Mark event"
            iconName: "flag"
            variant: "outline"
            tip: root.currentT > 0 ? "Mark an event at the playhead" : "Mark an event now (keeps the video around it in event recording mode)"
            enabled: Playback.cameraId > 0
            onClicked: Events.mark(Playback.cameraId, root.currentT)
        }
        AppButton {
            visible: Auth.allowed["3"] === true
            text: "Export"
            iconName: "download"
            enabled: Playback.cameraId > 0 && Playback.hasTimeline
            onClicked: exportDialog.openDefault()
        }
        AppButton {
            // several cameras over hours / days, one ZIP with hashes (Exports page, EVIDENCE_EXPORT_PLAN E1)
            visible: Auth.allowed["3"] === true
            text: "Evidence export"
            iconName: "file-archive"
            variant: "outline"
            tip: "Several cameras over hours or days, one ZIP with hashes"
            onClicked: Router.go("exports", 0, Playback.cameraId > 0
                ? { new: true, camera: Playback.cameraId, cameraName: Playback.cameraName } : { new: true })
        }
        AppButton {
            visible: !Sync.active
            text: "VLC URL"
            iconName: "copy"
            variant: "outline"
            enabled: root.hasSource
            onClicked: Utils.copy(Playback.shareUrl(), Auth.enabled ? "Playlist URL copied (open it in VLC within 10 minutes)" : "Playlist URL copied (open it in VLC)")
        }
    }

    // sync mode: one chip per camera (click = ★, × = remove) + "Add" (its own wrapping row: up to 6 chips)
    Flow {
        objectName: "syncChips"
        visible: root.hasCameras && Sync.active
        Layout.fillWidth: true
        spacing: 6
        // sync mode: one chip per camera (click = ★, × = remove)
        Repeater {
            model: Sync.active ? Sync.order : []
            delegate: Rectangle {
                id: chip
                required property var modelData
                required property int index
                readonly property bool star: modelData === Sync.focus
                objectName: "syncChip"
                implicitHeight: 32
                implicitWidth: chipRow.implicitWidth + 16
                radius: 16
                color: star ? Theme.alpha(Theme.primary, 0.18) : Theme.alpha(Theme.card, 0.8)
                border.color: star ? Theme.primary : Theme.border
                RowLayout {
                    id: chipRow
                    anchors.centerIn: parent
                    spacing: 5
                    Rectangle { width: 8; height: 8; radius: 4; color: Theme.chart.concat(["#81a1c1"])[chip.index % 6] }
                    Icon { visible: chip.star; name: "star"; size: 12; color: Theme.warning }
                    AppText {
                        text: Sync.tiles.length > chip.index ? Sync.tiles[chip.index].name : ""
                        Layout.maximumWidth: 150
                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: Sync.setFocus(chip.modelData) }
                    }
                    AppButton {
                        objectName: "syncChipRemove"
                        variant: "ghost"; size: "icon"; iconName: "x"
                        implicitWidth: 20; implicitHeight: 20
                        tip: "Remove from synchronized playback"
                        onClicked: Sync.removeCamera(chip.modelData)
                    }
                }
            }
        }
        CameraPicker {
            objectName: "syncAddChip"
            store: PlaybackCameras
            triggerText: "Add"
            implicitHeight: 32
            tip: Sync.canAdd ? "Add a camera (up to " + Sync.maxCameras + ")" : "Up to " + Sync.maxCameras + " cameras"
            enabled: Sync.canAdd
            exclude: Sync.order
            onPicked: id => Sync.addCamera(id)
        }
    }

    // ================================================================= player
    // Placeholder in the page; the player itself moves to the window overlay in fullscreen.
    Item {
        id: playerSlot
        visible: root.hasCameras
        Layout.fillWidth: true
        // Height-capped so the timeline below stays on screen (web: max-w-[calc(55vh*16/9)]).
        readonly property real videoHeight: Sync.active
            ? Math.min(width / Math.max(0.5, Sync.aspect), (root.appWindow ? root.appWindow.height : 900) * 0.6)
            : Math.min(width * 9 / 16, (root.appWindow ? root.appWindow.height : 900) * 0.55)
        implicitHeight: videoHeight + (Sync.active ? syncBar.implicitHeight + syncNotes.implicitHeight : controls.implicitHeight)

        Rectangle {
            id: playerFrame
            parent: root.fullscreen ? Overlay.overlay : playerSlot
            anchors.fill: parent
            z: root.fullscreen ? 500 : 0
            color: Theme.video
            radius: root.fullscreen ? 0 : Theme.radiusLg
            border.color: root.fullscreen ? "transparent" : Theme.border
            clip: true

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: playerFrame.border.color === "transparent" ? 0 : 1
                spacing: 0

                // synchronized playback: the grid of 2-6 tiles instead of the single player
                SyncGrid {
                    visible: Sync.active
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                }

                // viewport: the video is scaled/panned inside it (digital zoom); overlays stay unscaled
                Item {
                    visible: !Sync.active
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true

                    VideoView {
                        id: video
                        anchors.fill: parent
                        mode: "playback"
                        source: Sync.active ? "" : Playback.playlistUrl
                        // keyframes only above 4x (docs/IFRAME_SCRUBBING_PLAN.md): the player switches by itself
                        player.trickSource: Sync.active ? "" : Playback.trickUrl
                        // paused = exact frames again (the normal playlist); reverse play pauses but keeps going fast
                        player.trick: root.scrubbing
                                      || (player.speed >= Playback.trickMinRate && (!player.paused || player.reversing))
                        player.muted: !Playback.hasAudio
                        player.volume: Prefs.playbackVolume
                        showInfo: false
                        waitingText: "Click on the timeline to start playback"
                        scale: playbackZoom.zoom
                        transformOrigin: Item.Center
                        transform: Translate {
                            x: playbackZoom.panX
                            y: playbackZoom.panY
                        }

                        // the real recorded time of the frame on screen → playhead
                        Connections {
                            target: video.player
                            function onTimePosChanged() {
                                if (root.hasSource && video.player.playState === "playing")
                                    Playback.setPlayhead(video.player.wallClockMs())
                            }
                        }
                    }

                    // wall clock overlay
                    Rectangle {
                        visible: root.hasSource && video.player.playState === "playing"
                        anchors.top: parent.top
                        anchors.right: parent.right
                        anchors.margins: 8
                        z: 3
                        radius: 4
                        color: Qt.rgba(0, 0, 0, 0.55)
                        implicitWidth: wallText.implicitWidth + 16
                        implicitHeight: wallText.implicitHeight + 8
                        Text {
                            id: wallText
                            anchors.centerIn: parent
                            text: Fmt.dateTime(Playback.playhead)
                            color: "white"
                            font.family: Theme.font
                            font.pixelSize: Theme.textSm
                            font.weight: Font.Medium
                        }
                    }

                    // click = play/pause, double-click = fullscreen, wheel/drag/keys = digital zoom and pan
                    DigitalZoom {
                        id: playbackZoom
                        objectName: "playbackZoom"
                        anchors.fill: parent
                        z: 2
                        visible: root.hasSource
                        doubleClickResets: false
                        onClicked: root.togglePlay()
                        onDoubleClicked: root.appWindow.immersive = !root.appWindow.immersive
                        onVisibleChanged: if (!visible) reset()
                    }
                    Connections {
                        target: Playback
                        function onSelectionChanged() { playbackZoom.reset() }
                    }
                }

                // sync control bar (the master clock)
                Rectangle {
                    id: syncBar
                    objectName: "syncBar"
                    visible: Sync.active
                    Layout.fillWidth: true
                    implicitHeight: visible ? 48 : 0
                    color: Theme.alpha(Theme.card, 0.6)
                    Rectangle { width: parent.width; height: 1; color: Theme.border }

                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 12
                        anchors.rightMargin: 12
                        spacing: 6
                        AppButton { variant: "ghost"; size: "icon"; iconName: "skip-back"; tip: "Back 1 min"; enabled: root.syncReady; onClicked: Sync.seekBy(-60) }
                        AppButton { variant: "ghost"; size: "icon"; iconName: "rewind"; tip: "Back 10 s ( ← )"; enabled: root.syncReady; onClicked: Sync.seekBy(-10) }
                        AppButton { variant: "ghost"; size: "icon"; iconName: "chevron-left"; tip: "Previous frame of ★ ( , )"; enabled: root.syncReady; onClicked: Sync.stepFrame(-1) }
                        AppButton {
                            objectName: "syncPlayButton"
                            size: "icon"
                            iconName: Sync.playing ? "pause" : "play"
                            implicitWidth: 36
                            implicitHeight: 36
                            radius: 18
                            enabled: Sync.active
                            onClicked: Sync.toggle()
                        }
                        AppButton { variant: "ghost"; size: "icon"; iconName: "chevron-right"; tip: "Next frame of ★ ( . )"; enabled: root.syncReady; onClicked: Sync.stepFrame(1) }
                        AppButton { variant: "ghost"; size: "icon"; iconName: "fast-forward"; tip: "Forward 10 s ( → )"; enabled: root.syncReady; onClicked: Sync.seekBy(10) }
                        AppButton { variant: "ghost"; size: "icon"; iconName: "skip-forward"; tip: "Forward 1 min"; enabled: root.syncReady; onClicked: Sync.seekBy(60) }
                        AppText {
                            Layout.leftMargin: 8
                            text: root.syncReady ? Fmt.dateTime(Sync.displayT) : "—"
                            variant: "muted"
                        }
                        AppText {
                            visible: Sync.waitingFor !== ""
                            text: "Waiting for " + Sync.waitingFor + "…"
                            color: Theme.warning
                            variant: "small"
                        }
                        AppText {
                            visible: Sync.ended && Sync.waitingFor === ""
                            text: "End of recording"
                            variant: "small"
                        }
                        Item { Layout.fillWidth: true }
                        AppSelect {
                            objectName: "syncLayout"
                            implicitWidth: 150
                            implicitHeight: 30
                            options: Sync.layouts
                            value: Sync.layout
                            onPicked: v => Sync.setLayout(v)
                        }
                        AppButton {
                            visible: Sync.focusHasAudio
                            variant: "ghost"; size: "icon"
                            iconName: Sync.listen ? "volume-2" : "volume-x"
                            tip: Sync.listen ? "Mute ★ audio" : "Listen to the ★ camera"
                            onClicked: Sync.setListen(!Sync.listen)
                        }
                        KeyframesChip {
                            visible: Sync.trick
                            Layout.alignment: Qt.AlignVCenter
                        }
                        AppSelect {
                            implicitWidth: 84
                            implicitHeight: 30
                            options: Sync.rates
                            value: Sync.speed
                            onPicked: v => Sync.setSpeed(v)
                        }
                        AppButton {
                            variant: "ghost"
                            size: "icon"
                            iconName: root.fullscreen ? "minimize" : "maximize"
                            tip: root.fullscreen ? "Exit fullscreen (Esc)" : "Fullscreen"
                            onClicked: root.appWindow.immersive = !root.appWindow.immersive
                        }
                    }
                }
                // heavy-load warning / enlarged hint
                Rectangle {
                    id: syncNotes
                    readonly property string text: [Sync.heavy, Sync.enlargedId > 0 ? "One camera enlarged · double-click or Esc to go back" : ""]
                        .filter(t => t !== "").join("   ·   ")
                    visible: Sync.active && text !== ""
                    Layout.fillWidth: true
                    implicitHeight: visible ? 26 : 0
                    color: Theme.alpha(Theme.card, 0.6)
                    AppText {
                        anchors.verticalCenter: parent.verticalCenter
                        anchors.left: parent.left
                        anchors.leftMargin: 12
                        width: parent.width - 24
                        text: syncNotes.text
                        color: Sync.heavy !== "" ? Theme.warning : Theme.mutedForeground
                        variant: "small"
                    }
                }

                // control bar
                Rectangle {
                    id: controls
                    visible: !Sync.active
                    Layout.fillWidth: true
                    implicitHeight: 48
                    color: Theme.alpha(Theme.card, 0.6)
                    Rectangle { width: parent.width; height: 1; color: Theme.border }

                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 12
                        anchors.rightMargin: 12
                        spacing: 6
                        AppButton { variant: "ghost"; size: "icon"; iconName: "skip-back"; tip: "Back 1 min"; enabled: root.hasSource; onClicked: video.player.seekRelative(-60) }
                        AppButton { variant: "ghost"; size: "icon"; iconName: "rewind"; tip: "Back 10 s"; enabled: root.hasSource; onClicked: video.player.seekRelative(-10) }
                        AppButton {
                            objectName: "reverseButton"
                            variant: video.player.reversing ? "secondary" : "ghost"
                            size: "icon"
                            iconName: "undo-2"
                            tip: video.player.reversing ? "Stop reverse play" : "Play backwards (" + video.player.speed + "×)"
                            enabled: root.hasSource
                            onClicked: video.player.reversing ? video.player.stopReverse() : video.player.startReverse(Playback.playFrom)
                        }
                        AppButton { variant: "ghost"; size: "icon"; iconName: "chevron-left"; tip: "Previous frame ( , )"; enabled: root.hasSource; onClicked: video.player.frameBackStep() }
                        AppButton {
                            size: "icon"
                            iconName: video.player.paused && !video.player.reversing ? "play" : "pause"
                            implicitWidth: 36
                            implicitHeight: 36
                            radius: 18
                            enabled: root.hasSource
                            onClicked: root.togglePlay()
                        }
                        AppButton { variant: "ghost"; size: "icon"; iconName: "chevron-right"; tip: "Next frame ( . )"; enabled: root.hasSource; onClicked: video.player.frameStep() }
                        AppButton { variant: "ghost"; size: "icon"; iconName: "fast-forward"; tip: "Forward 10 s"; enabled: root.hasSource; onClicked: video.player.seekRelative(10) }
                        AppButton { variant: "ghost"; size: "icon"; iconName: "skip-forward"; tip: "Forward 1 min"; enabled: root.hasSource; onClicked: video.player.seekRelative(60) }
                        AppText {
                            Layout.leftMargin: 8
                            text: root.hasSource && Playback.playhead ? Fmt.dateTime(Playback.playhead) : "—"
                            variant: "muted"
                        }
                        Item { Layout.fillWidth: true }
                        AppButton {
                            visible: Playback.hasAudio
                            variant: "ghost"; size: "icon"
                            iconName: video.player.muted ? "volume-x" : "volume-2"
                            tip: video.player.muted ? "Listen to recorded audio" : "Mute audio"
                            onClicked: video.player.muted = !video.player.muted
                        }
                        Slider {
                            id: volumeSlider
                            visible: Playback.hasAudio && !video.player.muted
                            implicitWidth: 100
                            implicitHeight: 24
                            leftPadding: 0
                            rightPadding: 0
                            from: 0; to: 1; value: Prefs.playbackVolume
                            onMoved: Prefs.playbackVolume = value

                            background: Rectangle {
                                x: volumeSlider.leftPadding
                                y: volumeSlider.topPadding + (volumeSlider.availableHeight - height) / 2
                                width: volumeSlider.availableWidth
                                height: 4
                                radius: 2
                                color: Theme.muted

                                Rectangle {
                                    width: volumeSlider.visualPosition * parent.width
                                    height: parent.height
                                    radius: parent.radius
                                    color: Theme.primary
                                }
                            }

                            handle: Rectangle {
                                x: volumeSlider.leftPadding
                                    + volumeSlider.visualPosition * (volumeSlider.availableWidth - width)
                                y: volumeSlider.topPadding + (volumeSlider.availableHeight - height) / 2
                                implicitWidth: 10
                                implicitHeight: 10
                                radius: 5
                                color: Theme.primary
                                border.width: 1
                                border.color: Theme.card
                            }
                        }
                        KeyframesChip {
                            visible: video.player.trickActive
                            Layout.alignment: Qt.AlignVCenter
                        }
                        AppSelect {
                            implicitWidth: 84
                            implicitHeight: 30
                            options: [0.5, 1, 2, 4, 8, 16].map(r => ({ value: r, label: (video.player.reversing ? "−" : "") + r + "×" }))
                            value: video.player.speed
                            onPicked: v => video.player.speed = v
                        }
                        AppButton {
                            variant: "ghost"
                            size: "icon"
                            iconName: root.fullscreen ? "minimize" : "maximize"
                            tip: root.fullscreen ? "Exit fullscreen (Esc)" : "Fullscreen"
                            onClicked: root.appWindow.immersive = !root.appWindow.immersive
                        }
                    }
                }
            }
        }
    }

    // ================================================================= timeline
    Card {
        visible: root.hasCameras
        Layout.fillWidth: true
        spacing: 12

        RowLayout {
            Layout.fillWidth: true
            spacing: 12
            ToggleGroup {
                options: root.zooms
                value: Playback.zoom
                onPicked: v => Playback.setZoom(v)
            }
            AppButton {
                visible: Playback.isToday
                text: "Now"
                iconName: "crosshair"
                variant: "ghost"
                size: "sm"
                onClicked: Playback.jumpToNow()
            }
            Item { Layout.fillWidth: true }
            Legend { swatch: Theme.alpha(Theme.success, 0.75); label: "recorded" }
            Legend { swatch: Theme.primary; label: "camera SD backfill" }
            Legend { swatch: Theme.muted; label: "no recording"; outlined: true }
            AppText {
                visible: Playback.hasTimeline
                text: "Coverage " + Playback.coverage.toFixed(1) + "% · " + Playback.totalSize
                variant: "small"
            }
        }

        ErrorState { text: Playback.error }
        Timeline {
            visible: Playback.error === ""
            Layout.fillWidth: true
            barHeight: 64
            ranges: Sync.active ? Sync.unionRanges : Playback.ranges
            accentRanges: Sync.active ? [] : Playback.backfillRanges
            offlineRanges: Sync.active ? [] : Playback.offlineRanges
            lanes: Sync.active ? Sync.lanes : []
            ticks: Playback.ticks
            viewStart: Playback.viewStart
            viewEnd: Playback.viewEnd
            boundsStart: Playback.day
            boundsEnd: Playback.day + 86400000
            playhead: Sync.active ? (Sync.started ? Sync.displayT : -1) : root.hasSource ? Playback.playhead : -1
            pannable: Playback.zoom < 86400000
            // drag the playhead: keyframes follow the mouse, the exact frame plays on release
            scrubbable: Sync.active ? Sync.started : root.hasSource
            markers: Bookmarks.markers.concat(Events.markers)
            thumbAt: ms => Playback.thumbAt(ms)
            onSeek: ms => Sync.active ? Sync.startAt(ms) : Playback.seek(ms)
            onScrubStarted: {
                if (Sync.active) {
                    Sync.scrubStart()
                    return
                }
                video.player.stopReverse()
                video.player.paused = true
                root.scrubbing = true
            }
            onScrubbed: ms => Sync.active ? Sync.scrubTo(ms) : video.player.seekToWallClock(ms)
            onScrubEnded: ms => {
                if (Sync.active) {
                    Sync.scrubEnd(ms)
                    return
                }
                root.scrubbing = false
                video.player.paused = false
                Playback.seek(ms)  // the exact frame from the normal playlist, playing (like a click)
            }
            onPan: start => Playback.pan(start)
        }
    }

    // ================================================================= bookmarks | events
    AppTabs {
        objectName: "playbackPanelTabs"
        visible: root.hasCameras
        options: [{ value: "bookmarks", label: "Bookmarks" }, { value: "events", label: "Events" }]
        current: root.panelTab
        onPicked: v => root.panelTab = v
    }
    BookmarksPanel {
        visible: root.hasCameras && root.panelTab === "bookmarks"
        Layout.fillWidth: true
        dialog: bookmarkDialog
    }
    EventsPanel {
        visible: root.hasCameras && root.panelTab === "events"
        Layout.fillWidth: true
        onOpened: row => Playback.openBookmark(row.camera_id, "", row.seekMs)
    }

    // ================================================================= chunks in view
    Card {
        visible: root.hasCameras
        Layout.fillWidth: true
        padding: 0
        spacing: 0

        // hidden until opened (a day can hold 1,440 chunks), then 50 per page
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: 52
            color: chunksHeader.containsMouse ? Theme.alpha(Theme.accent, 0.3) : "transparent"
            radius: Theme.radiusLg
            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 16
                anchors.rightMargin: 16
                spacing: 6
                Icon { name: Playback.chunksOpen ? "chevron-down" : "chevron-right"; size: 16; color: Theme.mutedForeground }
                AppText { text: "Chunks in view"; font.weight: Font.Medium }
                AppText { text: "(" + Playback.chunkTotal + ")"; variant: "muted" }
                Item { Layout.fillWidth: true }
                AppText { text: Playback.chunksOpen ? "Hide" : "Show"; variant: "small" }
            }
            MouseArea {
                id: chunksHeader
                objectName: "chunksToggle"
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: Playback.toggleChunks()
            }
        }
        AppText {
            visible: Playback.chunksOpen && Playback.chunkTotal === 0
            text: "No recordings in this window."
            variant: "muted"
            Layout.leftMargin: 16
            Layout.bottomMargin: 16
        }

        TableHeader {
            visible: Playback.chunks.length > 0
            columns: chunkList.columns
        }
        ListView {
            id: chunkList
            readonly property var columns: [
                { title: "Start", width: 0 }, { title: "End", width: 140 }, { title: "Length", width: 110 },
                { title: "Size", width: 100 }, { title: "Audio", width: 100 }, { title: "Origin", width: 100 }, { title: "Node", width: 90 }, { title: "", width: 36 }
            ]
            visible: Playback.chunks.length > 0
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(contentHeight, 320)
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            model: Playback.chunks
            ScrollBar.vertical: AppScrollBar {}
            delegate: TableRow {
                required property var modelData
                width: chunkList.width
                clickable: true
                onClicked: Playback.seek(modelData.startMs)
                AppText { text: Fmt.time(modelData.startMs); Layout.fillWidth: true }
                AppText { text: Fmt.time(modelData.endMs); Layout.preferredWidth: 140 }
                AppText { text: Fmt.duration(modelData.duration_ms); Layout.preferredWidth: 110 }
                AppText { text: Fmt.bytes(modelData.size_bytes); Layout.preferredWidth: 100 }
                AppText { text: modelData.audio_codec ?? "—"; Layout.preferredWidth: 100 }
                AppText { text: modelData.origin === "CAMERA_SD" ? "Camera SD" : "NVR"; color: modelData.origin === "CAMERA_SD" ? Theme.primary : Theme.foreground; Layout.preferredWidth: 100 }
                AppText { text: "node " + modelData.node_id; variant: "muted"; Layout.preferredWidth: 90 }
                AppButton {
                    enabled: Auth.allowed["3"] === true  // chunk download = EXPORT
                    variant: "ghost"; size: "icon"; iconName: "download"; tip: "Download MP4"
                    Layout.preferredWidth: 36
                    onClicked: Playback.download(modelData.id, modelData.node_id)
                }
            }
        }
        Pager {
            visible: Playback.chunksOpen && pageCount > 1
            Layout.fillWidth: true
            Layout.margins: 12
            page: Playback.chunkPage
            pageSize: Playback.chunkPageSize
            total: Playback.chunkTotal
            onPaged: p => Playback.setChunkPage(p)
        }
    }

    // ================================================================= export jobs
    Card {
        visible: Playback.exportTotal > 0
        Layout.fillWidth: true
        spacing: 10
        RowLayout {
            spacing: 6
            AppText { text: "Exports"; font.weight: Font.Medium }
            AppText { text: "(" + Playback.exportTotal + ")"; variant: "muted" }
        }
        Repeater {
            model: Playback.exports
            delegate: Rectangle {
                id: exportJob
                required property var modelData
                readonly property bool active: ["QUEUED", "CLAIMED", "PROCESSING", "FINALIZING"].indexOf(modelData.state) >= 0
                Layout.fillWidth: true
                implicitHeight: exportRow.implicitHeight + 20
                radius: Theme.radius
                color: "transparent"
                border.color: Theme.border
                RowLayout {
                    id: exportRow
                    anchors.fill: parent; anchors.margins: 10; spacing: 10
                    ColumnLayout {
                        Layout.fillWidth: true; spacing: 4
                        RowLayout {
                            AppText { text: (modelData.mode === "original" ? "Original" : "Compressed") + " · " + modelData.profile; font.weight: Font.Medium }
                            AppText { text: Fmt.dateTime(modelData.start_time) + " – " + Fmt.dateTime(modelData.end_time); variant: "small" }
                            AppText { text: modelData.state; color: modelData.state === "FAILED" ? Theme.danger : modelData.state === "READY" ? Theme.success : Theme.mutedForeground }
                        }
                        ProgressBar { visible: exportJob.active; Layout.fillWidth: true; from: 0; to: 100; value: modelData.progress_percent }
                        AppText { visible: !!modelData.error_message; text: modelData.error_message ?? ""; color: Theme.danger; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                        AppText { visible: modelData.gap_seconds > 2; text: "Contains " + Math.round(modelData.gap_seconds) + " seconds without recordings."; color: Theme.warning }
                    }
                    AppButton { visible: modelData.state === "READY"; text: "Download " + Fmt.bytes(modelData.output_size_bytes); iconName: "download"; onClicked: Playback.downloadExport(modelData.id, modelData.output_name ?? "") }
                    AppButton { visible: exportJob.active; text: "Cancel"; variant: "outline"; onClicked: Playback.cancelExport(modelData.id) }
                }
            }
        }
        Pager {
            Layout.fillWidth: true
            page: Playback.exportPage
            pageSize: Playback.exportPageSize
            total: Playback.exportTotal
            onPaged: p => Playback.setExportPage(p)
        }
    }

    component Legend: Row {
        property color swatch
        property string label
        property bool outlined: false
        spacing: 6
        Rectangle {
            width: 10; height: 10; radius: 2
            color: swatch
            border.width: outlined ? 1 : 0
            border.color: Theme.border
            anchors.verticalCenter: parent.verticalCenter
        }
        AppText { text: label; variant: "small"; anchors.verticalCenter: parent.verticalCenter }
    }

    ExportDialog { id: exportDialog }
    BookmarkDialog { id: bookmarkDialog }
}
