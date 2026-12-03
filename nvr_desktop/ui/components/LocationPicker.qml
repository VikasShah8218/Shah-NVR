import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import App
import "../theme"

// Location select (port of the web LocationPicker; docs/ESSI-Service-doc/21_HIERARCHY_DESKTOP_PLAN.md): a lazy tree
// plus server-side search by name or code, optionally on one level. Any level can be picked. Location id 0 = none
// (`noneLabel`, e.g. "No location" / "Any location").
//   LocationPicker { value: nodeId; label: pathLabel; noneLabel: "No location"; onPicked: (id, label) => ... }
AppButton {
    id: root

    property int value: 0
    property string label: ""         // path label of `value` (the caller keeps it from the pick)
    property string noneLabel: ""
    property string placeholder: "Select location"
    signal picked(int nodeId, string pathLabel)

    function pick(id, pathLabel) {
        popup.close()
        root.picked(id, pathLabel)
    }

    variant: "outline"
    implicitWidth: 224
    onClicked: popup.open()

    RowLayout {
        anchors.fill: parent
        anchors.leftMargin: 12
        anchors.rightMargin: 10
        spacing: 8
        Icon { visible: root.value > 0; name: "map-pin"; size: 14; color: Theme.alpha(Theme.primary, 0.85) }
        AppText {
            objectName: "locationPickerLabel"
            text: root.value > 0 ? (root.label !== "" ? root.label : "Location #" + root.value)
                                 : root.noneLabel !== "" ? root.noneLabel : root.placeholder
            color: root.value > 0 || root.noneLabel !== "" ? Theme.foreground : Theme.mutedForeground
            Layout.fillWidth: true
        }
        Icon { name: "chevron-down"; size: 16; color: Theme.mutedForeground }
    }

    Popup {
        id: popup
        y: root.height + 4
        width: Math.max(root.width, 380)
        height: 420
        padding: 8
        background: Rectangle { color: Theme.popover; radius: Theme.radius; border.color: Theme.border }
        onAboutToShow: {
            PickerLocations.resetSearch()
            PickerLocations.collapseAll()
            PickerLocations.setActive(true)
            search.text = ""
            levelSelect.value = ""
        }
        onOpened: search.forceActiveFocus()
        onClosed: PickerLocations.setActive(false)

        ColumnLayout {
            anchors.fill: parent
            spacing: 6
            AppText {
                visible: !Locations.hasLevels
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                elide: Text.ElideNone
                variant: "muted"
                text: "No location hierarchy yet. Set it up on the Locations page."
            }
            RowLayout {
                visible: Locations.hasLevels
                Layout.fillWidth: true
                spacing: 6
                AppInput {
                    id: search
                    objectName: "locationPickerSearch"
                    Layout.fillWidth: true
                    iconName: "search"
                    placeholderText: "Search name or code"
                    onTextChanged: PickerLocations.setSearch(text)
                }
                AppSelect {
                    id: levelSelect
                    implicitWidth: 120
                    value: ""
                    options: [{ value: "", label: "All levels" }].concat(
                        Locations.levels.map(lv => ({ value: lv.key, label: lv.name })))
                    onPicked: v => { value = v; PickerLocations.setSearchLevel(v) }
                }
            }
            Rectangle {
                visible: Locations.hasLevels && root.noneLabel !== "" && !PickerLocations.searching
                Layout.fillWidth: true
                implicitHeight: 32
                radius: Theme.radiusSm
                color: root.value === 0 ? Theme.accent : noneArea.containsMouse ? Theme.alpha(Theme.accent, 0.7) : "transparent"
                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 8
                    spacing: 8
                    Icon { name: "inbox"; size: 15; color: Theme.mutedForeground }
                    AppText { text: root.noneLabel; font.italic: true; Layout.fillWidth: true }
                }
                MouseArea {
                    id: noneArea
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: root.pick(0, "")
                }
            }
            LocationTree {
                visible: Locations.hasLevels && !PickerLocations.searching
                Layout.fillWidth: true
                Layout.fillHeight: true
                store: PickerLocations
                selectable: true
                selectedId: root.value
                onLocationClicked: row => root.pick(row.id, row.pathLabel)
            }
            ListView {
                id: results
                visible: Locations.hasLevels && PickerLocations.searching
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                model: PickerLocations.searchModel
                ScrollBar.vertical: AppScrollBar {}
                delegate: Rectangle {
                    id: result
                    required property var model
                    width: results.width
                    height: 44
                    radius: Theme.radiusSm
                    color: model.id === root.value ? Theme.accent : resultArea.containsMouse ? Theme.alpha(Theme.accent, 0.7) : "transparent"
                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 8
                        anchors.rightMargin: 8
                        spacing: 8
                        Icon { name: "map-pin"; size: 15; color: Theme.alpha(Theme.primary, 0.85); Layout.alignment: Qt.AlignTop; Layout.topMargin: 6 }
                        ColumnLayout {
                            spacing: 1
                            Layout.fillWidth: true
                            AppText {
                                text: result.model.name + (result.model.code && result.model.code !== result.model.name
                                                           ? "  ·  " + result.model.code : "")
                                Layout.fillWidth: true
                            }
                            AppText { text: result.model.pathLabel; variant: "small"; Layout.fillWidth: true }
                        }
                        AppText {
                            text: result.model.levelName.toUpperCase()
                            font.pixelSize: 9
                            color: Theme.mutedForeground
                        }
                    }
                    MouseArea {
                        id: resultArea
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: root.pick(result.model.id, result.model.pathLabel)
                    }
                }
                footer: AppText {
                    visible: PickerLocations.searchTotal > results.count
                    width: results.width
                    height: visible ? 24 : 0
                    text: results.count + " of " + PickerLocations.searchTotal + " shown: type more to narrow down."
                    variant: "small"
                }
                AppText {
                    visible: PickerLocations.searching && PickerLocations.searchTotal === 0 && results.count === 0
                    text: "No locations match."
                    variant: "muted"
                    x: 8
                    y: 8
                }
            }
        }
    }
}
