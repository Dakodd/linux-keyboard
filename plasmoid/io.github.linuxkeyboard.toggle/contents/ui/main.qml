/*
 * Plasma 6 widget: click toggles the Linux Keyboard on-screen keyboard.
 * Middle click (or the expander in the system tray) opens the full menu.
 * The command path is substituted by install.sh / PKGBUILD.
 */
import QtQuick
import QtQuick.Layouts
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.components as PlasmaComponents3
import org.kde.kirigami as Kirigami
import org.kde.plasma.plasma5support as P5Support

PlasmoidItem {
    id: root

    readonly property string command: "@BIN@"

    preferredRepresentation: compactRepresentation
    toolTipMainText: i18n("On-screen keyboard")
    toolTipSubText: i18n("Click to show or hide. Middle click for more.")
    Plasmoid.icon: "input-keyboard-virtual"

    P5Support.DataSource {
        id: executable
        engine: "executable"
        connectedSources: []
        onNewData: (sourceName, data) => disconnectSource(sourceName)
    }

    function run(args) {
        executable.connectSource(root.command + " " + args)
    }

    compactRepresentation: MouseArea {
        id: compact
        hoverEnabled: true
        acceptedButtons: Qt.LeftButton | Qt.MiddleButton
        onClicked: mouse => {
            if (mouse.button === Qt.MiddleButton) {
                root.expanded = !root.expanded
            } else {
                root.run("toggle")
            }
        }
        Kirigami.Icon {
            anchors.fill: parent
            source: Plasmoid.icon
            active: compact.containsMouse
        }
    }

    fullRepresentation: ColumnLayout {
        Layout.minimumWidth: Kirigami.Units.gridUnit * 12
        spacing: Kirigami.Units.smallSpacing

        PlasmaComponents3.Button {
            Layout.fillWidth: true
            icon.name: "input-keyboard-virtual"
            text: i18n("Show / hide keyboard")
            onClicked: root.run("toggle")
        }
        PlasmaComponents3.Button {
            Layout.fillWidth: true
            icon.name: "window-duplicate"
            text: i18n("Floating window")
            onClicked: root.run("float")
        }
        PlasmaComponents3.Button {
            Layout.fillWidth: true
            icon.name: "go-bottom"
            text: i18n("Dock to screen edge")
            onClicked: root.run("dock")
        }
        PlasmaComponents3.Button {
            Layout.fillWidth: true
            icon.name: "preferences-desktop-locale"
            text: i18n("Next language")
            onClicked: root.run("lang next")
        }
        PlasmaComponents3.Button {
            Layout.fillWidth: true
            icon.name: "configure"
            text: i18n("Keyboard settings…")
            onClicked: root.run("settings")
        }
    }

    Plasmoid.contextualActions: [
        PlasmaCore.Action {
            text: i18n("Show / hide keyboard")
            icon.name: "input-keyboard-virtual"
            onTriggered: root.run("toggle")
        },
        PlasmaCore.Action {
            text: i18n("Floating window")
            icon.name: "window-duplicate"
            onTriggered: root.run("float")
        },
        PlasmaCore.Action {
            text: i18n("Dock to screen edge")
            icon.name: "go-bottom"
            onTriggered: root.run("dock")
        },
        PlasmaCore.Action {
            text: i18n("Keyboard settings…")
            icon.name: "configure"
            onTriggered: root.run("settings")
        }
    ]
}
