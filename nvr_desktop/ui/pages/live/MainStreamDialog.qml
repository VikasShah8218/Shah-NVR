import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"
import "../../video"

// Main stream of one camera (double-click a tile / "Open main stream") with digital zoom, ↻ and PTZ.
// Shared by the main Live page and the pop-out windows (docs/CUSTOM_GRID_PLAN.md Phase 3); `slot` tells PTZ which
// window it is in (one PTZ panel in the whole app, D12).
AppDialog {
    id: expandDialog
    objectName: "mainStreamDialog"

    property var liveStore: Live
    property string protocol: "auto"
    property int slot: 0
    property var expandedCamera: null

    function openFor(cameraId) {
        liveStore.touch()  // using the grid pauses a tour
        expandedZoom.reset()
        expandedCamera = Cameras.byId(cameraId)  // on view, so cached; PtzOverlay resets itself on cameraId change
        open()
    }

    width: Math.min((parent ? parent.width : 1600) * 0.92, 1600)
    title: (expandedCamera ? expandedCamera.name : "") + " · main stream"
    onClosed: {
        ptzOverlay.open = false   // stops the camera and closes the WS session
        expandedZoom.reset()
        expandedCamera = null
    }

    ColumnLayout {
        Layout.fillWidth: true
        Rectangle {
            id: expandedViewport
            Layout.fillWidth: true
            Layout.preferredHeight: width * 9 / 16
            radius: Theme.radiusSm
            color: Theme.video
            clip: true

            VideoView {
                id: expandedVideo
                readonly property var urls: {
                    expandDialog.liveStore.urlsRevision
                    return expandDialog.expandedCamera ? expandDialog.liveStore.sources(expandDialog.expandedCamera.id, "main", expandDialog.protocol) : ({})
                }
                anchors.fill: parent
                radius: Theme.radiusSm
                scale: expandedZoom.zoom
                transformOrigin: Item.Center
                transform: Translate {
                    x: expandedZoom.panX
                    y: expandedZoom.panY
                }
                source: expandDialog.opened && expandDialog.expandedCamera ? urls.source ?? "" : ""
                fallbackSource: expandDialog.opened && expandDialog.expandedCamera ? urls.fallback ?? "" : ""
                player.muted: !expandDialog.expandedCamera || expandDialog.liveStore.activeAudioCameraId !== expandDialog.expandedCamera.id
                player.volume: Prefs.liveVolume
                waitingText: "Loading stream URLs…"
            }

            DigitalZoom {
                id: expandedZoom
                anchors.fill: parent
                z: 2
            }

            // ↻ fresh connection for the main stream (above the zoom / PTZ layers)
            RefreshButton {
                objectName: "expandRefresh"
                anchors.top: parent.top
                anchors.right: parent.right
                anchors.margins: 8
                z: 4
                player: expandedVideo.player
            }

            PtzOverlay {
                id: ptzOverlay
                anchors.fill: parent
                z: 3
                visible: !!expandDialog.expandedCamera && expandDialog.expandedCamera.has_ptz && Auth.allowed["5"] === true
                cameraId: expandDialog.expandedCamera ? expandDialog.expandedCamera.id : 0
                profile: "main"
                slot: expandDialog.slot
            }
        }
        RowLayout {
            Layout.fillWidth: true
            AppButton {
                readonly property bool on: !!expandDialog.expandedCamera && expandDialog.liveStore.activeAudioCameraId === expandDialog.expandedCamera.id
                text: on ? "Mute audio" : "Listen"
                iconName: on ? "volume-2" : "volume-x"
                visible: Auth.allowed["7"] === true && (expandedVideo.urls.audio_state === "available" || expandedVideo.urls.audio_state === "advertised_not_observed")
                onClicked: if (expandDialog.expandedCamera) expandDialog.liveStore.toggleAudio(expandDialog.expandedCamera.id)
            }
            Item { Layout.fillWidth: true }
        }
    }
}
