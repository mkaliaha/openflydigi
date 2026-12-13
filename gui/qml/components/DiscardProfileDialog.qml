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
    readonly property bool busy: App.profile.writing || App.lighting.writing
    readonly property bool affectsLighting: nextSlot < 0 || App.profile.apex6 || App.profile.modelCode === "f5"
    readonly property bool staged: nextSlot >= 0 && !App.profile.apex6
                                   && (App.profile.saveNeeded || (affectsLighting && App.lighting.saveNeeded))
    title: nextSlot < 0 ? "Discard edits and reload?" : "Switch profiles with unsaved changes?"
    subtitle: [
        App.profile.dirty ? "This clears unapplied profile edits and any macro draft." : "",
        affectsLighting && App.lighting.dirty ? "Unapplied lighting edits will be cleared." : "",
        staged ? "Changes applied only in memory may be lost. Save before switching to keep them." : ""
    ].filter(line => line.length > 0).join(" ")
    standardButtons: Kirigami.Dialog.Cancel

    function request(slot) {
        if (busy || (slot >= 0 && slot === App.profile.cfgId && App.profile.loaded))
            return
        nextSlot = slot
        if (App.padReady && (App.profile.dirty || staged || (affectsLighting && App.lighting.dirty))) {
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
        objectName: "confirmProfileDiscard"
        text: prompt.nextSlot < 0 ? "Discard and reload" : "Discard and switch"
        enabled: !prompt.busy && App.padReady && App.devices.pad === prompt.selector && App.profile.cfgId === prompt.originalSlot
        onTriggered: { prompt.proceed(); prompt.close() }
    }
}
