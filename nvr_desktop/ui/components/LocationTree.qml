import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../theme"

// Lazy location tree (port of nvr_client LocationTree.tsx; docs/ESSI-Service-doc/21_HIERARCHY_DESKTOP_PLAN.md).
// `store` is a LocationTreeStore singleton (LiveLocations, ManageLocations, PickerLocations): a flat list of the
// visible rows (location / camera / "more" / "loading") with a `depth`; each location loads its children only when
// it is expanded. Level names come from the deployment's schema ("District", "Pole"...).
//   LocationTree { store: LiveLocations; showActions: true; onCameraClicked: row => Live.place(row.id) }
ListView {
    id: tree

    property var store
    property int selectedId: 0
    property bool selectable: false      // a click on a location selects it (management, pickers); else it expands
    property bool showActions: false     // ▶ play button on location rows (live)
    property bool showMenu: false        // ⋯ menu button on location rows (management)
    property bool dragItems: false       // cameras and locations can be dragged (needs dragGhost + dragRoot)
    property var onView: []              // camera ids on the live grid ("on view" badge)
    property Item dragGhost: null
    property Item dragRoot: null
    property string emptyText: "No locations yet."

    signal locationClicked(var row)
    signal cameraClicked(var row)
    signal playLocation(var row)
    signal locationMenu(var row, Item anchor)

    clip: true
    boundsBehavior: Flickable.StopAtBounds
    model: store ? store.listModel : null
    ScrollBar.vertical: AppScrollBar {}

    delegate: Rectangle {
        id: row
        required property var model
        readonly property string kind: model.kind
        readonly property bool isNode: kind === "location"
        readonly property bool isCamera: kind === "camera"
        readonly property bool off: isCamera && !model.enabled
        readonly property bool selected: isNode && model.id === tree.selectedId
        readonly property bool clickable: !off && (isNode || isCamera || kind === "more")

        width: ListView.view.width
        height: isNode || isCamera ? 32 : 28
        radius: Theme.radiusSm
        color: selected ? Theme.accent : hover.hovered && clickable ? Theme.alpha(Theme.accent, 0.7) : "transparent"
        opacity: off ? 0.45 : 1

        HoverHandler { id: hover }

        MouseArea {
            anchors.fill: parent
            enabled: row.clickable
            cursorShape: Qt.PointingHandCursor
            drag.target: tree.dragItems && tree.dragGhost && (row.isCamera || (row.isNode && row.model.camerasTotal > 0))
                         ? tree.dragGhost : null
            drag.threshold: 6
            onPressed: mouse => {
                if (tree.dragItems && tree.dragGhost && (row.isCamera || row.isNode)) {
                    tree.dragGhost.payload = { id: row.model.id, name: row.model.name, path: row.model.path }
                    tree.dragGhost.begin(row.isNode ? "location" : "camera", row.model.id, row.model.name,
                                         row.mapToItem(tree.dragRoot, mouse.x, mouse.y))
                }
            }
            drag.onActiveChanged: {
                if (!tree.dragGhost)
                    return
                if (!drag.active)
                    tree.dragGhost.Drag.drop()
                tree.dragGhost.dragging = drag.active
            }
            onClicked: {
                if (row.kind === "more")
                    tree.store.loadMore(row.model.listKey)
                else if (row.isCamera)
                    tree.cameraClicked(row.model)
                else if (row.isNode)
                    tree.selectable || !row.model.expandable ? tree.locationClicked(row.model)
                                                              : tree.store.toggle("loc-" + row.model.id)
            }
            onDoubleClicked: if (row.isNode && tree.selectable && row.model.expandable) tree.store.toggle("loc-" + row.model.id)
        }

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: row.model.depth * 14 + (row.isNode ? 2 : 14)
            anchors.rightMargin: 6
            spacing: 6

            Item {
                visible: row.isNode
                implicitWidth: 20
                implicitHeight: 20
                Icon {
                    anchors.centerIn: parent
                    visible: row.model.expandable
                    name: row.model.expanded ? "chevron-down" : "chevron-right"
                    size: 14
                    color: chevronArea.containsMouse ? Theme.foreground : Theme.mutedForeground
                }
                MouseArea {
                    id: chevronArea
                    anchors.fill: parent
                    enabled: row.model.expandable
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: tree.store.toggle("loc-" + row.model.id)
                }
            }
            Icon { visible: row.isNode; name: "map-pin"; size: 15; color: Theme.alpha(Theme.primary, 0.85) }
            StatusDot { visible: row.isCamera; status: row.model.status }
            Spinner { visible: row.kind === "loading" || (row.kind === "more" && row.model.busy); size: 13 }
            Icon { visible: row.kind === "error"; name: "circle-alert"; size: 13; color: Theme.danger }
            AppText {
                text: row.model.name
                Layout.fillWidth: !codeText.visible
                Layout.maximumWidth: implicitWidth
                Layout.minimumWidth: 20
                variant: row.isNode || row.isCamera ? "body" : "small"
                color: row.kind === "loading" || row.kind === "empty" ? Theme.mutedForeground
                     : row.kind === "error" ? Theme.danger
                     : row.kind === "more" && hover.hovered ? Theme.foreground
                     : row.kind === "more" ? Theme.mutedForeground : Theme.foreground
                font.weight: row.selected ? Font.Medium : Font.Normal
            }
            AppText {
                id: codeText
                visible: row.isNode && row.model.code !== "" && row.model.code !== row.model.name
                text: row.model.code
                font.pixelSize: 11
                color: Theme.mutedForeground
            }
            Item { Layout.fillWidth: true; visible: codeText.visible || !row.isNode }
            AppText {
                visible: row.isCamera && tree.onView.includes(row.model.id)
                text: "on view"
                color: Theme.primary
                font.pixelSize: 10
            }
            AppButton {
                visible: row.isNode && tree.showActions && hover.hovered
                variant: "ghost"; size: "icon"; iconName: "play"; implicitHeight: 24
                tip: "Play " + row.model.name + " on the grid"
                enabled: row.model.camerasTotal > 0
                onClicked: tree.playLocation(row.model)
            }
            AppButton {
                id: menuButton
                visible: row.isNode && tree.showMenu && (hover.hovered || row.selected)
                variant: "ghost"; size: "icon"; iconName: "ellipsis"; implicitHeight: 24
                onClicked: tree.locationMenu(row.model, menuButton)
            }
            AppText {
                visible: row.isNode && tree.width > 260
                text: row.model.levelName.toUpperCase()
                font.pixelSize: 9
                font.letterSpacing: 0.5
                color: Theme.alpha(Theme.mutedForeground, 0.8)
            }
            AppText {
                visible: row.isNode && row.model.camerasTotal > 0
                text: row.model.camerasTotal
                font.pixelSize: 11
                color: Theme.mutedForeground
                AppToolTip { visible: countHover.hovered; text: "cameras here and below" }
                HoverHandler { id: countHover }
            }
        }
    }
}
