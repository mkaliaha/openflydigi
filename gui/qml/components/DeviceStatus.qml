// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
//
// SPDX-License-Identifier: GPL-3.0-or-later

// What is attached, how it is doing, and -- when there is more than one -- which
// of them the window is showing.
//
// **The status block is the picker.** A combo box above it would have named the
// device twice, once in the control and once in the heading under it, and the
// heading is the thing that has been there all along. So the block itself is
// the button: it shows the selected device and, with a second one attached,
// grows a chevron and opens a menu of them. One device leaves it looking and
// behaving exactly as it did before any of this existed, which is the state
// most desks are in.

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami
import OpenFlydigi

// Sits in the global drawer's header, so it has to read well in a narrow
// column rather than across a toolbar.
ColumnLayout {
    id: root
    spacing: Kirigami.Units.smallSpacing

    readonly property Gpa6Controller controller: App.navigation.currentGpa6
    readonly property var caps: App.devices.capabilities
    readonly property bool showingDock: App.devices.currentIsDock
    readonly property bool offline: App.devices.currentIndex < 0 && (showingDock || App.devices.pad !== "")
    readonly property bool checkProfile: controller?.verifyRequired ?? false
    DiscardProfileDialog {
        id: discard
        controller: root.controller
    }

    readonly property bool canChoose: App.devices.count > 1
        || (App.devices.count === 1 && App.devices.currentIndex < 0)

    Controls.ItemDelegate {
        id: picker
        objectName: "devicePicker"
        focusPolicy: Qt.TabFocus
        Layout.fillWidth: true
        Layout.topMargin: Kirigami.Units.smallSpacing
        // Only a control when there is a choice to make. Left as a plain block
        // otherwise: a button that does nothing when pressed is worse than no
        // button, and it would invite the press on every single-pad desk.
        hoverEnabled: root.canChoose
        down: root.canChoose && (pressed || deviceMenu.visible)
        onClicked: {
            if (root.canChoose) {
                App.navigation.finishInput()
                deviceMenu.popup(0, height)
            }
        }

        // Always a Rectangle, transparent when there is nothing to choose --
        // `background: condition ? aComponent : null` does not work, since a
        // Component is not an Item and the binding is typed as one.
        background: Rectangle {
            color: Kirigami.Theme.highlightColor
            opacity: !root.canChoose ? 0
                     : (deviceMenu.visible ? 0.2 : (picker.hovered ? 0.1 : 0))
            Behavior on opacity { NumberAnimation { duration: 100 } }
        }

        contentItem: RowLayout {
            spacing: Kirigami.Units.smallSpacing

            Kirigami.Icon {
                source: root.showingDock ? "battery-full-charging" : "input-gaming"
                implicitWidth: Kirigami.Units.iconSizes.medium
                implicitHeight: Kirigami.Units.iconSizes.medium
                opacity: (root.showingDock ? App.dock.present
                                           : App.padReady || root.controller || App.dsmode.running) ? 1 : 0.5
            }

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 0

                Kirigami.Heading {
                    objectName: "deviceSummary"
                    level: 4
                    // The selected device's own name when there is one -- a
                    // nickname, if it has been given one -- rather than the
                    // model, since "Apex 5" twice is exactly what a picker
                    // exists to fix.
                    text: {
                        if (App.devices.currentLabel !== "")
                            return App.devices.currentLabel;
                        if (root.showingDock)
                            return "Selected dock offline";
                        return App.devices.pad ? "Selected controller offline" : "No controller";
                    }
                    elide: Text.ElideRight
                    Layout.fillWidth: true
                }

                // The pad reports charge in steps, not a percentage. Saying
                // "4/5" is honest about that; "80%" would not be. Five is full
                // -- see gui/models/device.py, which said eight for a long time.
                Controls.Label {
                    objectName: "batteryLabel"
                    text: {
                        if (root.offline)
                            return root.showingDock ? "Reconnect the dock" : "Reconnect the controller";
                        if (root.showingDock)
                            return App.dock.present ? App.dock.dockedState
                                                    : "reading the dock…";
                        if (root.caps.playback?.path)
                            return "xHaptics active";
                        if (!App.padReady && App.dsmode.running)
                            return "DualSense active";
                        if (root.checkProfile)
                            return "GPA6 · Check controller";
                        if (root.controller?.reloadRequired)
                            return "GPA6 · Reload required";
                        if (!App.padReady && root.controller)
                            return root.controller.loaded ? "GPA6 · Profile " + root.controller.slot : "GPA6 · Experimental";
                        if (!App.padReady)
                            return App.devices.currentIndex < 0 ? "press a button to wake it"
                                                                : "waiting for the controller…";
                        if (App.device.charging)
                            return "Charging";
                        return App.device.connectionType + " · battery "
                               + App.device.battery + "/"
                               + App.device.batterySteps;
                    }
                    font: Kirigami.Theme.smallFont
                    elide: Text.ElideRight
                    Layout.fillWidth: true
                    color: (!root.showingDock && App.padReady
                            && !App.device.charging && App.device.battery <= 1)
                           ? Kirigami.Theme.negativeTextColor
                           : Kirigami.Theme.disabledTextColor
                }
            }

            Kirigami.Icon {
                objectName: "devicePickerChevron"
                visible: root.canChoose
                source: "arrow-down"
                implicitWidth: Kirigami.Units.iconSizes.small
                implicitHeight: Kirigami.Units.iconSizes.small
                opacity: 0.7
            }
        }

        Controls.ToolTip.visible: root.canChoose && hovered && !deviceMenu.visible
        Controls.ToolTip.text: "Choose which of the "
            + App.devices.count + " attached devices to show"

        Controls.Menu {
            id: deviceMenu
            objectName: "devicePickerMenu"

            // `Instantiator` rather than a `Repeater`: a Menu takes its items
            // through addItem/removeItem, and this is the pattern that keeps a
            // model-driven menu in step as devices come and go. A Repeater
            // parents its delegates into the menu's content item instead, which
            // renders but does not make them menu items.
            Instantiator {
                model: App.devices
                onObjectAdded: (index, object) => deviceMenu.insertItem(index, object)
                onObjectRemoved: (index, object) => deviceMenu.removeItem(object)

                delegate: Controls.MenuItem {
                    id: choice
                    required property int index
                    required property string label
                    required property string detail
                    required property string iconName
                    required property bool mock

                    icon.name: iconName
                    text: label + (mock ? "  (mock)" : "")
                    checkable: true
                    objectName: "deviceChoice" + index
                    Binding on checked { value: choice.index === App.devices.currentIndex; restoreMode: Binding.RestoreNone }
                    onTriggered: {
                        App.selectDevice(index, false)
                        checked = index === App.devices.currentIndex
                    }

                    Controls.ToolTip.visible: hovered
                    Controls.ToolTip.text: detail
                }
            }
        }
    }

    Controls.ItemDelegate {
        objectName: "reloadButton"
        Layout.fillWidth: true
        focusPolicy: Qt.TabFocus
        enabled: root.offline || root.showingDock || (root.controller
            ? root.controller.canReload
            : !discard.busy && !App.profile.refreshing)
        icon.name: "view-refresh"
        text: root.offline ? "Look again" : root.showingDock ? "Reload from dock"
            : root.checkProfile ? "Check again" : "Reload from pad"
        onClicked: {
            // Resolve focused input before reading the draft or its revision.
            const owner = root.controller
            const dock = root.showingDock
            App.navigation.finishInput()
            if (owner !== root.controller || dock !== root.showingDock)
                return
            if (root.offline) {
                App.devices.refresh()
                return
            }
            if (root.checkProfile) {
                owner.checkAgain()
                return
            }
            // Refresh inventory too so Reload finds newly plugged devices.
            App.devices.refresh()
            if (dock)
                App.dock.reload()
            else
                discard.request(-1)
        }

        Controls.ToolTip.visible: hovered
        Controls.ToolTip.text: root.offline ? "Look for the selected device again." : root.showingDock
            ? "Re-read this dock's switches and lighting"
            : root.checkProfile ? "Check the running profile without discarding edits."
            : "Read device info, the profile running on the pad and its lighting."
    }

    Kirigami.Separator {
        Layout.fillWidth: true
    }
}
