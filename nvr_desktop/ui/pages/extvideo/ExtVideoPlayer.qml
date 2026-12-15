import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"
import "../../video"

// One stored external video file (plain MP4 from the node) with a small transport bar.
// docs/ESSI-Service-doc/32_EXTERNAL_VIDEO_DESKTOP_PLAN.md §4.3: mpv in playback mode (plays HEVC too); the link is
// fetched fresh for every play; after a player error the store fetches one new link and playback resumes there.
Rectangle {
    id: root

    property string url: ""
    property int seq: 0          // ExtVideoDetail.playingSeq: a fresh link (reload even when the URL is the same)
    property real startAt: 0     // seconds to seek to once the file plays (resume / large view hand-over)
    property string label: ""
    property bool large: false
    property var store: ExtVideoDetail  // the store that gives a fresh link after an error (FieldDetail reuses this player)
    readonly property alias player: video.player
    readonly property real position: lastPos
    property real lastPos: 0
    property bool seeked: false
    signal closeRequested()
    signal largeRequested()

    color: Theme.video
    radius: Theme.radiusLg
    clip: true
    implicitHeight: large ? 400 : width * 9 / 16 + bar.implicitHeight

    function togglePause() { video.player.paused = !video.player.paused }

    onSeqChanged: {
        seeked = false
        if (video.source === url && url !== "")
            video.player.play()  // same URL (MEDIA_AUTH off): load it again
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true

            VideoView {
                id: video
                objectName: "extVideoView"
                anchors.fill: parent
                mode: "playback"
                source: root.url
                showInfo: false
                waitingText: "Loading…"
                player.volume: Prefs.playbackVolume
                Component.onCompleted: player.muted = false  // players start muted (live tiles); a file plays with sound

                Connections {
                    target: video.player
                    function onTimePosChanged() {
                        if (video.player.timePos > 0)
                            root.lastPos = video.player.timePos
                    }
                    function onPlayStateChanged() {
                        const st = video.player.playState
                        if (st === "playing" && !root.seeked) {
                            root.seeked = true
                            if (root.startAt > 1)
                                video.player.seekAbsolute(root.startAt)
                        } else if (st === "error") {
                            root.store.refreshLink(root.lastPos)  // once; a second error stays on screen
                        }
                    }
                }
            }
            TapHandler {
                acceptedButtons: Qt.LeftButton
                onTapped: root.togglePause()
                onDoubleTapped: root.largeRequested()
            }
        }

        // transport bar
        Rectangle {
            id: bar
            Layout.fillWidth: true
            implicitHeight: barRow.implicitHeight + 12
            color: Theme.card

            RowLayout {
                id: barRow
                anchors.fill: parent
                anchors.leftMargin: 8
                anchors.rightMargin: 8
                spacing: 4

                AppButton {
                    objectName: "extPlayPause"
                    variant: "ghost"; size: "icon"
                    iconName: video.player.paused ? "play" : "pause"
                    tip: video.player.paused ? "Play (Space)" : "Pause (Space)"
                    onClicked: root.togglePause()
                }
                AppButton { variant: "ghost"; size: "icon"; iconName: "rewind"; tip: "Back 10 s (←)"; onClicked: video.player.seekRelative(-10) }
                AppButton { variant: "ghost"; size: "icon"; iconName: "fast-forward"; tip: "Forward 10 s (→)"; onClicked: video.player.seekRelative(10) }
                AppText {
                    objectName: "extClock"
                    text: ExtVideos.clock(seek.pressed ? seek.value : video.player.timePos) + " / " + ExtVideos.clock(video.player.duration)
                    variant: "small"
                    font.family: Theme.mono
                }
                Slider {
                    id: seek
                    objectName: "extSeek"
                    Layout.fillWidth: true
                    implicitHeight: 24
                    leftPadding: 4; rightPadding: 4
                    from: 0
                    to: Math.max(1, video.player.duration)
                    enabled: video.player.duration > 0
                    value: pressed ? value : video.player.timePos
                    onPressedChanged: if (!pressed) video.player.seekAbsolute(value)
                    background: Rectangle {
                        x: seek.leftPadding
                        y: seek.topPadding + (seek.availableHeight - height) / 2
                        width: seek.availableWidth
                        height: 4
                        radius: 2
                        color: Theme.muted
                        Rectangle { width: seek.visualPosition * parent.width; height: parent.height; radius: 2; color: Theme.primary }
                    }
                    handle: Rectangle {
                        x: seek.leftPadding + seek.visualPosition * (seek.availableWidth - width)
                        y: seek.topPadding + (seek.availableHeight - height) / 2
                        implicitWidth: 12; implicitHeight: 12; radius: 6
                        color: Theme.primary
                        border.width: 1; border.color: Theme.card
                    }
                }
                AppSelect {
                    implicitWidth: 76
                    implicitHeight: 30
                    options: [0.5, 1, 1.5, 2].map(r => ({ value: r, label: r + "×" }))
                    value: video.player.speed
                    onPicked: v => video.player.speed = v
                }
                AppButton {
                    variant: "ghost"; size: "icon"
                    iconName: video.player.muted ? "volume-x" : "volume-2"
                    tip: video.player.muted ? "Unmute (M)" : "Mute (M)"
                    onClicked: video.player.muted = !video.player.muted
                }
                Slider {
                    id: volume
                    visible: !video.player.muted && root.width > 520
                    implicitWidth: 80
                    implicitHeight: 24
                    leftPadding: 0; rightPadding: 0
                    from: 0; to: 1; value: Prefs.playbackVolume
                    onMoved: Prefs.playbackVolume = value
                    background: Rectangle {
                        x: volume.leftPadding
                        y: volume.topPadding + (volume.availableHeight - height) / 2
                        width: volume.availableWidth; height: 4; radius: 2; color: Theme.muted
                        Rectangle { width: volume.visualPosition * parent.width; height: parent.height; radius: 2; color: Theme.primary }
                    }
                    handle: Rectangle {
                        x: volume.leftPadding + volume.visualPosition * (volume.availableWidth - width)
                        y: volume.topPadding + (volume.availableHeight - height) / 2
                        implicitWidth: 10; implicitHeight: 10; radius: 5; color: Theme.primary
                        border.width: 1; border.color: Theme.card
                    }
                }
                AppButton {
                    objectName: "extLarge"
                    variant: "ghost"; size: "icon"
                    iconName: root.large ? "minimize" : "maximize"
                    tip: root.large ? "Back to the panel" : "Large view (double-click)"
                    onClicked: root.largeRequested()
                }
                AppButton {
                    objectName: "extClosePlayer"
                    variant: "ghost"; size: "icon"; iconName: "x"; tip: "Close"
                    onClicked: root.closeRequested()
                }
            }
        }
    }

    // keys while the player (or the large view) has focus
    focus: true
    Keys.onSpacePressed: root.togglePause()
    Keys.onLeftPressed: video.player.seekRelative(-10)
    Keys.onRightPressed: video.player.seekRelative(10)
    Keys.onPressed: event => {
        if (event.key === Qt.Key_M) {
            video.player.muted = !video.player.muted
            event.accepted = true
        }
    }
}
