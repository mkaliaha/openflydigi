// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
//
// SPDX-License-Identifier: GPL-3.0-or-later

// Device overview and the four profile slots.
//
// Selecting a slot reads it, which is why the slots say whether they have been
// read: every config read makes the pad audibly re-seat its trigger motors, so
// this never reads all four just to fill a list.

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import QtQuick.Dialogs as Dialogs
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import Apex5

import "../components"

Kirigami.ScrollablePage {
    id: page
    objectName: "controllerPage"
    title: "Controller"
    readonly property var capabilities: App.devices.capabilities
    readonly property bool checkProfile: App.padReady && App.profile.verifyRequired
    readonly property bool restoresLighting: (capabilities.factory_lighting_slots || []).indexOf(App.profile.cfgId) >= 0
    readonly property string resetLightingText: restoresLighting
        ? "Factory lighting for this edition and slot will also be restored."
        : "This slot keeps its current lighting."

    // This page edits the profile too -- its name -- so it needs the same
    // apply and save the other profile pages have.
    footer: ProfileFooter {}
    ProfileLibraryDialog { id: library }
    DiscardProfileDialog { id: discard }


    // The conflict warning below reads DS mode's state, which is only current
    // once something has asked for it -- the model polls rather than being
    // pushed to. Arming that poll is `Main.qml`'s job and not this page's: see
    // the `polling` binding there for why a page cannot own it.

    ColumnLayout {
        spacing: 0
        enabled: !App.switchingPad

        FormCard.FormHeader {
            title: "Device"
        }

        FormCard.FormCard {
            FormCard.FormTextDelegate {
                objectName: "connectionRow"
                text: "Connection"
                description: App.device.connected
                             ? (App.device.connectionType || "connected")
                             : "not connected"
            }

            FormCard.FormDelegateSeparator {}

            FormCard.FormTextDelegate {
                objectName: "batteryRow"
                text: "Battery"
                description: !App.padReady ? "Unavailable"
                             : App.device.charging
                             ? "Charging"
                             : App.device.battery + " of " + App.device.batterySteps
            }

            FormCard.FormDelegateSeparator {}

            FormCard.FormButtonDelegate {
                objectName: "reloadRow"
                enabled: !discard.busy && !App.profile.refreshing
                text: page.checkProfile ? "Check again" : "Reload from pad"
                description: page.checkProfile ? "Check the running profile without discarding edits."
                                               : "Read device info, the profile running on the pad and its lighting."
                icon.name: "view-refresh"
                onClicked: {
                    if (page.checkProfile) {
                        App.navigation.finishInput()
                        App.profile.checkAgain()
                    } else {
                        discard.request(-1)
                    }
                }
            }

            FormCard.FormDelegateSeparator { visible: page.checkProfile }

            FormCard.FormButtonDelegate {
                objectName: "discardConflictingProfile"
                visible: page.checkProfile
                enabled: !discard.busy && !App.profile.refreshing
                text: "Discard and reload…"
                description: "Replace local edits with the profile running on the pad."
                onClicked: discard.request(-1)
            }
        }

        FormCard.FormHeader {
            title: "Profiles"
        }

        Kirigami.InlineMessage {
            objectName: "profileMismatch"
            Layout.fillWidth: true
            Layout.leftMargin: Kirigami.Units.largeSpacing
            Layout.rightMargin: Kirigami.Units.largeSpacing
            visible: page.checkProfile || (App.padReady && App.profile.loaded && App.profile.slots.active >= 0
                     && App.profile.cfgId !== App.profile.slots.active)
            type: Kirigami.MessageType.Warning
            text: page.checkProfile
                ? "The active profile couldn’t be verified. Your edits are still here. Check again with Profile "
                  + (App.profile.cfgId + 1) + " active."
                : "The pad is running Profile " + (App.profile.slots.active + 1)
                + ". You’re editing Profile " + (App.profile.cfgId + 1)
                + ". Choose Reload from pad to open the running profile, or switch back on the pad."
        }

        FormCard.FormCard {
            Repeater {
                objectName: "profileSlots"
                model: App.profile.slots

                // A plain RadioDelegate, not FormCard.FormRadioDelegate. The
                // form delegates load parts of themselves asynchronously, and
                // creating them from a Repeater leaves those incubating when
                // the page goes away -- "items in the process of being created
                // at engine destruction". The same rule cost the lighting
                // swatches their form delegate.
                delegate: Controls.RadioDelegate {
                    id: slotRow

                    required property int index
                    required property string title
                    required property bool loaded
                    required property bool isActive
                    required property bool isCurrent
                    required property bool dirty

                    objectName: "profileSlot" + slotRow.index
                    width: parent ? parent.width : implicitWidth
                    autoExclusive: false
                    checked: slotRow.isCurrent
                    enabled: App.padReady && !discard.busy && !App.profile.reloadRequired
                             && (!App.profile.apex6 || App.profile.canApply)
                    onClicked: {
                        discard.request(slotRow.index)
                        checked = Qt.binding(() => slotRow.isCurrent)
                    }

                    contentItem: ColumnLayout {
                        spacing: 0

                        Controls.Label {
                            text: slotRow.title
                            elide: Text.ElideRight
                            Layout.fillWidth: true
                        }

                        Controls.Label {
                            text: {
                                let bits = [];
                                if (slotRow.isActive)
                                    bits.push("running on the pad");
                                bits.push(slotRow.loaded ? "read" : "not read yet");
                                if (slotRow.dirty)
                                    bits.push("unsaved changes");
                                return bits.join(" — ");
                            }
                            font: Kirigami.Theme.smallFont
                            color: Kirigami.Theme.disabledTextColor
                            elide: Text.ElideRight
                            Layout.fillWidth: true
                        }
                    }
                }
            }
        }

        FormCard.FormCard {
            visible: App.profile.apex6 || !App.padReady
            FormCard.FormButtonDelegate {
                objectName: "openProfileLibrary"
                text: "Apex 6 profile library…"
                description: "Back up the active slot, import, export or restore a saved profile."
                icon.name: "folder-open"
                onClicked: library.open()
            }
        }

        FormCard.FormHeader {
            title: "Selected profile"
            visible: !App.profile.apex6
        }

        FormCard.FormCard {
            visible: !App.profile.apex6
            FormCard.FormTextFieldDelegate {
                id: nameField

                objectName: "profileName"
                label: "Name"
                // No maximumLength here even though the pad has one. The field
                // would truncate on its own, the model truncates too, and the
                // two chase each other into a binding loop. The model is the
                // one that has to be right, so it is the only one that clips.
                enabled: App.profile.loaded && !App.profile.apex6
                placeholderText: "unnamed"

                // Deliberately not `text: App.profile.title`. The model caps
                // the title, so a binding and a setter chase each other
                // whenever the cap bites -- Qt reports it as a binding loop.
                // Assigning only when the two actually differ settles at once.

                // Pushed on `Qt.callLater` rather than assigned in the handler,
                // because `FormTextFieldDelegate.textEdited` is a bare signal
                // (no argument) that the delegate re-emits from its internal
                // TextField *before* its own `onTextChanged: root.text = text`
                // writeback has run. So `text` read from the handler is the
                // value from before this keystroke, and the field was one edit
                // behind for as long as this page has existed. Measured against
                // the pad: typing "123" stored "12", and deleting a character
                // stored the string that still had it.
                //
                // The dirty flag was the worse half. The model's setter returns
                // early when the title looks unchanged, so a stale value meant
                // the last edit did not mark the profile dirty either.
                //
                // callLater runs at the end of the current event-loop pass --
                // after the writeback, and long before any click on Apply.
                // The focus-out pair is not redundant with it: a button here
                // does not take focus from the field, so nothing else
                // guarantees a further edit to flush the last one.
                function pushToModel() {
                    App.profile.title = text;
                }

                onTextEdited: Qt.callLater(nameField.pushToModel)
                onEditingFinished: nameField.pushToModel()
                onAccepted: nameField.pushToModel()

                function syncFromModel() {
                    if (text !== App.profile.title)
                        text = App.profile.title;
                }

                Component.onCompleted: syncFromModel()

                Connections {
                    target: App.profile
                    function onTitleChanged() { nameField.syncFromModel(); }
                }
            }

            FormCard.FormDelegateSeparator {}

            FormCard.FormButtonDelegate {
                objectName: "switchCopyButton"
                visible: !App.profile.apex6
                text: "Copy to the Switch profile"
                // Named rather than described as "apply to Switch", because
                // what it copies into is a slot with a number the pad's own
                // screen shows.
                description: App.profile.switchSlot < 0
                             ? ""
                             : "The pad keeps four more profiles for Switch "
                               + "mode. This copies the open one into slot "
                               + App.profile.switchSlot + ". Nothing on a PC "
                               + "can read those back — only a Switch shows "
                               + "the result."
                icon.name: "edit-copy"
                enabled: App.padReady && App.profile.canEditXInputSlot
                         && !App.profile.dirty && !discard.busy
                onClicked: App.profile.copyToSwitch()
            }

            FormCard.FormDelegateSeparator {}

            FormCard.FormButtonDelegate {
                objectName: "resetButton"
                text: "Restore this profile to factory…"
                // Hidden rather than disabled on a model whose factory profile
                // this project has not got. Restoring one slot means *writing*
                // factory bytes -- the firmware's own reset has no per-slot
                // form -- so it needs the real bytes for the real model, and a
                // greyed-out button would invite the question with no answer.
                visible: page.capabilities.factory_profile === true
                // The name is the part nobody expects to lose, so it is in the
                // description rather than only in the dialog: the title lives
                // in the profile blob, so a factory restore brings the factory
                // name back with it, which on this pad is Chinese.
                description: "Restores mappings, sticks, triggers, macros, and the profile name. "
                             + page.resetLightingText
                icon.name: "edit-undo"
                enabled: App.padReady && App.profile.canEditXInputSlot && !discard.busy
                onClicked: resetDialog.request()
            }

            FormCard.FormDelegateSeparator {}

            FormCard.FormButtonDelegate {
                objectName: "backupButton"
                visible: !App.profile.apex6
                text: "Back up this profile…"
                icon.name: "document-save-as"
                enabled: App.profile.loaded
                onClicked: backupDialog.open()
            }

            FormCard.FormDelegateSeparator {}

            FormCard.FormButtonDelegate {
                objectName: "restoreButton"
                visible: !App.profile.apex6
                text: "Restore from a file…"
                icon.name: "document-open"
                enabled: App.profile.loaded
                onClicked: {
                    restoreDialog.review = App.navigation.prepare("import")
                    if (restoreDialog.review)
                        restoreDialog.open()
                }
            }
        }

        FormCard.FormCard {
            Layout.topMargin: Kirigami.Units.largeSpacing
            visible: !App.profile.apex6

            FormCard.FormButtonDelegate {
                objectName: "resetAllButton"
                text: "Restore all four profiles to factory…"
                // Its own card under the list rather than beside one profile's
                // name, because that is its scope. Flydigi put a per-profile
                // "restore default" on this command in their own UI and it
                // wipes the other three: 175 ignores the slot it is given.
                description: "The pad's own reset. It cannot be aimed at one "
                             + "profile — every slot goes back, names included."
                icon.name: "edit-clear-all"
                enabled: App.padReady && !discard.busy
                onClicked: resetAllDialog.request()
            }
        }

        // A device setting, not a profile one -- it survives switching profiles
        // and is not part of any of them.
        FormCard.FormHeader {
            visible: App.device.thirdPartyAvailable
            title: "Other software"
        }

        // The other half of the warning on the DualSense page. Turning this on
        // while the relay runs takes away the evdev input it reads, and the
        // symptom -- motion alive, sticks and buttons dead -- does not point
        // back here on its own.
        Kirigami.InlineMessage {
            objectName: "thirdPartyDsConflict"
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.largeSpacing
            visible: App.device.thirdPartyAvailable && App.dsmode.running
            type: Kirigami.MessageType.Warning
            text: "DualSense mode is on. Handing the pad to other software "
                  + "stops the controller input it relays, leaving games a "
                  + "DualSense with working motion and dead sticks and buttons."
        }

        FormCard.FormCard {
            // Hidden rather than disabled below the firmware this needs, which
            // is what Space Station does: a switch that cannot work is worse
            // than no switch.
            visible: App.device.thirdPartyAvailable

            ModelSwitch {
                objectName: "thirdPartyToggle"
                enabled: App.padReady
                text: "Let other software take the pad over"
                description: "Steam and other apps can take over button mappings. "
                             + "This can stop ordinary gamepad input, including "
                             + "the sticks and buttons used by DualSense mode."
                value: App.device.thirdParty
                onMoved: (wanted) => App.device.thirdParty = wanted
            }

            FormCard.FormDelegateSeparator { visible: App.device.controlBy !== "" }

            FormCard.FormTextDelegate {
                objectName: "controlByLabel"
                // The difference between "allowed" and "actually taken", which
                // is not something the switch position can express.
                visible: App.device.controlBy !== ""
                text: "Currently driven by " + App.device.controlBy
                description: "Steam identifies itself as SDL."
            }
        }
    }

    // Asked about rather than just done: 175 is a flash write with no undo, and
    // the casualty nobody predicts is the name, since the title is a field of
    // the profile blob like any other.
    Kirigami.PromptDialog {
        id: resetDialog
        objectName: "resetDialog"
        property int review
        function request() {
            review = App.navigation.prepare("reset")
            if (review)
                open()
        }
        onClosed: App.navigation.cancel(review)
        title: "Restore to factory?"
        subtitle: "Profile " + (App.profile.cfgId + 1)
                  + " will return to its factory mappings, sticks, triggers, macros, and name. "
                  + page.resetLightingText
                  + (App.navigation.warning ? " " + App.navigation.warning : "")
                  + "\n\nThis writes to the controller’s flash. "
                  + (App.profile.modelCode === "f5"
                     ? "This also clears onboard macros, including any missing from the profile backup."
                     : "Profile backup files contain mappings and macros.")
        standardButtons: Kirigami.Dialog.Cancel
        customFooterActions: [
            Kirigami.Action {
                objectName: "confirmResetToFactory"
                text: "Restore to factory"
                enabled: resetDialog.review > 0 && App.navigation.validReview === resetDialog.review
                icon.name: "edit-undo"
                onTriggered: {
                    App.navigation.proceed(resetDialog.review)
                    resetDialog.close();
                }
            }
        ]
    }

    // A separate dialog from the per-profile one, with a separate warning,
    // because the scope is the whole difference between them and a shared
    // dialog would have to hedge about which.
    Kirigami.PromptDialog {
        id: resetAllDialog
        objectName: "resetAllDialog"
        property int review
        function request() {
            review = App.navigation.prepare("reset-all")
            if (review)
                open()
        }
        onClosed: App.navigation.cancel(review)
        title: "Restore all four profiles?"
        subtitle: "This is the pad's own reset and it cannot be aimed at one "
                  + "profile — Flydigi's command takes a slot number and "
                  + "ignores it. All four go back to how they left the "
                  + "factory, names included, in flash, with no undo."
                  + (App.navigation.warning ? " " + App.navigation.warning : "")
                  + "\n\n"
                  + "To restore just one, use the button under its name."
        standardButtons: Kirigami.Dialog.Cancel
        customFooterActions: [
            Kirigami.Action {
                objectName: "confirmResetAllProfiles"
                text: "Restore all four"
                enabled: resetAllDialog.review > 0 && App.navigation.validReview === resetAllDialog.review
                icon.name: "edit-clear-all"
                onTriggered: {
                    App.navigation.proceed(resetAllDialog.review)
                    resetAllDialog.close();
                }
            }
        ]
    }

    Dialogs.FileDialog {
        id: backupDialog
        objectName: "backupDialog"
        title: "Back up profile"
        fileMode: Dialogs.FileDialog.SaveFile
        nameFilters: ["Profile dump (*.bin)"]
        onAccepted: App.profile.backup(selectedFile)
    }

    Dialogs.FileDialog {
        id: restoreDialog
        objectName: "restoreDialog"
        title: "Restore profile"
        fileMode: Dialogs.FileDialog.OpenFile
        nameFilters: ["Profile dump (*.bin)"]
        property int review
        onRejected: App.navigation.cancel(review)
        onAccepted: {
            importPrompt.review = App.navigation.requestImport(review, selectedFile)
            if (importPrompt.review)
                importPrompt.open()
        }
    }

    Kirigami.PromptDialog {
        id: importPrompt
        objectName: "importReviewDialog"
        property int review
        title: "Replace this profile draft?"
        subtitle: App.navigation.warning
        standardButtons: Kirigami.Dialog.Cancel
        onClosed: App.navigation.cancel(review)
        customFooterActions: Kirigami.Action {
            text: "Discard and import"
            enabled: importPrompt.review > 0 && App.navigation.validReview === importPrompt.review
            onTriggered: {
                App.navigation.proceed(importPrompt.review)
                importPrompt.close()
            }
        }
    }
}
