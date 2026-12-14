// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import Apex5

ColumnLayout {
    id: root
    required property Apex6HapticsModel editor
    spacing: Kirigami.Units.largeSpacing
    Kirigami.InlineMessage {
        objectName: "nativeVibrationError"
        Layout.fillWidth: true
        visible: root.editor.error !== ""
        text: root.editor.error
        type: Kirigami.MessageType.Error
    }
    Component.onDestruction: App.stopVibrationTest()
    FormCard.FormCard {
        FormCard.FormButtonDelegate {
            objectName: "nativeVibrationTest"
            text: App.vibrationTesting ? "Stop vibration test" : "Test vibration for 10 seconds"
            description: "Uses the settings on the pad. Hold either trigger past 20% to feel rumble. Release both to stop the motors."
            enabled: App.vibrationTesting || (App.padReady && App.profile.canApply)
            icon.name: App.vibrationTesting ? "media-playback-stop" : "media-playback-start"
            onClicked: {
                if (App.vibrationTesting) App.stopVibrationTest()
                else App.startVibrationTest()
            }
        }
    }
    FormCard.FormHeader { title: "Grip motors" }
    Apex6FeedbackSide { editor: root.editor.grips; sideName: "grips" }
    FormCard.FormHeader { title: "Left trigger" }
    Apex6FeedbackSide { editor: root.editor.left; sideName: "left" }
    FormCard.FormHeader { title: "Right trigger" }
    Apex6FeedbackSide { editor: root.editor.right; sideName: "right" }
}
