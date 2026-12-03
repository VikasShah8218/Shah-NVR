import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import App
import "../../theme"
import "../../components"

// Port of nvr_client/src/features/hierarchy/LocationsPage.tsx (docs/ESSI-Service-doc/21_HIERARCHY_DESKTOP_PLAN.md):
// the location tree on the left (lazy: ManageLocations) with search, the selected location on the right (level,
// breadcrumb, code, point, fields, counts, the cameras there). Levels / Import / Export / Add in the header.
// Router.go("locations", id) opens a location.
Item {
    id: root
    objectName: "locationsPage"

    readonly property var detail: Locations.detail
    readonly property var cams: Locations.locationCameras
    readonly property bool manage: Auth.allowed["20"] === true
    readonly property var levels: Locations.levels
    property int revealedId: 0
    property int pendingEditId: 0

    // a tree row or a detail, as the shape the dialogs read (snake_case like the API)
    function ref(n) {
        return {
            id: n.id, name: n.name, code: n.code ?? "", depth: n.depth ?? 0,
            parent_id: n.parent_id ?? n.parentId ?? 0, path_label: n.path_label ?? n.pathLabel ?? n.name,
            level_name: n.level_name ?? n.levelName ?? "", child_nodes: n.child_nodes ?? n.childNodes ?? 0,
            cameras_total: n.cameras_total ?? n.camerasTotal ?? 0, is_leaf_level: n.is_leaf_level ?? n.isLeafLevel ?? false
        }
    }
    function levelAt(depth) { return root.levels.find(lv => lv.depth === depth) }
    function editNode(n) {
        if (root.detail.id === n.id) {
            formDialog.openEdit(root.detail)
        } else {  // a tree row has no point / fields: open the form when its detail arrives
            root.pendingEditId = n.id
            Locations.select(n.id)
        }
    }

    function openFromRouter() {
        if (Router.page === "locations" && Router.id > 0)
            Locations.select(Router.id)
    }

    Component.onCompleted: {
        ManageLocations.setActive(true)
        Locations.setActive(true)
        if (Router.id > 0)
            Locations.select(Router.id)
    }
    Component.onDestruction: {
        ManageLocations.setActive(false)
        Locations.setActive(false)
        ManageLocations.resetSearch()
    }
    Connections {
        target: Router
        function onChanged() { root.openFromRouter() }
    }
    Connections {
        target: Locations
        function onChanged() {
            const d = root.detail
            if (d.id && d.path && d.id !== root.revealedId) {
                root.revealedId = d.id
                ManageLocations.reveal(d.path)
            }
            if (d.id && d.id === root.pendingEditId) {
                root.pendingEditId = 0
                formDialog.openEdit(d)
            }
        }
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: Theme.pagePadding
        spacing: 14

        PageHeader {
            Layout.fillWidth: true
            title: "Locations"
            description: Locations.hasLevels ? "Where cameras are: " + Locations.levelsLabel
                                             : "Define this site's location levels, then place cameras on them."
            AppButton {
                visible: root.manage
                objectName: "levelsButton"
                text: "Levels"; iconName: "settings"; variant: "outline"
                onClicked: schemaDialog.openDialog()
            }
            AppButton {
                id: importButton
                visible: root.manage && Locations.hasLevels
                objectName: "importButton"
                text: "Import"; iconName: "upload"; variant: "outline"
                onClicked: importMenu.popup(importButton, 0, importButton.height + 4)
            }
            AppButton {
                id: exportButton
                visible: root.manage && Locations.hasLevels
                objectName: "exportButton"
                text: "Export"; iconName: "download"; variant: "outline"
                onClicked: exportMenu.popup(exportButton, 0, exportButton.height + 4)
            }
            AppButton {
                visible: root.manage && Locations.hasLevels
                objectName: "addTopLocationButton"
                text: "Add " + (root.levels.length ? root.levels[0].name.toLowerCase() : "")
                iconName: "plus"
                onClicked: formDialog.openCreate(null, 0)
            }
        }

        ErrorState { visible: Locations.error !== ""; text: Locations.error; Layout.fillWidth: true }
        EmptyState {
            visible: Locations.schemaLoaded && !Locations.hasLevels
            Layout.fillWidth: true
            iconName: "map-pinned"
            title: "No location hierarchy yet"
            text: root.manage ? "Click Levels and pick a template (ESSI, Building, City) or upload your own."
                              : "An administrator sets it up."
        }

        RowLayout {
            visible: Locations.hasLevels
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 16

            // ============================================================ tree + search
            Rectangle {
                Layout.preferredWidth: 360
                Layout.fillHeight: true
                radius: Theme.radiusLg
                color: Theme.card
                border.color: Theme.border

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 10
                    spacing: 6
                    AppInput {
                        id: treeSearch
                        objectName: "locationSearch"
                        Layout.fillWidth: true
                        iconName: "search"
                        placeholderText: "Search name or code"
                        onTextChanged: ManageLocations.setSearch(text)
                    }
                    AppText {
                        Layout.fillWidth: true
                        variant: "small"
                        text: (Locations.schema.nodes || 0) + " locations · " + (Locations.schema.placed_cameras || 0) + " cameras placed"
                    }
                    LocationTree {
                        objectName: "manageLocationTree"
                        visible: !ManageLocations.searching
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        store: ManageLocations
                        selectable: true
                        showMenu: root.manage
                        selectedId: Locations.nodeId
                        emptyText: root.manage ? "No locations yet: add one or import a CSV." : "No locations yet."
                        onLocationClicked: row => Locations.select(row.id)
                        onLocationMenu: (row, anchor) => nodeMenu.openFor(root.ref(row), anchor)
                    }
                    ListView {
                        id: hits
                        objectName: "locationSearchResults"
                        visible: ManageLocations.searching
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        clip: true
                        model: ManageLocations.searchModel
                        ScrollBar.vertical: AppScrollBar {}
                        delegate: Rectangle {
                            id: hit
                            required property var model
                            width: hits.width
                            height: 44
                            radius: Theme.radiusSm
                            color: model.id === Locations.nodeId ? Theme.accent : hitArea.containsMouse ? Theme.alpha(Theme.accent, 0.7) : "transparent"
                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 8
                                anchors.rightMargin: 8
                                spacing: 8
                                Icon { name: "map-pin"; size: 15; color: Theme.alpha(Theme.primary, 0.85); Layout.alignment: Qt.AlignTop; Layout.topMargin: 6 }
                                ColumnLayout {
                                    spacing: 1
                                    Layout.fillWidth: true
                                    AppText { text: hit.model.name; Layout.fillWidth: true }
                                    AppText { text: hit.model.pathLabel; variant: "small"; Layout.fillWidth: true }
                                }
                                AppText { text: hit.model.levelName.toUpperCase(); font.pixelSize: 9; color: Theme.mutedForeground }
                            }
                            MouseArea {
                                id: hitArea
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: Locations.select(hit.model.id)
                            }
                        }
                        AppText {
                            visible: ManageLocations.searching && ManageLocations.searchTotal === 0 && hits.count === 0
                            text: "No locations match."
                            variant: "muted"
                            x: 8
                            y: 8
                        }
                    }
                }
            }

            // ============================================================ the selected location
            PageScroll {
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.topMargin: -Theme.pagePadding
                Layout.rightMargin: -Theme.pagePadding
                Layout.bottomMargin: -Theme.pagePadding

                Card {
                    visible: Locations.nodeId === 0
                    Layout.fillWidth: true
                    AppText { text: "Select a location to see its details and cameras."; variant: "muted" }
                }
                EmptyState {
                    visible: Locations.nodeId > 0 && Locations.missing
                    iconName: "map-pin"
                    title: "Location not found"
                    text: "It was deleted. Choose another location on the left."
                }

                // ---------------------------------------------------- detail
                Card {
                    visible: Locations.nodeId > 0 && !Locations.missing && !!root.detail.id
                    Layout.fillWidth: true
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 12
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 2
                            AppText { text: (root.detail.level_name ?? "").toUpperCase(); font.pixelSize: 10; color: Theme.mutedForeground }
                            AppText { objectName: "locationTitle"; text: root.detail.name ?? ""; variant: "title"; Layout.fillWidth: true }
                            Flow {
                                Layout.fillWidth: true
                                spacing: 4
                                Repeater {
                                    model: root.detail.breadcrumb ?? []
                                    delegate: Row {
                                        required property var modelData
                                        spacing: 4
                                        LinkText {
                                            text: modelData.name
                                            variant: "small"
                                            color: hovered ? Theme.primary : Theme.mutedForeground
                                            onActivated: Locations.select(modelData.id)
                                        }
                                        Icon { name: "chevron-right"; size: 12; color: Theme.mutedForeground; anchors.verticalCenter: parent.verticalCenter }
                                    }
                                }
                                AppText { text: root.detail.name ?? ""; variant: "small" }
                            }
                        }
                        Row {
                            visible: root.manage
                            spacing: 6
                            Layout.alignment: Qt.AlignTop
                            AppButton {
                                visible: !root.detail.is_leaf_level && !!root.levelAt((root.detail.depth ?? 0) + 1)
                                text: "Add " + ((root.levelAt((root.detail.depth ?? 0) + 1) || {}).name || "").toLowerCase()
                                iconName: "plus"; size: "sm"; variant: "outline"
                                onClicked: formDialog.openCreate(root.ref(root.detail), (root.detail.depth ?? 0) + 1)
                            }
                            AppButton {
                                objectName: "editLocationButton"
                                text: "Edit"; iconName: "pencil"; size: "sm"; variant: "outline"
                                onClicked: formDialog.openEdit(root.detail)
                            }
                            AppButton {
                                text: "Delete"; iconName: "trash-2"; size: "sm"; variant: "outline"
                                onClicked: deleteDialog.openFor(root.ref(root.detail))
                            }
                        }
                    }
                    GridLayout {
                        Layout.fillWidth: true
                        columns: 2
                        columnSpacing: 32
                        rowSpacing: 0
                        FieldRow { visible: !!root.detail.code; label: "Code"; value: root.detail.code ?? ""; Layout.fillWidth: true }
                        FieldRow {
                            objectName: "locationPosition"
                            visible: root.detail.lat !== null && root.detail.lat !== undefined
                            label: "Position"
                            value: visible ? Number(root.detail.lat).toFixed(6) + ", " + Number(root.detail.lon).toFixed(6) : ""
                            Layout.fillWidth: true
                        }
                        Repeater {
                            model: Object.keys(root.detail.attrs ?? {})
                            delegate: FieldRow {
                                required property var modelData
                                readonly property var level: root.levelAt(root.detail.depth ?? 0) || {}
                                label: ((level.fields || []).find(f => f.key === modelData) || {}).label || modelData
                                value: String(root.detail.attrs[modelData])
                                Layout.fillWidth: true
                            }
                        }
                        FieldRow { label: "Locations below"; value: String(root.detail.child_nodes ?? 0); Layout.fillWidth: true }
                        FieldRow {
                            objectName: "locationCameraCounts"
                            label: "Cameras"
                            value: (root.detail.cameras_direct ?? 0) + " here · " + (root.detail.cameras_total ?? 0) + " with everything below"
                            Layout.fillWidth: true
                        }
                    }
                }

                // ---------------------------------------------------- cameras there
                Card {
                    visible: Locations.nodeId > 0 && !Locations.missing && !!root.detail.id
                    Layout.fillWidth: true
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        AppText { text: "Cameras"; font.weight: Font.Medium }
                        AppSwitch {
                            objectName: "onlyHereSwitch"
                            checked: root.cams.direct
                            text: "Only on this " + (root.detail.level_name ?? "location").toLowerCase()
                            onToggled: root.cams.setDirect(checked)
                        }
                        Item { Layout.fillWidth: true }
                        AppInput {
                            Layout.preferredWidth: 220
                            iconName: "search"
                            placeholderText: "Search cameras"
                            text: root.cams.search
                            onTextChanged: root.cams.setSearch(text)
                        }
                        AppButton {
                            visible: root.manage
                            objectName: "placeCamerasButton"
                            text: "Place cameras here"; iconName: "plus"; size: "sm"
                            onClicked: placeDialog.openFor(root.detail)
                        }
                    }
                    AppText {
                        visible: !root.cams.loading && root.cams.total === 0
                        text: root.cams.query !== "" ? "No cameras match." : "No cameras."
                        variant: "muted"
                    }
                    ColumnLayout {
                        visible: root.cams.listModel.count > 0
                        Layout.fillWidth: true
                        spacing: 0
                        TableHeader {
                            columns: [{ title: "Camera", width: 0 }, { title: "Location", width: 320 },
                                      { title: "", width: root.manage ? 40 : 0 }]
                        }
                        Repeater {
                            model: root.cams.listModel
                            delegate: TableRow {
                                id: camRow
                                required property var model
                                RowLayout {
                                    spacing: 8
                                    Layout.fillWidth: true
                                    StatusDot { status: camRow.model.status }
                                    LinkText {
                                        text: camRow.model.name
                                        font.weight: Font.Medium
                                        onActivated: Router.go("camera", camRow.model.id)
                                    }
                                    AppText { text: "#" + camRow.model.id; variant: "small"; Layout.fillWidth: true }
                                }
                                AppText { text: camRow.model.location_path ?? ""; variant: "small"; Layout.preferredWidth: 320 }
                                AppButton {
                                    visible: root.manage
                                    variant: "ghost"; size: "icon"; iconName: "x"
                                    tip: "Take " + camRow.model.name + " off its location"
                                    Layout.preferredWidth: 40
                                    onClicked: Locations.removeCamera(camRow.model.id)
                                }
                            }
                        }
                    }
                    Pager { visible: root.cams.total > 0; Layout.fillWidth: true; store: root.cams; sizes: [25, 50, 100] }
                }
            }
        }
    }

    AppMenu {
        id: nodeMenu
        property var node: ({})
        readonly property var nextLevel: root.levelAt((node.depth ?? 0) + 1)
        function openFor(n, button) {
            node = n
            popup(button, button.width - width, button.height + 4)
        }
        AppMenuItem {
            visible: !nodeMenu.node.is_leaf_level && !!nodeMenu.nextLevel
            height: visible ? implicitHeight : 0
            text: "Add " + ((nodeMenu.nextLevel || {}).name || "").toLowerCase()
            iconName: "plus"
            onTriggered: formDialog.openCreate(nodeMenu.node, (nodeMenu.node.depth ?? 0) + 1)
        }
        AppMenuItem { text: "Edit"; iconName: "pencil"; onTriggered: root.editNode(nodeMenu.node) }
        AppMenuItem { text: "Place cameras here"; iconName: "camera"; onTriggered: placeDialog.openFor(nodeMenu.node) }
        MenuSeparator {}
        AppMenuItem { text: "Delete"; iconName: "trash-2"; danger: true; onTriggered: deleteDialog.openFor(nodeMenu.node) }
    }
    AppMenu {
        id: importMenu
        AppMenuItem { objectName: "importNodesItem"; text: "Locations (CSV)"; iconName: "map-pin"; onTriggered: importDialog.openFor("nodes") }
        AppMenuItem { text: "Camera locations (CSV)"; iconName: "camera"; onTriggered: importDialog.openFor("placements") }
    }
    AppMenu {
        id: exportMenu
        AppMenuItem { objectName: "exportNodesItem"; text: "Locations (CSV)"; iconName: "map-pin"; onTriggered: Locations.exportCsv("nodes") }
        AppMenuItem { text: "Camera locations, every camera (CSV)"; iconName: "camera"; onTriggered: Locations.exportCsv("placements") }
    }

    SchemaDialog { id: schemaDialog; objectName: "schemaDialog" }
    LocationFormDialog { id: formDialog; objectName: "locationFormDialog" }
    DeleteLocationDialog { id: deleteDialog; objectName: "deleteLocationDialog" }
    ImportDialog { id: importDialog; objectName: "importDialog" }
    PlaceCamerasDialog { id: placeDialog; objectName: "placeCamerasDialog" }
}
