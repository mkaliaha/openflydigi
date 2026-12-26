// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
//
// SPDX-License-Identifier: GPL-3.0-or-later

// Each selected pad owns one virtual USB DualSense.
//
// Not a per-game setting, and deliberately not on the Games page. The other
// routes need per-game data -- which bind, which telemetry rules, which memory
// offsets -- and this one needs none: it presents a DualSense, and any
// DS5-aware game gets it, including games Flydigi has never heard of.
//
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
    objectName: "dualSensePage"
    title: "DualSense"

    ColumnLayout {
        spacing: 0

        Kirigami.InlineMessage {
            Layout.fillWidth: true
            visible: App.dsmode.helperError !== ""
            text: App.dsmode.helperError
            type: Kirigami.MessageType.Warning
        }

        Kirigami.InlineMessage {
            objectName: "dsFeedbackLocked"
            Layout.fillWidth: true
            visible: App.dsmode.running && !App.dsmode.busy && !App.dsmode.canConfigure && App.dsmode.helperError === ""
            text: App.dsmode.waitingForController
                  ? (App.dsmode.controllerError || "The DualSense proxy is waiting for a controller client.")
                    + "\nAttach a controller with " + App.dsmode.attachCommand
                  : "This controller client manages its own feedback settings."
            type: App.dsmode.controllerError ? Kirigami.MessageType.Warning : Kirigami.MessageType.Information
        }

        Kirigami.InlineMessage {
            objectName: "dsUnavailable"
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.largeSpacing
            visible: !App.dsmode.available
            type: Kirigami.MessageType.Error
            text: "This kernel has no vhci-hcd module, so a virtual USB device "
                  + "cannot be attached. Every distribution checked ships it; "
                  + "a custom or minimal kernel may not."
        }

        // The two switches are mutually exclusive and the failure is not
        // obvious: the relay takes sticks and buttons from evdev, and letting
        // another driver take the pad over switches off the report that node is
        // built from. Motion keeps arriving on the vendor stream, so the game
        // gets a DualSense that tilts and does nothing else -- which reads as a
        // broken mapping rather than a source that was taken away. Say so here
        // rather than letting it be diagnosed.
        Kirigami.InlineMessage {
            objectName: "dsThirdPartyConflict"
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.largeSpacing
            visible: App.dsmode.inputConflict
            type: Kirigami.MessageType.Warning
            text: "Other software is allowed to take the pad over, and that "
                  + "stops the ordinary controller input this relay reads. "
                  + "Games will see a DualSense with working motion and dead "
                  + "sticks and buttons. Turn it off on the Controller page."
        }

        FormCard.FormHeader {
            title: App.devices.currentLabel || "DualSense mode"
        }

        FormCard.FormCard {
            ModelSwitch {
                objectName: "dsModeToggle"
                text: App.dsmode.experimental ? "Present as a DualSense (experimental)"
                                        : "Present as a DualSense"
                description: App.dsmode.exclusive
                    ? "Use XInput mode. The trigger motors vibrate with supported adaptive effects "
                      + "as you press L2 or R2. The grips play rumble and optional haptic audio. "
                      + "Gyro and accelerometer input use the pad’s motion sensor. Stop emulation to edit controller profiles."
                    : "Create a virtual USB controller for this pad. Each enabled pad "
                      + "appears as a separate DualSense. Attaching it requires authentication."
                value: App.dsmode.running
                // Refused rather than warned about while another driver holds
                // the pad: the relay's own input source is switched off in that
                // state, so starting it produces a DualSense with working
                // motion and dead sticks -- which reads as a broken mapping
                // rather than as a source that was taken away. The message
                // above says so; this makes it true.
                enabled: !App.dsmode.busy && (App.dsmode.running || (App.dsmode.available
                         && App.dsmode.canStart))
                onMoved: (wanted) => App.dsmode.setRunning(wanted)
            }

            FormCard.FormDelegateSeparator {}

            ModelSwitch {
                objectName: "dsHidePhysicalToggle"
                text: "Hide this physical controller during emulation"
                description: App.dsmode.running && App.dsmode.hidePhysical
                             ? (App.dsmode.physicalHidden ? "Hidden. You can start the game."
                                : "Waiting to hide the selected controller…")
                             : "Start emulation before opening the game. The game can use the virtual DualSense."
                value: App.dsmode.hidePhysical
                enabled: App.dsmode.canStart && !App.dsmode.running && !App.dsmode.busy
                onMoved: (wanted) => App.dsmode.hidePhysical = wanted
            }

            FormCard.FormDelegateSeparator {}

            ModelSwitch {
                objectName: "dsFusionTriggersToggle"
                visible: App.dsmode.supportsFusion
                text: "Use shared Fusion triggers"
                description: App.dsmode.fusionTriggers
                             ? "Both triggers share one waveform. The game uses normal trigger travel."
                             : "Independent motors (Mode 4) use raw trigger travel. If the raw input stream "
                               + "is unavailable, active triggers may act as on/off buttons."
                value: App.dsmode.fusionTriggers
                enabled: visible && App.dsmode.canConfigure && !App.dsmode.busy
                onMoved: (wanted) => App.dsmode.fusionTriggers = wanted
            }

            FormCard.FormDelegateSeparator { visible: App.dsmode.supportsFusion }

            ModelSwitch {
                objectName: "dsAdjustableTriggersToggle"
                visible: App.dsmode.supportsAdjustable
                text: "OpenFlydigi adjustable triggers (experimental)"
                description: "Set each trigger’s delay and tune individual effects. Turn off to use Flydigi’s Space Station renderer."
                value: App.dsmode.adjustableTriggers
                enabled: visible && App.dsmode.canConfigure && !App.dsmode.busy
                onMoved: wanted => App.dsmode.adjustableTriggers = wanted
            }

            FormCard.FormDelegateSeparator { visible: App.dsmode.supportsAdjustable }

            ModelSwitch {
                objectName: "dsMotorsToggle"
                text: "Reproduce haptic audio on the pad's motors"
                description: App.dsmode.stereoWaveforms
                             ? "Apex 6 converts haptic audio to low/high-band rumble. "
                               + "Apex 6 Pro plays separate left and right grip waveforms."
                             : "The relay splits haptic audio into low and high frequencies "
                               + "for the two rotary grip motors."
                value: App.dsmode.motors
                enabled: App.dsmode.canConfigure && !App.dsmode.busy
                onMoved: (wanted) => App.dsmode.motors = wanted
            }

            FormCard.FormDelegateSeparator { visible: App.dsmode.running && App.dsmode.canConfigure }

            FormCard.FormTextDelegate {
                visible: App.dsmode.running && App.dsmode.canConfigure
                text: "Restart the controller client to apply changes"
                description: "Input pauses briefly. The virtual DualSense stays connected and the physical mask stays unchanged."
                trailing: Controls.Button {
                    objectName: "dsApply"
                    text: "Apply"
                    enabled: App.dsmode.hasChanges && !App.dsmode.busy
                    onClicked: App.dsmode.applyChanges()
                }
            }

            FormCard.FormDelegateSeparator {}

            FormCard.FormTextDelegate {
                objectName: "dsModuleRow"
                text: "vhci-hcd"
                description: App.dsmode.moduleLoaded
                             ? "Loaded."
                             : (App.dsmode.available
                                ? "Present but not loaded — turning the switch "
                                  + "on loads it."
                                : "Not in this kernel.")
            }
        }

        FormCard.FormHeader {
            visible: App.dsmode.adjustableTriggers
            title: "Fine-tune adjustable triggers"
        }

        Loader {
            objectName: "dsTriggerTuning"
            Layout.fillWidth: true
            active: App.dsmode.adjustableTriggers
            visible: active
            sourceComponent: TriggerTuningCard {
                tuning: App.dsmode.triggerTuning
                enabled: !App.dsmode.busy
                managed: App.dsmode.running && App.dsmode.canConfigure
            }
        }

        FormCard.FormHeader {
            visible: App.dsmode.running || App.dsmode.busy
            title: "Running"
        }

        FormCard.FormCard {
            visible: App.dsmode.running || App.dsmode.busy

            FormCard.FormTextDelegate {
                objectName: "dsStatusRow"
                text: App.dsmode.busy
                      ? "Working…"
                      : App.dsmode.waitingForController ? "Waiting for a controller client"
                      : !App.dsmode.statsAvailable ? "Controller client attached"
                      : "Attached — " + App.dsmode.inputReports + " input reports sent"
                description: App.dsmode.detail
            }

            FormCard.FormDelegateSeparator { visible: App.dsmode.statsAvailable }

            FormCard.FormTextDelegate {
                objectName: "dsPadRow"
                visible: App.dsmode.statsAvailable
                // Said out loud because the two pads are now genuinely
                // independent: the Apex 5 leaves the USB bus every time it
                // sleeps, and the virtual DualSense above stays attached
                // through it. Without this row, a pad asleep on the sofa looks
                // from here exactly like one that is working.
                text: App.dsmode.padConnected
                      ? "The physical pad is feeding it"
                      : "The physical pad is asleep or unplugged"
                description: App.dsmode.padConnected
                             ? (App.dsmode.padDrops > 0
                                ? "Back after " + App.dsmode.padDrops
                                  + (App.dsmode.padDrops === 1
                                     ? " disconnection." : " disconnections.")
                                : "")
                             : (App.dsmode.replaysTriggers
                                ? "The virtual pad stays attached. On reconnect, the relay reapplies saved effects on pads with force triggers."
                                : "The virtual pad stays attached. On reconnect, the relay waits for new game feedback.")
            }

            FormCard.FormDelegateSeparator { visible: App.dsmode.statsAvailable }

            FormCard.FormTextDelegate {
                objectName: "dsGameRow"
                visible: App.dsmode.statsAvailable
                text: "Host HID output"
                description: App.dsmode.outputReports + " output reports received"
            }

            FormCard.FormDelegateSeparator { visible: App.dsmode.statsAvailable }

            FormCard.FormTextDelegate {
                objectName: "dsHapticRow"
                visible: App.dsmode.statsAvailable
                text: "Controller audio"
                description: App.dsmode.hapticUrbs + " blocks received, including silence"
            }
        }

        FormCard.FormHeader {
            title: "In the game"
        }

        FormCard.FormCard {
            FormCard.FormTextDelegate {
                objectName: "dsLaunchOption"
                visible: !App.dsmode.hidePhysical
                text: "Steam launch options"
                description: App.dsmode.ignoreDevices + " %command%"
                trailing: Controls.Button {
                    objectName: "dsCopyLaunchOption"
                    text: "Copy"
                    icon.name: "edit-copy"
                    onClicked: {
                        launchOptionText.text = App.dsmode.ignoreDevices + " %command%";
                        launchOptionText.selectAll();
                        launchOptionText.copy();
                        App.device.status = "Launch option copied";
                    }
                }
            }

            FormCard.FormDelegateSeparator { visible: !App.dsmode.hidePhysical }

            FormCard.FormTextDelegate {
                objectName: "dsBothPadsNote"
                visible: !App.dsmode.hidePhysical
                text: "Both pads are visible to a game"
                description: "Games can see the physical pad and its virtual DualSense. "
                             + "The SDL launch option hides every physical controller with "
                             + "a listed vendor and product ID, including other matching pads."
            }

            FormCard.FormDelegateSeparator { visible: !App.dsmode.hidePhysical }

            FormCard.FormTextDelegate {
                objectName: "dsRestartNote"
                text: "Start DualSense emulation before opening the game"
                description: "Some games open the controller audio device only at launch. "
                             + "If grip audio is silent after attaching the relay, the game may need to be restarted."
            }

            FormCard.FormDelegateSeparator {}

            FormCard.FormTextDelegate {
                objectName: "dsSteamInputNote"
                text: "Turn Steam Input off for the game"
                description: "Steam Input can present an Xbox controller to the game. "
                             + "Disable it for native DualSense feedback."
            }
        }

        // Off-screen, and only here so the copy button has something that can
        // put text on the clipboard: QML has no clipboard API of its own, and
        // a TextEdit is the usual way round it.
        TextEdit {
            id: launchOptionText
            objectName: "dsClipboardHelper"
            visible: false
        }
    }
}
