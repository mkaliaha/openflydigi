// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import org.kde.kirigami as Kirigami
import OpenFlydigi

Kirigami.PromptDialog {
    id: prompt
    objectName: "discardProfileDialog"
    property Gpa6Controller controller: null
    property int review
    property int nextSlot
    property int sourceSlot
    readonly property bool busy: controller ? controller.busy
        : App.profile.writing || App.lighting.writing || App.profile.fileBusy
    readonly property bool nativeSwitch: nextSlot >= 0 && sourceSlot > 0
    title: nextSlot < 0 ? "Discard edits and reload?" : nativeSwitch
           ? "Switch to profile " + (nextSlot + 1) + "?" : "Switch profiles with unsaved changes?"
    subtitle: nativeSwitch ? "Switching can save pending changes on the controller to profile "
              + sourceSlot + " even without Save. A recovery backup will be created before switching."
              + (App.navigation.warning ? "\n" + App.navigation.warning : "") : App.navigation.warning
    standardButtons: Kirigami.Dialog.Cancel
    function request(slot: int) {
        // A departing page can still receive a click during the stack animation.
        if (controller !== App.navigation.currentNative)
            return
        nextSlot = slot
        sourceSlot = controller ? controller.slot : 0
        review = controller ? App.navigation.requestNativeProfile(controller, slot)
                            : App.navigation.requestProfile(slot)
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
