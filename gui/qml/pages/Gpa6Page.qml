// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import OpenFlydigi
import "../components"

Kirigami.ScrollablePage {
    id: root
    required property Gpa6Controller controller
    required property string sectionId
    required property string label
    objectName: sectionId === "device" ? "deviceSettingsPage" : sectionId + "Page"
    title: label

    readonly property bool overview: sectionId === "controller"
    readonly property bool settings: sectionId === "device"
    readonly property bool lighting: sectionId === "lighting"
    readonly property bool repairing: !lighting && !settings && controller.repairing
    readonly property bool recovery: controller.reloadRequired || controller.verifyRequired
    property bool replacing: false
    property string editError

    Component.onCompleted: editError = controller.editError(sectionId)
    Connections {
        target: root.controller
        function onProfileReplacing() {
            // Cancel typing before disabling the loader. Otherwise a spin
            // box can submit the old text on focus loss. A closing popup
            // can still accept Enter during its exit transition.
            const focus = editorLoader.activeFocus ? root.Window.window.activeFocusItem : null
            if (focus)
                writeActions.numberInput?.cancelEdit()
            root.replacing = true
            if (focus)
                focus.focus = false
        }
        function onChanged() { root.replacing = false }
        function onErrorsChanged() {
            root.editError = root.controller.editError(root.sectionId)
        }
    }

    DiscardProfileDialog {
        id: reload
        objectName: "nativeReloadDialog"
        controller: root.controller
    }

    footer: Controls.ToolBar {
        visible: root.controller.loaded && !root.controller.restoring && !root.settings
        enabled: root.controller.active && !root.replacing
        position: Controls.ToolBar.Footer
        contentItem: ColumnLayout {
            spacing: Kirigami.Units.smallSpacing
            Controls.Label {
                objectName: "nativeFooterMessage"
                Layout.fillWidth: true
                Layout.preferredWidth: 0
                wrapMode: Text.Wrap
                textFormat: Text.PlainText
                maximumLineCount: 3
                elide: Text.ElideRight
                text: root.editError || root.controller.message
                      || (root.repairing ? root.controller.mappingIssue : "")
                visible: text !== "" && !root.controller.busy && root.flickable
                         && root.flickable.contentY > root.flickable.originY
                HoverHandler { id: details }
                Controls.ToolTip.visible: details.hovered && truncated
                Controls.ToolTip.text: text
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: Kirigami.Units.largeSpacing
                Controls.Label {
                    objectName: root.lighting ? "lightingHint" : "profileHint"
                    Layout.fillWidth: true
                    Layout.preferredWidth: 0
                    elide: Text.ElideRight
                    text: !root.lighting || root.recovery ? root.controller.hint
                        : root.controller.busy ? "Working…"
                        : writeActions.pending ? "Unsaved changes. Apply may persist on the controller."
                        : "Applied changes may persist without an explicit save."
                }
                Gpa6WriteActions {
                    id: writeActions
                    controller: root.controller
                    lighting: root.lighting
                    macroPage: root.sectionId === "macros"
                }
            }
        }
    }

    ColumnLayout {
        spacing: Kirigami.Units.largeSpacing
        enabled: root.controller.active && !root.replacing

        Kirigami.InlineMessage {
            Layout.fillWidth: true
            visible: text !== "" && (root.overview || root.settings || !root.controller.loaded)
            type: Kirigami.MessageType.Warning
            text: root.controller.warning
        }
        Kirigami.InlineMessage {
            Layout.fillWidth: true
            visible: root.repairing && !root.recovery
            type: Kirigami.MessageType.Warning
            text: root.controller.mappingIssue
        }
        Kirigami.InlineMessage {
            Layout.fillWidth: true
            visible: root.controller.restoring && !root.overview
            text: "Return to Controller to check the profile restore."
        }
        Kirigami.InlineMessage {
            Layout.fillWidth: true
            // The profile picker already explains the mismatch on the overview.
            visible: root.recovery && !root.overview
            type: Kirigami.MessageType.Warning
            text: root.controller.verifyRequired
                ? "Check again with the original profile active. Apply and Save require a matching profile and controller settings."
                : "The active profile is unconfirmed. The editor shows the previous data and any local edits. "
                  + "Reload from the controller before continuing."
        }
        Flow {
            Layout.fillWidth: true
            spacing: Kirigami.Units.smallSpacing
            visible: !root.controller.restoring && (root.overview || !root.controller.loaded || root.recovery)
            enabled: root.controller.canReload
            Controls.Button {
                objectName: "nativeRead"
                text: root.controller.verifyRequired ? "Check again"
                      : root.controller.loaded ? "Reload" : "Read active profile"
                icon.name: "view-refresh"
                onClicked: {
                    if (root.controller.verifyRequired)
                        root.controller.checkAgain()
                    else
                        reload.request(-1)
                }
            }
            Controls.Button {
                objectName: "nativeDiscardAndReload"
                visible: root.controller.verifyRequired
                text: root.controller.dirty ? "Discard and reload…" : "Reload"
                onClicked: reload.request(-1)
            }
        }
        Controls.Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            visible: text !== ""
            text: root.controller.busy ? "Working…" : root.controller.message
        }

        // Live controls own Stop even while recording locks the editor.
        Loader {
            Layout.fillWidth: true
            active: root.controller.active && root.controller.loaded && !root.controller.restoring
                    && (root.sectionId === "macros" || root.sectionId === "vibration")
            visible: active
            enabled: root.controller.busy || !writeActions.numberInput?.invalid
            sourceComponent: NativeFeature {
                controller: root.controller
                sectionId: root.sectionId === "macros" ? "record" : "vibrationTest"
            }
        }
        Loader {
            id: editorLoader
            Layout.fillWidth: true
            // Keep the colour dialog connected while disabling an old slot.
            // Unloading first would leave its controls live until deletion.
            active: !root.controller.restoring
                    && (root.lighting || root.overview || root.settings || root.controller.loaded)
            visible: active && (!root.lighting || root.controller.loaded)
            // Slots and controller-wide settings have independent gates.
            // A profile write can leave editing open for the next draft.
            enabled: root.overview || root.settings || (root.controller.editable
                     && (!root.lighting || !root.controller.refreshing))
            sourceComponent: NativeFeature {
                controller: root.controller
                sectionId: root.sectionId
            }
        }
        Loader {
            Layout.fillWidth: true
            active: root.overview && root.controller.featureName("backups") !== ""
            visible: active
            sourceComponent: NativeFeature {
                controller: root.controller
                sectionId: "backups"
            }
        }
        Loader {
            Layout.fillWidth: true
            active: root.overview
            visible: active && !root.controller.restoring
            sourceComponent: ProfileLibraryCard {
                enabled: !root.controller.busy
            }
        }
    }
}
