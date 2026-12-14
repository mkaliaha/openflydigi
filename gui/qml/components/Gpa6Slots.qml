// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import OpenFlydigi

ColumnLayout {
    id: root
    required property Gpa6Controller controller
    spacing: 0

    DiscardProfileDialog {
        id: discard
        controller: root.controller
    }

    // Use inventory roles so battery and charging updates follow the selected
    // device without opening another handle or selecting an inactive slot.
    Repeater {
        model: App.devices
        Controls.Label {
            required property int index
            required property bool mock
            required property string selector
            required property string firmware
            required property int battery
            required property int batterySteps
            required property bool charging
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.largeSpacing
            visible: index === App.devices.currentIndex && root.controller === App.navigation.currentNative
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            text: (mock ? "Simulated · " : "") + selector
                + (firmware ? " · Firmware " + firmware : "")
                + (charging ? " · Charging" : battery >= 0 ? " · Battery " + battery + "/" + batterySteps : "")
        }
    }

    FormCard.FormHeader { title: "Profiles" }

    Kirigami.InlineMessage {
        objectName: "profileMismatch"
        Layout.fillWidth: true
        Layout.margins: Kirigami.Units.largeSpacing
        visible: root.controller.verifyRequired || root.controller.reloadRequired
        type: Kirigami.MessageType.Warning
        text: root.controller.verifyRequired
            ? "Your edits are still here. Check again with Profile " + root.controller.slot + " active."
            : "The active profile is unconfirmed. Reload from the pad before continuing."
    }

    FormCard.FormCard {
        Repeater {
            objectName: "profileSlots"
            model: 4
            Controls.RadioDelegate {
                id: row
                required property int index
                objectName: "profileSlot" + index
                width: parent ? parent.width : implicitWidth
                autoExclusive: false
                checkable: false
                // After a lost switch reply the draft still has a slot,
                // but no slot is known to be running.
                checked: root.controller.loaded && !root.controller.reloadRequired
                    && !root.controller.verifyRequired && root.controller.slot === index + 1
                enabled: root.controller.canSwitch && root.controller === App.navigation.currentNative
                text: "Profile " + (index + 1)
                    + (checked ? " · Active" : "")
                    + (checked && root.controller.dirty ? " · Unsaved changes" : "")
                onClicked: if (!checked) discard.request(row.index)
            }
        }
    }
}
