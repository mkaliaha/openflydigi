// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import org.kde.kirigami as Kirigami
import Apex5

Kirigami.PromptDialog {
    id: prompt
    objectName: "discardProfileDialog"
    property int nextSlot
    property int originalSlot
    property string selector
    title: nextSlot < 0 ? "Discard edits and reload?" : "Discard edits and switch profiles?"
    subtitle: "This clears unapplied profile edits and any macro draft."
              + (App.lighting.dirty ? " Unapplied lighting edits will also be cleared." : "")
    standardButtons: Kirigami.Dialog.Cancel

    function request(slot) {
        if (slot >= 0 && slot === App.profile.cfgId && App.profile.loaded)
            return
        nextSlot = slot
        if (App.padReady && ((App.profile.apex6 && (App.profile.dirty || App.lighting.dirty))
                || (App.profile.modelCode === "f5" && App.lighting.dirty))) {
            originalSlot = App.profile.cfgId
            selector = App.devices.pad
            open()
        } else {
            proceed()
        }
    }
    function proceed() {
        if (nextSlot < 0) App.reload()
        else App.profile.select(nextSlot)
    }
    customFooterActions: Kirigami.Action {
        text: prompt.nextSlot < 0 ? "Discard and reload" : "Discard and switch"
        enabled: App.padReady && App.devices.pad === prompt.selector && App.profile.cfgId === prompt.originalSlot
        onTriggered: { prompt.proceed(); prompt.close() }
    }
}
