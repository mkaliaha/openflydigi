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
// The launch option is part of the feature rather than a footnote. Nothing can
// hide a physical pad from a game that enumerates it, so with this on a game
// sees two pads unless it is told to ignore one.

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import Apex5

import "../components"

Kirigami.ScrollablePage {
    id: page
    objectName: "dualSensePage"
    title: "DualSense"

    // Reads the process table, so it runs only while someone is looking -- and
    // making that true is `Main.qml`'s job, not this page's. It used to be
    // started here, from `Component.onCompleted`, which on a page Kirigami
    // never destroys means "started for the rest of the session".

    ColumnLayout {
        spacing: 0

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
            visible: !App.dsmode.native && App.device.thirdParty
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
                text: App.dsmode.native ? "Present as a DualSense (experimental)"
                                        : "Present as a DualSense"
                description: App.dsmode.native
                    ? "Use XInput mode. The trigger motors vibrate with supported adaptive effects "
                      + "as you press L2 or R2. The grips play rumble and optional haptic audio. "
                      + "Gyro and accelerometer input use the pad’s motion sensor. Stop emulation to edit this controller."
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
                         && App.dsmode.canStart && (App.dsmode.native || !App.device.thirdParty)))
                onMoved: (wanted) => App.dsmode.setRunning(wanted)
            }

            FormCard.FormDelegateSeparator {}

            ModelSwitch {
                objectName: "dsMotorsToggle"
                text: "Reproduce haptic audio on the pad's motors"
                // The thing nothing else does. A DualSense has no rumble
                // motors -- its voice coils do both jobs -- and the richer PS5
                // haptics arrive as audio, not as motor values. This splits
                // that signal by frequency: low band to the big motor, high
                // band to the small one.
                description: App.dsmode.native
                             ? "Play stereo haptics on linear grips or convert them to rumble on rotary grips."
                             : "Games that write PS5 haptics send waveforms to "
                             + "the controller's audio device rather than motor "
                             + "values. Those are split by frequency and played "
                             + "on the pad's two motors."
                value: App.dsmode.motors
                // Read once at startup, so changing it mid-session would say
                // something the running relay is not doing.
                enabled: App.dsmode.canStart && !App.dsmode.running && !App.dsmode.busy
                onMoved: (wanted) => App.dsmode.motors = wanted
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
            visible: App.dsmode.running || App.dsmode.busy
            title: "Running"
        }

        FormCard.FormCard {
            visible: App.dsmode.running || App.dsmode.busy

            FormCard.FormTextDelegate {
                objectName: "dsStatusRow"
                text: App.dsmode.busy
                      ? "Working…"
                      : "Attached — " + App.dsmode.inputReports + " reports served"
                description: App.dsmode.detail
            }

            FormCard.FormDelegateSeparator {}

            FormCard.FormTextDelegate {
                objectName: "dsPadRow"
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
                             : "Press a button on it. The virtual DualSense "
                               + "stays attached meanwhile, so the game keeps "
                               + "its controller — and its haptics."
            }

            FormCard.FormDelegateSeparator {}

            FormCard.FormTextDelegate {
                objectName: "dsGameRow"
                // The one number that answers "has the game actually taken
                // it": output reports only arrive from something driving the
                // pad. Zero with a game running means the game bound to the
                // Apex 5 instead, which is what the launch option below fixes.
                text: "A game is driving it"
                description: App.dsmode.outputReports > 0
                             ? App.dsmode.outputReports + " output reports received"
                             : "No output reports yet — a game that has bound "
                               + "to this pad sends them."
            }

            FormCard.FormDelegateSeparator {}

            FormCard.FormTextDelegate {
                objectName: "dsHapticRow"
                text: "Haptic audio arriving"
                description: App.dsmode.hapticUrbs > 0
                             ? App.dsmode.hapticUrbs + " isochronous transfers"
                             : "None yet — only games using the PS5 haptic path "
                               + "write it, and it needs this pad rather than a "
                               + "uhid one."
            }
        }

        FormCard.FormHeader {
            title: "In the game"
        }

        FormCard.FormCard {
            FormCard.FormTextDelegate {
                objectName: "dsLaunchOption"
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

            FormCard.FormDelegateSeparator {}

            FormCard.FormTextDelegate {
                objectName: "dsBothPadsNote"
                text: "Both pads are visible to a game"
                // Known and not fixable from here, so it is stated rather than
                // worked around: nothing can hide a physical pad from a game
                // that enumerates it.
                description: "Games can see the physical pad and its virtual DualSense. "
                             + "The SDL launch option hides every physical controller with "
                             + "a listed vendor and product ID, including other matching pads."
            }

            FormCard.FormDelegateSeparator {}

            FormCard.FormTextDelegate {
                objectName: "dsRestartNote"
                text: "Turn this on before starting the game"
                // Observed: a game opens its stream to the controller's audio
                // device once, at launch. Switching DualSense mode on while it
                // is already running gives it a pad it will use, and an audio
                // endpoint it will never look for again -- so triggers work
                // and haptics stay silent, which looks like a broken feature
                // rather than a missed handshake.
                description: "Games bind to the DualSense's speakers when they "
                             + "launch. Switching this on mid-game leaves "
                             + "haptic audio silent until the game is "
                             + "restarted."
            }

            FormCard.FormDelegateSeparator {}

            FormCard.FormTextDelegate {
                objectName: "dsSteamInputNote"
                text: "Turn Steam Input off for the game"
                description: "It masks the pad as an Xbox controller, which "
                             + "breaks DualSense semantics and the four-channel "
                             + "audio the haptics arrive on."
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
