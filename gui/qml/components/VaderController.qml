// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import Apex5

ColumnLayout {
    id: root
    required property Vader5Model pad
    VaderLibraryDialog { id: library }
    Kirigami.PromptDialog {
        id: switchPrompt
        objectName: "vaderSwitchPrompt"
        property int review
        onClosed: App.navigation.cancel(review)
        property int destination
        function request(slot: int) {
            if (slot === root.pad.slot)
                return
            destination = slot
            review = App.navigation.reviewVaderSlot(slot)
            if (review)
                open()
        }
        title: "Switch to profile " + destination + "?"
        subtitle: "Switching can save pending changes on the controller to profile " + root.pad.slot
            + " even without Save. A recovery backup will be created before switching."
            + (App.navigation.warning ? "\n" + App.navigation.warning : "")
        standardButtons: Kirigami.Dialog.Cancel
        customFooterActions: Kirigami.Action {
            objectName: "vaderSwitchConfirm"
            text: root.pad.dirty ? "Discard and switch" : "Switch profile"
            enabled: switchPrompt.review > 0 && switchPrompt.review === App.navigation.validReview
            onTriggered: {
                App.navigation.proceed(switchPrompt.review)
                switchPrompt.close()
            }
        }
    }
    FormCard.FormHeader { title: "Profiles" }
    FormCard.FormCard {
        Repeater {
            objectName: "vaderProfileSlots"
            model: 4
            Controls.RadioDelegate {
                id: slotRow
                required property int index
                objectName: "vaderSlot" + (index + 1)
                Layout.fillWidth: true
                autoExclusive: false
                checkable: false
                checked: root.pad.slot === index + 1
                text: "Profile " + (index + 1) + (checked ? " · Active" : "")
                onClicked: switchPrompt.request(slotRow.index + 1)
            }
        }
    }
    FormCard.FormCard {
        FormCard.FormButtonDelegate {
            objectName: "openVaderLibrary"
            text: "Vader 5 Pro profile library…"
            description: "Import, export or copy a profile without changing controller settings."
            icon.name: "folder-open"
            onClicked: library.open()
        }
    }
}
