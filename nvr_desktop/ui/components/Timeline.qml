import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../theme"

// Recording timeline (port of nvr_client/src/features/playback/Timeline.tsx): recorded ranges vs gaps
// for the visible window, local-time ticks, a "now" marker, markers (bookmarks), a hover line with a
// preview picture, and the playhead. Click to seek (a click on a marker seeks to its start, an event to its
// pre-event seconds);
// drag to pan (when `pannable`); drag the playhead itself to scrub (when `scrubbable`: scrubStarted, scrubbed every
// SCRUB_MS while moving, scrubEnded on release; no seek signal). All times are epoch milliseconds.
ColumnLayout {
    id: timeline

    property var ranges: []        // [{a, b}] merged recorded ranges (features/playback/timeline.py)
    property var accentRanges: []  // optional provenance overlay, e.g. camera SD backfill
    property var offlineRanges: [] // recorded on storage that is offline now: shown, not playable (F-032)
    property var ticks: []         // [{t, label}] aligned to local time
    property double viewStart: 0
    property double viewEnd: 1
    property double boundsStart: viewStart
    property double boundsEnd: viewEnd
    property double playhead: -1   // < 0 = no playhead
    property bool pannable: false
    property bool scrubbable: false
    readonly property bool scrubbing: area.scrubbing
    property double scrubTime: -1  // where the dragged playhead is
    // Placed markers [{id, t, x, width, color, label}] (features/playback/markers.py): x/width are 0..1,
    // width null = a point in time.
    property var markers: []
    // Hover preview: function(ms) -> {url, at} or {} (gap); null = no previews.
    property var thumbAt: null
    property int barHeight: 56
    // Synchronized playback: one thin row per camera under the bar [{id, name, index, ranges: [{a, b}]}]
    // (drawn when there are 2+); a click on a row seeks like a click on the bar.
    property var lanes: []
    property int laneHeight: 6
    readonly property var laneColors: Theme.chart.concat(["#81a1c1"])
    signal seek(double ms)
    signal pan(double viewStart)
    signal scrubStarted()
    signal scrubbed(double ms)
    signal scrubEnded(double ms)
    readonly property double shownPlayhead: area.scrubbing ? scrubTime : playhead
    function nearPlayhead(x) {
        return scrubbable && playhead >= viewStart && playhead <= viewEnd && Math.abs(x - xOf(playhead)) <= 8
    }

    readonly property double span: Math.max(1, viewEnd - viewStart)
    property double now: Date.now()
    property double hover: -1
    property var hoverMarker: null
    // Debounced hover time for the preview (150 ms after the pointer settles, none while dragging).
    property double thumbTime: -1
    readonly property var thumb: thumbTime >= 0 && thumbAt ? thumbAt(thumbTime) : null

    function xOf(t) { return (t - viewStart) / span * track.width }
    function timeAt(x) { return viewStart + x / track.width * span }
    function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)) }
    // The marker under the pointer: a point within 5 px, or a range band under the bar.
    function markerAt(x, y) {
        for (let i = markers.length - 1; i >= 0; i--) {
            const m = markers[i], mx = m.x * track.width
            if (m.width === null || m.width === undefined) {
                if (Math.abs(x - mx) <= 5) return m
            } else if (x >= mx && x <= mx + m.width * track.width && y >= timeline.barHeight - 14) {
                return m
            }
        }
        return null
    }

    spacing: 4

    Timer { interval: 5000; running: timeline.visible; repeat: true; onTriggered: timeline.now = Date.now() }
    Timer { id: thumbTimer; interval: 150; onTriggered: timeline.thumbTime = timeline.hover }
    // scrubbing: at most one seek per 120 ms (the player seeks keyframes meanwhile)
    Timer {
        id: scrubTimer
        interval: 120
        repeat: true
        running: area.scrubbing
        property double sent: -1
        onTriggered: if (timeline.scrubTime !== sent) { sent = timeline.scrubTime; timeline.scrubbed(sent) }
    }

    Item {
        id: track
        Layout.fillWidth: true
        Layout.preferredHeight: timeline.barHeight
        clip: true

        readonly property int barTop: 18
        readonly property int barH: timeline.barHeight - 26

        // gaps (background)
        Rectangle { y: track.barTop; width: parent.width; height: track.barH; radius: 4; color: Theme.muted }

        // future (after now)
        Rectangle {
            readonly property real x0: Math.max(0, timeline.xOf(timeline.now))
            visible: timeline.now < timeline.viewEnd
            x: x0
            y: track.barTop
            width: parent.width - x0
            height: track.barH
            color: Theme.background
            opacity: 0.6
        }

        // recorded ranges
        Repeater {
            model: timeline.ranges.filter(r => r.b > timeline.viewStart && r.a < timeline.viewEnd)
            delegate: Rectangle {
                required property var modelData
                readonly property real x0: Math.max(0, timeline.xOf(modelData.a))
                x: x0
                y: track.barTop
                width: Math.max(1.5, timeline.xOf(Math.min(modelData.b, timeline.viewEnd)) - x0)
                height: track.barH
                color: Theme.success
                opacity: 0.75
            }
        }

        Repeater {
            model: timeline.accentRanges.filter(r => r.b > timeline.viewStart && r.a < timeline.viewEnd)
            delegate: Rectangle {
                required property var modelData
                readonly property real x0: Math.max(0, timeline.xOf(modelData.a))
                x: x0
                y: track.barTop
                width: Math.max(1.5, timeline.xOf(Math.min(modelData.b, timeline.viewEnd)) - x0)
                height: track.barH
                color: Theme.primary
                opacity: 0.9
            }
        }

        Repeater {
            model: timeline.offlineRanges.filter(r => r.b > timeline.viewStart && r.a < timeline.viewEnd)
            delegate: Rectangle {
                required property var modelData
                readonly property real x0: Math.max(0, timeline.xOf(modelData.a))
                x: x0
                y: track.barTop
                width: Math.max(1.5, timeline.xOf(Math.min(modelData.b, timeline.viewEnd)) - x0)
                height: track.barH
                color: Theme.warning
                opacity: 0.45
            }
        }

        // ticks
        Repeater {
            model: timeline.ticks
            delegate: Item {
                required property var modelData
                readonly property real px: timeline.xOf(modelData.t)
                Rectangle { x: parent.px; y: 14; width: 1; height: timeline.barHeight - 22; color: Theme.border }
                Text {
                    text: modelData.label
                    color: Theme.mutedForeground
                    font.family: Theme.font
                    font.pixelSize: 10
                    y: 0
                    x: parent.px < 20 ? parent.px : parent.px > track.width - 20 ? parent.px - width : parent.px - width / 2
                }
            }
        }

        // markers (bookmarks and events): a range is a band under the bar, a point a pin
        Repeater {
            model: timeline.markers
            delegate: Item {
                required property var modelData
                readonly property color tint: modelData.color ? modelData.color : Theme.primary
                readonly property bool isRange: modelData.width !== null && modelData.width !== undefined
                x: modelData.x * track.width
                Rectangle {
                    visible: parent.isRange
                    y: timeline.barHeight - 12
                    width: parent.isRange ? modelData.width * track.width : 0
                    height: 5
                    radius: 2
                    color: parent.tint
                    opacity: 0.85
                }
                Rectangle { visible: !parent.isRange; x: -1; y: 16; width: 2; height: timeline.barHeight - 22; color: parent.tint }
                Rectangle { visible: !parent.isRange; x: -3.5; y: timeline.barHeight - 10.5; width: 7; height: 7; radius: 3.5; color: parent.tint }
            }
        }

        // now
        Column {
            visible: timeline.now > timeline.viewStart && timeline.now < timeline.viewEnd
            x: timeline.xOf(timeline.now)
            y: 14
            spacing: 3
            Repeater {
                model: Math.ceil((timeline.barHeight - 18) / 6)
                Rectangle { width: 1; height: 3; color: Theme.info }
            }
        }

        // hover
        Rectangle {
            visible: timeline.hover >= 0
            x: timeline.xOf(timeline.hover)
            y: 14
            width: 1
            height: timeline.barHeight - 18
            color: Theme.alpha(Theme.foreground, 0.4)
        }

        // playhead (its knob grows while it can be / is being dragged)
        Item {
            objectName: "timelinePlayhead"
            visible: timeline.shownPlayhead >= timeline.viewStart && timeline.shownPlayhead <= timeline.viewEnd
            x: timeline.xOf(timeline.shownPlayhead)
            readonly property bool big: area.scrubbing || (timeline.hover >= 0 && area.containsMouse && area.overPlayhead)
            Rectangle { x: -1; y: 12; width: 2; height: timeline.barHeight - 12; color: Theme.warning }
            Rectangle {
                x: parent.big ? -6 : -4; y: parent.big ? 7 : 9
                width: parent.big ? 12 : 8; height: width; radius: width / 2; color: Theme.warning
            }
        }

        MouseArea {
            id: area
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: scrubbing || overPlayhead ? Qt.SizeHorCursor
                       : timeline.pannable ? (pressed ? Qt.ClosedHandCursor : Qt.OpenHandCursor) : Qt.PointingHandCursor

            property real pressX: 0
            property double pressStart: 0
            property bool moved: false
            property bool scrubbing: false
            property bool overPlayhead: false

            onPressed: mouse => {
                pressX = mouse.x; pressStart = timeline.viewStart; moved = false
                if (timeline.nearPlayhead(mouse.x)) {
                    scrubbing = true
                    scrubTimer.sent = -1
                    timeline.scrubTime = timeline.playhead
                    thumbTimer.stop()
                    timeline.thumbTime = -1
                    timeline.scrubStarted()
                }
            }
            onPositionChanged: mouse => {
                overPlayhead = timeline.nearPlayhead(mouse.x)
                if (scrubbing) {
                    timeline.scrubTime = timeline.clamp(timeline.timeAt(mouse.x), timeline.boundsStart, timeline.boundsEnd)
                    timeline.hover = timeline.scrubTime
                    return
                }
                timeline.hover = timeline.timeAt(mouse.x)
                timeline.hoverMarker = timeline.markerAt(mouse.x, mouse.y)
                if (!moved)
                    thumbTimer.restart()
                if (!pressed || !timeline.pannable)
                    return
                const dx = mouse.x - pressX
                if (Math.abs(dx) > 3 && !moved) {
                    moved = true
                    thumbTimer.stop()
                    timeline.thumbTime = -1
                }
                if (moved) {
                    const next = pressStart - dx / track.width * timeline.span
                    timeline.pan(timeline.clamp(next, timeline.boundsStart, timeline.boundsEnd - timeline.span))
                }
            }
            onReleased: mouse => {
                if (scrubbing) {
                    scrubbing = false
                    timeline.scrubEnded(timeline.scrubTime)
                    return
                }
                if (moved)
                    return
                const marker = timeline.markerAt(mouse.x, mouse.y)
                // a marker plays from its start (an event from its pre-event seconds: `seek_t`)
                const t = marker ? (marker.seek_t ?? marker.t) : timeline.timeAt(mouse.x)
                timeline.seek(timeline.clamp(t, timeline.boundsStart, timeline.boundsEnd))
            }
            onCanceled: if (scrubbing) { scrubbing = false; timeline.scrubEnded(timeline.scrubTime) }
            onExited: {
                timeline.hover = -1
                timeline.hoverMarker = null
                thumbTimer.stop()
                timeline.thumbTime = -1
            }
        }
    }

    // per-camera lanes (sync playback)
    Item {
        id: laneArea
        objectName: "timelineLanes"
        visible: timeline.lanes.length > 1
        Layout.fillWidth: true
        Layout.preferredHeight: visible ? timeline.lanes.length * (timeline.laneHeight + 8) : 0
        clip: true
        Repeater {
            model: timeline.lanes
            delegate: Item {
                id: lane
                required property var modelData
                required property int index
                readonly property color tint: timeline.laneColors[(modelData.index ?? index) % timeline.laneColors.length]
                y: index * (timeline.laneHeight + 8)
                width: laneArea.width
                height: timeline.laneHeight + 8
                Rectangle { y: 4; width: parent.width; height: timeline.laneHeight; radius: 2; color: Theme.muted; opacity: 0.6 }
                Repeater {
                    model: lane.modelData.ranges.filter(r => r.b > timeline.viewStart && r.a < timeline.viewEnd)
                    delegate: Rectangle {
                        required property var modelData
                        readonly property real x0: Math.max(0, timeline.xOf(modelData.a))
                        x: x0
                        y: 4
                        width: Math.max(1.5, timeline.xOf(Math.min(modelData.b, timeline.viewEnd)) - x0)
                        height: timeline.laneHeight
                        radius: 1
                        color: lane.tint
                    }
                }
                Text {
                    x: 4
                    anchors.verticalCenter: parent.verticalCenter
                    text: lane.modelData.name
                    color: Theme.foreground
                    style: Text.Outline
                    styleColor: Theme.background
                    font.family: Theme.font
                    font.pixelSize: 10
                }
            }
        }
        // playhead through the lanes
        Rectangle {
            visible: timeline.shownPlayhead >= timeline.viewStart && timeline.shownPlayhead <= timeline.viewEnd
            x: timeline.xOf(timeline.shownPlayhead) - 1
            width: 2
            height: parent.height
            color: Theme.warning
        }
        MouseArea {
            anchors.fill: parent
            cursorShape: Qt.PointingHandCursor
            onClicked: mouse => timeline.seek(timeline.clamp(timeline.timeAt(mouse.x), timeline.boundsStart, timeline.boundsEnd))
        }
    }

    RowLayout {
        Layout.fillWidth: true
        Text { text: Qt.formatDateTime(new Date(timeline.viewStart), "dd MMM HH:mm"); color: Theme.mutedForeground; font.family: Theme.font; font.pixelSize: 11 }
        Item { Layout.fillWidth: true }
        Text {
            text: timeline.hover < 0 ? "" : Qt.formatDateTime(new Date(timeline.hover), "HH:mm:ss")
                  + (timeline.hoverMarker ? "  ·  " + timeline.hoverMarker.label : "")
            elide: Text.ElideRight
            Layout.maximumWidth: track.width * 0.6
            color: Theme.mutedForeground
            font.family: Theme.font
            font.pixelSize: 11
        }
        Item { Layout.fillWidth: true }
        Text { text: Qt.formatDateTime(new Date(timeline.viewEnd), "dd MMM HH:mm"); color: Theme.mutedForeground; font.family: Theme.font; font.pixelSize: 11 }
    }

    // Hover preview. A Popup lives in the window overlay, so the track's clip and the page Card can't
    // cut it off (the bug the web client had); it sits just above the hover point, inside the window.
    Popup {
        id: thumbPopup
        readonly property bool wanted: !!timeline.thumb && !!timeline.thumb.url && timeline.hover >= 0
        readonly property point anchor: wanted && parent
            ? track.mapToItem(parent, timeline.xOf(timeline.hover), 0) : Qt.point(0, 0)
        parent: Overlay.overlay
        visible: wanted
        width: 168
        padding: 4
        modal: false
        focus: false
        closePolicy: Popup.NoAutoClose
        x: parent ? timeline.clamp(anchor.x - width / 2, 8, parent.width - width - 8) : 0
        y: anchor.y - height - 6
        background: Rectangle { color: Theme.card; radius: Theme.radiusSm + 2; border.color: Theme.border }
        contentItem: Column {
            spacing: 3
            Rectangle {
                width: 160
                height: 90
                radius: 3
                color: Theme.video
                clip: true
                Image {
                    id: thumbImage
                    anchors.fill: parent
                    source: thumbPopup.wanted ? timeline.thumb.url : ""
                    asynchronous: true
                    cache: true
                    fillMode: Image.PreserveAspectCrop
                    sourceSize.width: 240
                    visible: status === Image.Ready
                }
                Text {
                    anchors.centerIn: parent
                    visible: thumbImage.status !== Image.Ready
                    text: thumbImage.status === Image.Error ? "No preview" : "Loading…"
                    color: Theme.mutedForeground
                    font.family: Theme.font
                    font.pixelSize: 11
                }
            }
            Text {
                width: 160
                horizontalAlignment: Text.AlignHCenter
                text: thumbPopup.wanted ? Qt.formatDateTime(new Date(timeline.thumb.at), "HH:mm:ss") : ""
                color: Theme.mutedForeground
                font.family: Theme.font
                font.pixelSize: 11
            }
        }
    }
}
