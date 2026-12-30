import QtQuick
import QtQuick.Layouts
import App
import "../theme"
import "../components"

// Left navigation (port of AppLayout.tsx sidebar). Collapses to icons; the state is remembered.
Rectangle {
    id: sidebar

    readonly property bool collapsed: Prefs.sidebarCollapsed
    readonly property var items: [
        { page: "dashboard", label: "Dashboard", icon: "gauge" },
        { page: "live", label: "Live View", icon: "monitor-play" },
        { page: "playback", label: "Playback", icon: "history" },
        { page: "exports", label: "Exports", icon: "file-archive" },
        { page: "events", label: "Events", icon: "zap" },
        { page: "cameras", label: "Cameras", icon: "camera" },
        { page: "groups", label: "Groups", icon: "folder-tree" },
        { page: "map", label: "Map", icon: "earth" },
        { page: "locations", label: "Locations", icon: "map-pinned" },
        { page: "schedules", label: "Schedules", icon: "calendar-clock" },
        { page: "discover", label: "Discover", icon: "search" },
        { page: "nodes", label: "Media Nodes", icon: "server" },
        { page: "assignments", label: "Assignments", icon: "arrow-left-right" },
        { page: "access", label: "Access", icon: "key-round" },
        { page: "apiclients", label: "API clients", icon: "plug" },
        { page: "extvideo", label: "External videos", icon: "film" },
        { page: "field", label: "Field streams", icon: "smartphone" },
        { page: "audit", label: "Audit log", icon: "scroll-text" },
        { page: "settings", label: "Settings", icon: "settings" }
    ]
    // detail pages highlight their parent section
    readonly property string section: Router.page === "camera" ? "cameras" : Router.page === "node" ? "nodes" : Router.page

    implicitWidth: collapsed ? 64 : 224
    color: Theme.sidebar
    Behavior on implicitWidth { NumberAnimation { duration: 160 } }

    Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: Theme.sidebarAccent }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        // brand
        RowLayout {
            Layout.fillWidth: true
            Layout.preferredHeight: 56
            Layout.leftMargin: 16
            spacing: 10
            Item {
                width: 32
                height: 32
                Image {
                    anchors.centerIn: parent
                    width: 32
                    height: 32
                    source: ProductLogo
                    fillMode: Image.PreserveAspectFit
                    smooth: true
                    mipmap: true
                    sourceSize.width: 48
                    sourceSize.height: 48
                }
            }
            AppText {
                visible: !sidebar.collapsed
                text: ProductName
                font.pixelSize: Theme.textBase
                font.weight: Font.DemiBold
                Layout.fillWidth: true
            }
        }

        // navigation
        ColumnLayout {
            Layout.fillWidth: true
            Layout.margins: 8
            spacing: 4
            Repeater {
                model: sidebar.items
                delegate: Rectangle {
                    required property var modelData
                    readonly property bool active: sidebar.section === modelData.page

                    visible: Auth.pages[modelData.page] === true  // only pages the user's role allows
                    objectName: "nav-" + modelData.page
                    Layout.fillWidth: true
                    implicitHeight: 36
                    radius: Theme.radiusSm + 2
                    color: active ? Theme.sidebarAccent : area.containsMouse ? Theme.alpha(Theme.sidebarAccent, 0.6) : "transparent"

                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: sidebar.collapsed ? 0 : 12
                        spacing: 12
                        Item { visible: sidebar.collapsed; Layout.fillWidth: true }
                        Icon {
                            name: modelData.icon
                            size: 18
                            color: active ? Theme.primary : Theme.sidebarForeground
                        }
                        AppText {
                            visible: !sidebar.collapsed
                            text: modelData.label
                            color: active ? Theme.primary : Theme.sidebarForeground
                            font.weight: active ? Font.Medium : Font.Normal
                            Layout.fillWidth: true
                        }
                        Item { visible: sidebar.collapsed; Layout.fillWidth: true }
                    }
                    MouseArea {
                        id: area
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: Router.go(modelData.page)
                    }
                    AppToolTip {
                        visible: sidebar.collapsed && area.containsMouse
                        text: modelData.label
                        x: parent.width + 8
                        y: (parent.height - height) / 2
                    }
                }
            }
        }

        Item { Layout.fillHeight: true }

        AppButton {
            Layout.fillWidth: true
            Layout.margins: 8
            variant: "ghost"
            size: "sm"
            iconName: sidebar.collapsed ? "panel-left-open" : "panel-left-close"
            text: sidebar.collapsed ? "" : "Collapse"
            onClicked: Prefs.sidebarCollapsed = !Prefs.sidebarCollapsed
        }
        AppText {
            objectName: "appVersion"
            visible: !sidebar.collapsed
            text: About.appVersion
            variant: "small"
            horizontalAlignment: Text.AlignHCenter
            Layout.fillWidth: true
            Layout.bottomMargin: 8
        }
    }
}
