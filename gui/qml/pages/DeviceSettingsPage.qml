// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
//
// SPDX-License-Identifier: GPL-3.0-or-later

// The pad's own settings, as opposed to a profile's.
//
// No apply/save footer, unlike every other editing page here: these are
// standalone commands that take effect as they land, and there is nothing to
// commit. What each control shows is what the pad reported after the write, not
// what was asked for -- a command-19 reply echoes the value and never the
// sub-id, so the read-back is the only thing that knows which setting moved.
//
// Rows the pad reports as unsupported are hidden rather than greyed. On this
// hardware that is motion debounce and audio, and a switch that the firmware
// ignores is worse than no switch.

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import Apex5
import "../components"

Kirigami.ScrollablePage {
    id: page
    objectName: "deviceSettingsPage"
    title: "Device"
    readonly property bool settingsReady: App.padReady && App.settings.loaded

    // Nothing else asks for this block on a schedule, so the page asks once
    // when it is first built. It is one exchange, and `App.reload()` refreshes
    // it along with everything else.
    Component.onCompleted: App.refreshSettings()

    ColumnLayout {
        spacing: 0

        Kirigami.InlineMessage {
            objectName: "settingsUnread"
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.largeSpacing
            visible: !page.settingsReady
            type: Kirigami.MessageType.Information
            text: App.padReady ? "Reading the controller's settings…"
                               : "Waiting for the selected controller. Press a button on the pad to wake it."
        }

        FormCard.FormHeader {
            title: "On the pad"
            visible: page.settingsReady
        }

        FormCard.FormCard {
            visible: page.settingsReady

            ModelSwitch {
                objectName: "quickSwitchToggle"
                visible: App.settings.quickSwitchUsable
                text: "Switch profile from the pad"
                description: App.settings.apex6 ? "Allows the controller's profile shortcuts to select a saved profile."
                             : "FN + A, B, X or Y selects one of the four profiles — "
                             + "no application needed, and it works in any game."
                value: App.settings.quickSwitch
                onMoved: (wanted) => App.settings.quickSwitch = wanted
            }

            FormCard.FormDelegateSeparator { visible: App.settings.quickSwitchUsable }

            ModelSwitch {
                objectName: "mappingSwitchToggle"
                visible: App.settings.mappingSwitchUsable
                text: App.settings.apex6 ? "Local mapping and Turbo" : "Turbo button shortcuts"
                description: "Press Turbo with a button to toggle rapid fire. "
                             + (App.settings.apex6
                                ? "On Apex 6 Pro, hold M1, add Turbo and the desired button, "
                                + "then hold all three for 1.5 seconds to remap M1. "
                                + "Hold M1 and Turbo alone to clear it. Record sequences on the Macros page."
                                : "On supported firmware, hold Turbo with an extra button like M1 for "
                                + "1.5 seconds, then release both. Tap a button to remap or enter a sequence "
                                + "for a macro. Press Turbo to finish. Finish without input to clear the binding.")
                             + "\nTo see profile changes, use Controller → Reload from pad."
                value: App.settings.mappingSwitch
                onMoved: (wanted) => App.settings.mappingSwitch = wanted
            }

            FormCard.FormDelegateSeparator { visible: App.settings.mappingSwitchUsable }

            FormCard.AbstractFormDelegate {
                background: null
                contentItem: RowLayout {
                    Controls.Label { text: "Sleep after (minutes)"; Layout.fillWidth: true; wrapMode: Text.WordWrap }
                    EditorSpinBox {
                        id: sleepSpin
                        objectName: "sleepMinutes"
                        Accessible.name: "Sleep after (minutes)"
                        enabled: page.settingsReady
                        immediate: true
                        from: 0
                        to: App.settings.sleepMax
                        // Other switches refresh the whole settings block while
                        // an already submitted number is waiting to be sent.
                        property int submitted: -1
                        Binding on value {
                            value: sleepSpin.submitted >= 0 ? sleepSpin.submitted : App.settings.sleepMinutes
                            restoreMode: Binding.RestoreNone
                        }
                        onValueModified: if (enabled) {
                            submitted = value
                            sleepSettle.restart()
                        }
                        onEnabledChanged: if (!enabled) {
                            sleepSettle.stop()
                            submitted = -1
                        }

                        // Coalesce arrow repeats. Typing submits only on Return
                        // or focus loss, and a pad change cancels pending writes.
                        Timer {
                            id: sleepSettle
                            interval: 600
                            onTriggered: {
                                if (sleepSpin.enabled && sleepSpin.submitted !== App.settings.sleepMinutes)
                                    App.settings.sleepMinutes = sleepSpin.submitted
                                sleepSpin.submitted = -1
                            }
                        }
                    }
                }
            }

            FormCard.FormTextDelegate {
                objectName: "sleepExplanation"
                text: App.settings.sleepMinutes === 0
                      ? "The pad never sleeps on its own"
                      : "Sleeps after " + App.settings.sleepText + " idle"
                description: App.settings.apex6 ? "Zero disables automatic sleep."
                             : "A sleeping pad disconnects from USB, and anything "
                             + "applied but not saved is lost with it. Zero means never."
            }
        }

        FormCard.FormHeader {
            title: "Sticks"
            visible: page.settingsReady
        }

        FormCard.FormCard {
            visible: page.settingsReady

            ModelSwitch {
                objectName: "stickDebounceToggle"
                visible: App.settings.stickDebounceUsable
                text: "Stick debounce"
                description: "On, the sticks ignore the smallest movements and sit "
                             + "still at rest. Off reads subtle input better and "
                             + "jitters when untouched — and turns auto-calibration off."
                value: App.settings.stickDebounce
                onMoved: (wanted) => App.settings.stickDebounce = wanted
            }

            FormCard.FormDelegateSeparator { visible: App.settings.stickDebounceUsable }

            ModelSwitch {
                objectName: "autoCalibrationToggle"
                visible: App.settings.apex6 || App.settings.stickDebounceUsable
                text: App.settings.apex6 ? "Stick centre auto-adjust" : "Auto-calibration"
                // Not our rule: Flydigi's own string for the debounce toggle
                // says turning it off disables this. Greyed rather than hidden,
                // so the dependency is visible instead of the row vanishing.
                enabled: App.settings.autoCalibrationUsable
                description: App.settings.apex6 ? "Lets the controller adjust its stick centres automatically."
                             : App.settings.stickDebounce
                             ? "The pad re-learns its stick centres as they wear."
                             : "Needs stick debounce on — the pad cannot calibrate "
                               + "against a signal it is not filtering."
                value: App.settings.autoCalibration
                onMoved: (wanted) => App.settings.autoCalibration = wanted
            }

            FormCard.FormDelegateSeparator { visible: App.settings.stickReboundUsable }

            ModelSwitch {
                objectName: "stickReboundToggle"
                visible: App.settings.stickReboundUsable
                text: "Rebound filter"
                description: "Suppresses the reverse spike a stick's own inertia "
                             + "makes when you let it snap back to centre."
                value: App.settings.stickRebound
                onMoved: (wanted) => App.settings.stickRebound = wanted
            }

            FormCard.FormDelegateSeparator {}

            EditorComboBox {
                objectName: "precisionCombo"
                text: "Resolution"
                description: App.settings.apex6 ? "The controller's stored stick resolution."
                             : "How finely the sticks are quantised. It does not "
                             + "rescale a profile's curve — measured: the stored "
                             + "bytes are identical at 10-bit and 12-bit."
                labels: App.settings.precisionNames
                editorIndex: App.settings.precision
                onActivated: App.settings.precision = currentIndex
            }

            FormCard.FormDelegateSeparator {}

            FormComboBox {
                objectName: "sensitivityCombo"
                visible: !App.settings.apex6
                text: "Centre sensitivity"
                description: "How far off centre a stick has to move before the "
                             + "pad reports it. Space Station offers three of these "
                             + "seven; the pad distinguishes all seven."
                model: App.settings.sensitivityNames
                currentIndex: App.settings.sensitivity
                onActivated: App.settings.sensitivity = currentIndex
            }
        }

        FormCard.FormHeader {
            title: App.settings.apex6 ? "Input" : "Reported"
            visible: page.settingsReady
        }

        FormCard.FormCard {
            visible: page.settingsReady

            FormCard.FormTextDelegate {
                objectName: "reportRateRow"
                visible: !App.settings.apex6
                text: "Polling rate"
                // Shown and not offered. This pad answers 0, which is not in
                // Flydigi's map, and both its input endpoints already declare
                // the 1 ms interval that is a full-speed device's ceiling --
                // nothing to gain, a working rate to lose.
                description: App.settings.reportRateText
                             + " — the pad already polls at the fastest interval USB "
                             + "allows it, so there is no control here."
            }

            FormComboBox {
                objectName: "reportRateCombo"
                visible: App.settings.apex6
                text: "USB report rate"
                description: "The controller's stored rate setting."
                model: App.settings.reportRateNames
                currentIndex: App.settings.reportRate
                onActivated: App.settings.reportRate = currentIndex
            }

            FormCard.FormDelegateSeparator { visible: App.settings.apex6 }

            ModelSwitch {
                objectName: "xboxHomeToggle"
                visible: App.settings.apex6
                text: "Home button in XInput"
                description: "Enables Home button output in XInput mode."
                value: App.settings.xboxHome
                onMoved: (wanted) => App.settings.xboxHome = wanted
            }

            ModelSwitch {
                objectName: "apex6ThirdPartyToggle"
                visible: App.settings.apex6
                text: "Let other software take the pad over"
                description: "Allows another driver to take control of the controller."
                value: App.settings.thirdParty
                onMoved: (wanted) => App.settings.thirdParty = wanted
            }
        }

        FormCard.FormCard {
            visible: page.settingsReady && !App.settings.apex6

            FormCard.FormTextDelegate {
                objectName: "screenSettingsPointer"
                text: "Looking for the display settings?"
                description: "The always-on picture and the status bar are part of "
                             + "this same block, and they are on the Screen page."
            }
        }
    }
}
