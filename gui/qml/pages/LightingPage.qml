// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
//
// SPDX-License-Identifier: GPL-3.0-or-later

// RGB lighting: its own config on the pad, so its own apply and save.

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import OpenFlydigi

import "../components"

Kirigami.ScrollablePage {
    id: page
    objectName: "lightingPage"
    title: "Lighting"

    footer: Controls.ToolBar {
        position: Controls.ToolBar.Footer
        enabled: App.padReady && !App.profile.writing

        contentItem: RowLayout {
            spacing: Kirigami.Units.largeSpacing

            Controls.Label {
                objectName: "lightingHint"
                text: {
                    if (App.lighting.writing)
                        return "Writing lighting…";
                    if (App.profile.reloadRequired)
                        return App.profile.hint;
                    if (App.lighting.loaded && !App.lighting.canWrite)
                        return "Select this profile on the pad or reload before applying.";
                    if (App.lighting.dirty)
                        return "Unsaved changes.";
                    if (App.lighting.saveNeeded)
                        return "In memory only. Save before switching profiles or letting the pad sleep.";
                    return "Matches what is on the pad.";
                }
                elide: Text.ElideRight
                Layout.fillWidth: true
                // Zero preferred width keeps this label out of the layout's
                // sizing, so the buttons beside it stay put when the text
                // changes length.
                Layout.preferredWidth: 0
            }

            RowLayout {
                spacing: Kirigami.Units.largeSpacing

                Controls.Button {
                    objectName: "lightingApplyButton"
                    text: "Apply"
                    icon.name: "dialog-ok-apply"
                    enabled: App.lighting.dirty && App.lighting.canWrite
                    onClicked: App.lighting.write(false)
                }

                Controls.Button {
                    objectName: "lightingSaveButton"
                    text: "Apply and save"
                    icon.name: "document-save"
                    enabled: (App.lighting.dirty || App.lighting.saveNeeded) && App.lighting.canWrite
                    onClicked: App.lighting.write(true)
                }
            }
        }
    }

    ColumnLayout {
        spacing: 0
        enabled: !App.switchingPad && !App.profile.reloadRequired

        Kirigami.PlaceholderMessage {
            Layout.fillWidth: true
            Layout.topMargin: Kirigami.Units.gridUnit * 4
            objectName: "lightingPlaceholder"
            visible: !App.lighting.loaded
            icon.name: "color-management"
            text: "Lighting not read yet"
            explanation: "Press Reload from pad, or press a button to wake the controller."
        }

        LightingEditorCard {
            lights: App.lighting
            editsFrames: true
            Layout.fillWidth: true
        }

        FormCard.FormCard {
            visible: App.lighting.loaded
            Layout.topMargin: Kirigami.Units.largeSpacing

            FormCard.FormTextDelegate {
                objectName: "lightingInfo"
                text: "About this config"
                description: App.lighting.info
            }
        }
    }
}
