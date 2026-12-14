// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
//
// SPDX-License-Identifier: GPL-3.0-or-later

// Shared by every page that edits the open profile.
//
// Buttons, vibration and triggers all live in one profile blob on the pad, so
// they share one dirty state and one pair of write buttons rather than each
// pretending to be independently saveable.

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami
import Apex5

Controls.ToolBar {
    id: root
    position: Controls.ToolBar.Footer
    enabled: App.padReady && !App.lighting.writing
    property bool macroPage: false
    readonly property EditorSpinBox numberInput: App.profile.apex6
        ? Window.window?.activeFocusItem?.parent as EditorSpinBox : null

    function write(save: bool) {
        // Focus loss may reject a value even if it is in range. Keep focus
        // through the click and check what the model actually accepted.
        if (numberInput?.commitEdit() === false || (!save && !App.profile.dirty))
            return
        if (App.profile.apex6)
            confirm.request(save)
        else
            App.profile.write(save)
    }

    Gpa6WriteDialog {
        id: confirm
        vader: false
        lighting: false
    }

    contentItem: RowLayout {
        spacing: Kirigami.Units.largeSpacing

        Controls.Label {
            objectName: "profileHint"
            text: App.profile.hint
            elide: Text.ElideRight
            Layout.fillWidth: true
            // The hint gets longer the moment something is edited. Without a
            // preferred width of zero its implicit width feeds into the
            // layout, and the buttons to its right jump sideways as you type.
            Layout.preferredWidth: 0
        }

        Controls.Button {
            objectName: "applyButton"
            focusPolicy: App.profile.apex6 ? Qt.TabFocus : Qt.StrongFocus
            text: "Apply"
            icon.name: "dialog-ok-apply"
            enabled: (App.profile.dirty || (!root.macroPage && root.numberInput?.pending === true))
                     && !App.profile.writing && !root.numberInput?.invalid
                     && (!App.profile.apex6 || !App.profile.nativeMacros.draftDirty)
                     && App.profile.canApply
            onClicked: root.write(false)

            Controls.ToolTip.visible: hovered
            Controls.ToolTip.text: App.profile.apex6
                ? "Takes effect at once. The controller may retain applied changes without saving."
                : App.profile.macros.experimental ? "Stages changes in memory. Use Apply and save for macro playback."
                : !App.profile.canApply ? "Switch to the edited profile so it can be verified."
                : "Takes effect at once. Save before switching profiles or letting the pad sleep."
        }

        Controls.Button {
            objectName: "saveButton"
            focusPolicy: App.profile.apex6 ? Qt.TabFocus : Qt.StrongFocus
            // Spelled out rather than "Apply & save": a bare ampersand in a
            // button label is taken as a mnemonic, swallowed, and shown as an
            // underline on the next character -- it read as "Apply _ save".
            text: App.profile.apex6 ? "Save profile" : "Apply and save"
            icon.name: "document-save"
            // Enabled for an applied-but-uncommitted change as well, not just
            // an unapplied one -- otherwise pressing Apply immediately greys
            // this out and there is no way to keep what you just applied.
            // And only when the pad is actually running this profile: the
            // save command carries no slot id, so it would commit whichever
            // one is running. See ProfileModel.canSaveToFlash.
            enabled: (App.profile.dirty || App.profile.saveNeeded || (App.profile.apex6 && App.profile.loaded))
                     && App.profile.canSaveToFlash
                     && !App.profile.writing && !root.numberInput?.invalid
                     && (!App.profile.apex6 || !App.profile.nativeMacros.draftDirty)
            onClicked: root.write(true)

            Controls.ToolTip.visible: hovered
            Controls.ToolTip.text: App.profile.reloadRequired ? App.profile.hint : App.profile.canSaveToFlash
                ? (App.profile.apex6 ? "Queue a save of the entire running profile. Keep it active until the save finishes."
                                     : "Also commits to flash, so it survives sleep and a power cycle.")
                : "Switch the pad to this profile first — the pad commits "
                  + "whichever profile it is running, not the one shown here."
        }
    }
}
