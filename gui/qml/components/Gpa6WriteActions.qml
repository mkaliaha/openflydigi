// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami
import OpenFlydigi

// Each editor sends its own draft. A forced write covers the active slot.
RowLayout {
    id: root
    required property Gpa6Controller controller
    required property bool lighting
    property bool macroPage: false
    readonly property EditorSpinBox numberInput: Window.window?.activeFocusItem?.parent as EditorSpinBox
    readonly property bool typingProfile: !lighting && !macroPage && numberInput?.pending === true
    readonly property bool pending: lighting ? controller.lightingDirty : controller.profileDirty
    readonly property bool canWrite: !numberInput?.invalid
        && (lighting ? controller.canWriteLighting : controller.canWriteProfile)
    readonly property bool canSubmit: canWrite
        && (pending || typingProfile || (forceWrite.checked && controller.saveNeeded))
    spacing: Kirigami.Units.largeSpacing

    function request() {
        // Keep focus through the click. A valid number can still be rejected
        // by the mapping rules, or undo the last change when committed.
        if (!canWrite || numberInput?.commitEdit() === false)
            return
        if (!canSubmit)
            return
        const review = App.navigation.requestGpa6Write(controller, lighting, forceWrite.checked)
        if (review)
            App.navigation.proceed(review)
    }

    Controls.CheckBox {
        id: forceWrite
        objectName: "forceWriteCheckBox"
        focusPolicy: Qt.TabFocus
        text: "Force write"
        checked: root.controller.forceWrite
        enabled: root.canWrite
        onToggled: root.controller.forceWrite = checked
        Accessible.description: "Ask the controller to save immediately. "
            + "When unchecked, changes may be lost if you turn off the controller too soon."
        Controls.ToolTip.visible: hovered || visualFocus
        Controls.ToolTip.text: Accessible.description
    }

    Controls.Button {
        objectName: root.lighting ? "lightingSaveButton" : "saveButton"
        focusPolicy: Qt.TabFocus
        text: root.lighting ? "Save lighting" : "Save profile"
        icon.name: "document-save"
        enabled: root.canSubmit
        onClicked: root.request()
        Controls.ToolTip.visible: hovered
        Controls.ToolTip.text: (forceWrite.checked
            ? "Write the active profile now, including earlier changes on the controller."
            : "Apply changes now. The controller saves them automatically.")
            + (root.lighting && root.controller.profileDirty ? " Unapplied profile edits stay in the app."
               : !root.lighting && root.controller.lightingDirty ? " Unapplied lighting edits stay in the app." : "")
    }
}
