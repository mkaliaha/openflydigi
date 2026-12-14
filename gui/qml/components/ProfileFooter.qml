// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
//
// SPDX-License-Identifier: GPL-3.0-or-later

// Shared by every page that edits the open profile.
//
// Buttons, vibration and triggers all live in one profile blob on the pad, so
// they share one dirty state and one pair of write buttons rather than each
// pretending to be independently saveable.

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami
import OpenFlydigi

Controls.ToolBar {
    id: root
    position: Controls.ToolBar.Footer
    enabled: App.padReady && !App.lighting.writing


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

        RowLayout {
            spacing: Kirigami.Units.largeSpacing

            Controls.Button {
                objectName: "applyButton"
                text: "Apply"
                icon.name: "dialog-ok-apply"
                enabled: App.profile.dirty && !App.profile.writing && App.profile.canApply
                onClicked: if (App.profile.dirty) App.profile.write(false)
                Controls.ToolTip.visible: hovered
                Controls.ToolTip.text: App.profile.macros.experimental
                    ? "Stages changes in memory. Use Apply and save for macro playback."
                    : !App.profile.canApply ? "Switch to the edited profile so it can be verified."
                    : "Takes effect at once. Save before switching profiles or letting the pad sleep."
            }

            Controls.Button {
                objectName: "saveButton"
                text: "Apply and save"
                icon.name: "document-save"
                // Command 166 commits the running profile. A verified Apply
                // leaves Save enabled even though there is no dirty draft.
                enabled: (App.profile.dirty || App.profile.saveNeeded)
                         && App.profile.canSaveToFlash && !App.profile.writing
                onClicked: App.profile.write(true)
                Controls.ToolTip.visible: hovered
                Controls.ToolTip.text: App.profile.reloadRequired ? App.profile.hint
                    : App.profile.canSaveToFlash
                      ? "Also commits to flash, so it survives sleep and a power cycle."
                      : "Switch the pad to this profile first. Save commits the active profile."
            }
        }
    }
}
