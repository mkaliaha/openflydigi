// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import org.kde.kirigami as Kirigami
import Apex5

Kirigami.PromptDialog {
    id: prompt
    objectName: "discardProfileDialog"
    property int review
    property int nextSlot
    readonly property bool busy: App.profile.writing || App.lighting.writing || App.profile.fileBusy
    readonly property bool nativeSwitch: nextSlot >= 0 && App.profile.apex6
    title: nextSlot < 0 ? "Discard edits and reload?" : nativeSwitch
           ? "Switch to profile " + (nextSlot + 1) + "?" : "Switch profiles with unsaved changes?"
    subtitle: nativeSwitch ? "Switching can save pending changes on the controller to profile "
              + (App.profile.cfgId + 1) + " even without Save. A recovery backup will be created before switching."
              + (App.navigation.warning ? "\n" + App.navigation.warning : "") : App.navigation.warning
    standardButtons: Kirigami.Dialog.Cancel
    function request(slot: int) {
        nextSlot = slot
        review = App.navigation.requestProfile(slot)
        if (review)
            open()
    }
    onClosed: App.navigation.cancel(review)
    customFooterActions: Kirigami.Action {
        objectName: "confirmProfileDiscard"
        text: prompt.nextSlot < 0 ? "Discard and reload"
            : App.navigation.requiresConfirmation ? "Discard and switch" : "Switch profile"
        enabled: prompt.review > 0 && App.navigation.validReview === prompt.review
        onTriggered: { App.navigation.proceed(prompt.review); prompt.close() }
    }
}
