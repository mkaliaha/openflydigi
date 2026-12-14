// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import org.kde.kirigami as Kirigami
import Apex5

// The navigation review pins the pad, slot, both editors and the requested
// operation. A late click cannot accept changes made while this was open.
Kirigami.PromptDialog {
    id: root
    objectName: "nativeWriteDialog"
    required property bool lighting
    required property bool vader
    property int review: 0
    property bool saving: false
    property int slot: 0
    property string selector
    property bool otherDirty

    function request(save: bool) {
        const number = App.navigation.requestNativeWrite(vader, lighting, save)
        if (!number)
            return
        review = number
        saving = save
        slot = vader ? App.vader5.slot : App.profile.cfgId + 1
        selector = App.devices.pad
        otherDirty = vader ? (lighting ? App.vader5.profileDirty : App.vader5.lightingDirty)
                           : (lighting ? App.profile.dirty : App.lighting.dirty)
        open()
    }

    title: saving ? (lighting ? "Save lighting and profile " : "Save profile ") + slot + "?"
                  : lighting ? "Apply lighting to profile " + slot + "?"
                             : "Apply to profile " + slot + "?"
    subtitle: selector + "\nThe app will verify a recovery backup first. "
        + (!otherDirty ? "" : lighting ? "Other edits will stay in the profile editor. "
                                        : "Lighting edits will stay in the lighting editor. ")
        + (saving ? "Save queues the entire running profile, including earlier applied changes. It may also persist controller settings."
                  : "The controller may keep these settings even without Save. Switching profiles can make them permanent.")
    standardButtons: Kirigami.Dialog.Cancel
    onClosed: {
        App.navigation.cancel(review)
        review = 0
    }
    customFooterActions: Kirigami.Action {
        objectName: root.vader ? "vaderConfirmWrite" : "nativeConfirmWrite"
        enabled: root.review > 0 && root.review === App.navigation.validReview
        text: root.saving ? "Queue save" : "Apply"
        onTriggered: {
            App.navigation.proceed(root.review)
            root.close()
        }
    }
}
