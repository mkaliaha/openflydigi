// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
//
// SPDX-License-Identifier: GPL-3.0-or-later

// Every Flydigi device attached, and which pad and dock the window is showing.
//
// This is the page that makes the selection visible. The picker in the sidebar
// is the quick way to change it; this is where you can see *why* you would --
// two pads that both call themselves Apex 5 are told apart here by their uid,
// their node and whatever they have been nicknamed.

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Dialogs as Dialogs
import QtQuick.Layouts
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami
import Apex5
import "../components"

Kirigami.ScrollablePage {
    id: page
    title: "Devices"

    ProfileLibraryDialog { id: library }
    VaderLibraryDialog { id: vaderLibrary }

    Dialogs.FileDialog {
        id: snapshotFile
        property string uid
        title: "Save Vader 5 Pro diagnostics to a new file"
        fileMode: Dialogs.FileDialog.SaveFile
        nameFilters: ["JSON files (*.json)"]
        defaultSuffix: "json"
        onAccepted: App.devices.exportSnapshot(uid, selectedFile)
    }

    actions: [
        Kirigami.Action {
            objectName: "offlineLibrary"
            text: "Apex 6 profile library"
            icon.name: "folder-open"
            onTriggered: library.open()
        },
        Kirigami.Action {
            objectName: "offlineVaderLibrary"
            text: "Vader 5 Pro profile library"
            icon.name: "folder-open"
            onTriggered: vaderLibrary.open()
        },
        Kirigami.Action {
            objectName: "rescanDevices"
            text: "Look again"
            icon.name: "view-refresh"
            onTriggered: App.devices.refresh()
        }
    ]

    ColumnLayout {
        objectName: "deviceCards"
        spacing: Kirigami.Units.largeSpacing

        Kirigami.InlineMessage {
            objectName: "mockNotice"
            Layout.fillWidth: true
            visible: App.devices.hasMock
            type: Kirigami.MessageType.Information
            text: "Some of these are not real. FLYDIGI_MOCK_BUS is set, so the "
                + "devices marked “mock” are served from inside this process — "
                + "see flydigi/mock/."
        }

        Controls.Label {
            Layout.fillWidth: true
            text: App.devices.snapshotMessage
            textFormat: Text.PlainText
            visible: text !== ""
            wrapMode: Text.Wrap
        }

        Kirigami.PlaceholderMessage {
            objectName: "noDevices"
            Layout.fillWidth: true
            Layout.topMargin: Kirigami.Units.gridUnit * 3
            visible: App.devices.count === 0
            icon.name: "input-gaming"
            text: "Nothing attached"
            explanation: "A sleeping Apex 5 leaves the USB bus entirely, so "
                       + "press a button on it. A dock has to be plugged into "
                       + "the computer, not only into power."
        }

        Repeater {
            model: App.devices

            delegate: Kirigami.AbstractCard {
                id: card
                required property int index
                required property string label
                required property string kind
                required property string path
                required property string selector
                required property string iconName
                required property bool mock
                required property bool supported
                required property bool vader5Gpa6
                required property int battery
                required property int batterySteps
                required property bool charging
                required property string firmware
                required property string nickname
                required property string model
                required property string uid
                required property string error
                readonly property bool selected: index === App.devices.currentIndex

                Layout.fillWidth: true
                showClickFeedback: true
                onClicked: App.devices.select(card.index)

                contentItem: RowLayout {
                    spacing: Kirigami.Units.largeSpacing

                    Kirigami.Icon {
                        source: card.iconName
                        implicitWidth: Kirigami.Units.iconSizes.large
                        implicitHeight: Kirigami.Units.iconSizes.large
                        opacity: card.error === "" ? 1 : 0.5
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 0

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: Kirigami.Units.smallSpacing

                            Kirigami.Heading {
                                level: 4
                                text: card.label
                                elide: Text.ElideRight
                                Layout.fillWidth: true
                            }

                            Kirigami.Chip {
                                visible: card.mock
                                text: "mock"
                                checkable: false
                                closable: false
                            }
                        }

                        Controls.Label {
                            Layout.fillWidth: true
                            font: Kirigami.Theme.smallFont
                            color: Kirigami.Theme.disabledTextColor
                            elide: Text.ElideRight
                            text: {
                                const bits = [card.model === "" ? "unrecognised"
                                                                : card.model,
                                              card.path];
                                if (card.firmware !== "")
                                    bits.push("firmware " + card.firmware);
                                if (card.kind === "pad" && card.battery >= 0)
                                    bits.push(card.charging
                                        ? "charging"
                                        : "battery " + card.battery + "/"
                                          + card.batterySteps);
                                return bits.join(" · ");
                            }
                        }

                        Controls.Label {
                            Layout.fillWidth: true
                            font: Kirigami.Theme.smallFont
                            color: Kirigami.Theme.disabledTextColor
                            elide: Text.ElideRight
                            visible: card.uid !== ""
                            // The one name that survives a reconnect. Worth
                            // showing in full: it is what goes in a config file
                            // and what `--device` takes on the command line.
                            text: "uid " + card.uid
                        }

                        Controls.Label {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            font: Kirigami.Theme.smallFont
                            color: Kirigami.Theme.negativeTextColor
                            visible: card.error !== "" || (!card.supported && !card.vader5Gpa6)
                            text: card.error !== ""
                                ? card.error
                                : "This app does not drive it — writes are refused."
                        }

                        Controls.Label {
                            Layout.fillWidth: true
                            visible: card.vader5Gpa6
                            wrapMode: Text.Wrap
                            text: "Experimental GPA6 configuration. Diagnostics include the controller ID "
                                + "and active settings. Use Configure to create a restorable backup."
                        }

                        Controls.Button {
                            objectName: "configureVader5"
                            visible: card.vader5Gpa6
                            text: "Configure…"
                            onClicked: {
                                App.devices.select(card.index)
                                App.vader5.openRequested()
                            }
                        }

                        Controls.Button {
                            objectName: "exportVaderSnapshot"
                            visible: card.vader5Gpa6
                            enabled: card.uid !== "" && !App.devices.snapshotBusy
                            text: "Save diagnostics…"
                            onClicked: {
                                snapshotFile.uid = card.uid
                                snapshotFile.open()
                            }
                        }
                    }

                    Controls.Label {
                        visible: card.selected
                        text: "Selected"
                    }

                    Controls.Button {
                        visible: !card.selected
                        text: "Select"
                        onClicked: App.devices.select(card.index)
                    }
                }
            }
        }

        Kirigami.Separator { Layout.fillWidth: true }

        Kirigami.Heading {
            level: 2
            text: "Game daemon controller"
        }
        Controls.ComboBox {
            id: daemonPad
            objectName: "daemonPad"
            Layout.fillWidth: true
            model: App.devices.daemonPads
            textRole: "label"
            valueRole: "selector"
            wheelEnabled: false
            enabled: count > 1
            currentIndex: App.devices.daemonPadIndex
            onActivated: index => App.devices.setDaemonPad(valueAt(index))
        }
        Controls.Label {
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            font: Kirigami.Theme.smallFont
            color: Kirigami.Theme.disabledTextColor
            text: "Applies to Apex 5 game monitoring, Forza telemetry and DSX. "
                + "The desktop remembers its own controller. xHaptics Auto is set per controller and game."
        }
    }
}
