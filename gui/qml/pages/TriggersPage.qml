// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
//
// SPDX-License-Identifier: GPL-3.0-or-later

// Legacy adaptive-trigger settings, or native scenes, response and action zones.

import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import Apex5

import "../components"

Kirigami.ScrollablePage {
    id: page
    objectName: "triggersPage"
    title: "Triggers"

    footer: ProfileFooter {}

    ColumnLayout {
        spacing: 0
        enabled: !App.switchingPad && !App.profile.reloadRequired

        Kirigami.PlaceholderMessage {
            Layout.fillWidth: true
            Layout.topMargin: Kirigami.Units.gridUnit * 4
            objectName: "triggersPlaceholder"
            visible: !App.profile.loaded
            icon.name: "input-gaming"
            text: "No profile open"
            explanation: "Pick a profile on the Controller page."
        }

        Loader {
            Layout.fillWidth: true
            active: App.profile.apex6 && App.profile.loaded
            visible: active
            sourceComponent: Apex6TriggerScenesEditor { editor: App.profile.nativeHaptics }
        }

        FormCard.FormHeader {
            visible: App.profile.apex6 && App.profile.loaded
            title: "Response and action zones"
        }

        Loader {
            Layout.fillWidth: true
            active: App.profile.apex6 && App.profile.loaded
            visible: active
            sourceComponent: NativeFeature { sectionId: "triggers" }
        }

        FormCard.FormHeader {
            visible: App.profile.loaded && !App.profile.apex6
            title: "Left trigger"
        }

        TriggerSide {
            objectName: "leftTrigger"
            visible: App.profile.loaded && !App.profile.apex6
            side: App.profile.triggers.left
            sideName: "left"
        }

        FormCard.FormHeader {
            visible: App.profile.loaded && !App.profile.apex6
            title: "Right trigger"
        }

        TriggerSide {
            objectName: "rightTrigger"
            visible: App.profile.loaded && !App.profile.apex6
            side: App.profile.triggers.right
            sideName: "right"
        }

        FormCard.FormCard {
            visible: App.profile.loaded && !App.profile.apex6
            Layout.topMargin: Kirigami.Units.largeSpacing

            FormCard.FormTextDelegate {
                visible: App.devices.adaptiveTriggers
                text: "Where this applies"
                description: "The profile stores the effect. A game that drives the triggers can override it during play."
            }

            FormCard.FormDelegateSeparator { visible: App.devices.adaptiveTriggers }

            FormCard.FormTextDelegate {
                visible: App.devices.triggerTravel
                text: "About the travel window"
                description: "Set where the trigger starts responding and where it reaches full output. "
                             + "Moving the end closer to the start shortens the pull."
            }
        }
    }
}
