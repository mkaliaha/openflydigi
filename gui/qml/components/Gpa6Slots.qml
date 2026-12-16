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

    FormCard.FormHeader { title: "Profiles" }

    Kirigami.InlineMessage {
        objectName: "profileMismatch"
        Layout.fillWidth: true
        Layout.alignment: Qt.AlignHCenter
        Layout.maximumWidth: Kirigami.Units.gridUnit * 30
        Layout.bottomMargin: Kirigami.Units.largeSpacing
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
                Layout.fillWidth: true
                autoExclusive: false
                checkable: false
                // After a lost switch reply the draft still has a slot,
                // but no slot is known to be running.
                checked: root.controller.loaded && !root.controller.reloadRequired
                    && !root.controller.verifyRequired && root.controller.slot === index + 1
                enabled: root.controller.canSwitch && root.controller === App.navigation.currentGpa6
                text: "Profile " + (index + 1)
                Controls.ToolTip.visible: hovered && !checked && root.controller.saveNeeded
                Controls.ToolTip.text: "Switching can save changes already applied to the current profile."
                Accessible.description: checked ? status.text : ""
                contentItem: RowLayout {
                    spacing: Kirigami.Units.largeSpacing
                    Controls.Label { text: row.text }
                    Controls.Label {
                        id: status
                        visible: row.checked
                        text: root.controller.dirty ? "Running on the pad · Unsaved changes" : "Running on the pad"
                        font: Kirigami.Theme.smallFont
                        color: Kirigami.Theme.disabledTextColor
                        Layout.fillWidth: true
                        horizontalAlignment: Text.AlignRight
                        wrapMode: Text.Wrap
                    }
                }
                onClicked: if (!checked) discard.request(row.index)
            }
        }
    }
}
