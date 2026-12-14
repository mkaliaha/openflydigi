// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami
import OpenFlydigi

// Each action submits one editor. Save also commits other changes already
// applied to the active profile, even when this editor has no pending edits.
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
    spacing: Kirigami.Units.largeSpacing

    function request(save: bool) {
        // Keep focus through the click. A valid number can still be rejected
        // by the mapping rules, or undo the last change when committed.
        if (!canWrite || numberInput?.commitEdit() === false)
            return
        if (canWrite && (save || pending))
            confirm.request(save)
    }

    Gpa6WriteDialog {
        id: confirm
        controller: root.controller
        lighting: root.lighting
    }

    Controls.Button {
        objectName: root.lighting ? "lightingApplyButton" : "applyButton"
        focusPolicy: Qt.TabFocus
        text: "Apply"
        icon.name: "dialog-ok-apply"
        enabled: root.canWrite && (root.pending || root.typingProfile)
        onClicked: root.request(false)
        Controls.ToolTip.visible: hovered
        Controls.ToolTip.text: "Takes effect at once. The controller may retain applied changes without saving."
    }

    Controls.Button {
        objectName: root.lighting ? "lightingSaveButton" : "saveButton"
        focusPolicy: Qt.TabFocus
        text: !root.lighting ? "Save profile" : root.pending ? "Apply and save" : "Save applied changes"
        icon.name: "document-save"
        enabled: root.canWrite
        onClicked: root.request(true)
        Controls.ToolTip.visible: hovered
        Controls.ToolTip.text: root.lighting
            ? "Save this lighting and the mapping and motor settings already on the pad. "
              + "Unapplied profile edits stay in the editor."
            : "Queue a save of the entire running profile. Keep it active until the save finishes."
    }
}
