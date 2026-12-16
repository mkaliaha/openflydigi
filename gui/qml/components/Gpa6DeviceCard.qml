// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import OpenFlydigi

// Other editors offer the same reload and recovery actions without the device summary.
ColumnLayout {
    id: root
    required property Gpa6Controller controller
    required property bool overview
    spacing: 0

    DiscardProfileDialog {
        id: reload
        objectName: "gpa6ReloadDialog"
        controller: root.controller
    }

    FormCard.FormHeader {
        visible: root.overview
        title: "Device"
    }

    FormCard.FormCard {
        // Follow inventory updates without opening another handle or reading inactive slots.
        Repeater {
            model: root.overview ? App.devices : null
            GridLayout {
                id: device
                required property int index
                required property bool mock
                required property string model
                required property string selector
                required property string firmware
                required property int battery
                required property int batterySteps
                required property bool charging
                visible: index === App.devices.currentIndex && root.controller === App.navigation.currentGpa6
                Layout.fillWidth: true
                columns: width < Kirigami.Units.gridUnit * 28 ? 2 : 3
                columnSpacing: 0
                rowSpacing: 0

                FormCard.FormTextDelegate {
                    objectName: device.visible ? "gpa6Identity" : ""
                    Layout.columnSpan: device.columns === 2 ? 2 : 1
                    text: device.model + (device.mock ? " (simulated)" : "")
                    description: device.selector
                }

                FormCard.FormTextDelegate {
                    text: "Firmware"
                    description: device.firmware || "Unavailable"
                }

                FormCard.FormTextDelegate {
                    objectName: device.visible ? "batteryRow" : ""
                    text: "Battery"
                    description: device.charging ? "Charging" : device.battery < 0
                        ? "Unavailable" : device.battery + " of " + device.batterySteps
                }
            }
        }

        FormCard.FormDelegateSeparator {
            visible: root.overview && App.devices.currentIndex >= 0
        }

        FormCard.FormButtonDelegate {
            objectName: "gpa6Read"
            enabled: root.controller.canReload
            text: root.controller.verifyRequired ? "Check again"
                : root.controller.loaded ? "Reload from pad" : "Read active profile"
            description: root.controller.verifyRequired ? "Check the running profile without discarding edits." : ""
            icon.name: "view-refresh"
            onClicked: {
                if (root.controller.verifyRequired)
                    root.controller.checkAgain()
                else
                    reload.request(-1)
            }
        }

        FormCard.FormDelegateSeparator { visible: root.controller.verifyRequired }

        FormCard.FormButtonDelegate {
            objectName: "gpa6DiscardAndReload"
            visible: root.controller.verifyRequired
            enabled: root.controller.canReload
            text: root.controller.dirty ? "Discard and reload…" : "Reload from pad"
            icon.name: "edit-undo"
            onClicked: reload.request(-1)
        }
    }
}
