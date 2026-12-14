// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import org.kde.kirigamiaddons.formcard as FormCard
import OpenFlydigi

ColumnLayout {
    id: root
    required property Vader5Model pad
    Repeater {
        objectName: "vaderVibrationRows"
        model: ["grips", "left", "right"]
        FormCard.FormCard {
            id: motor
            required property string modelData
            required property int index
            readonly property var feedback: root.pad.vibration[modelData] ?? ({})
            ModelSwitch {
                text: ["Rotary grips", "Left trigger", "Right trigger"][motor.index]
                value: motor.feedback.enabled === true
                onMoved: wanted => root.pad.setVibration(motor.modelData, "enabled", wanted)
            }
            SliderRow {
                objectName: "vaderLevel" + motor.index
                label: "Strength"
                description: motor.index === 0 ? "Changing strength enables both grips."
                    : motor.feedback.strengthZero ? "The stored trigger strength is zero." : ""
                from: 1
                to: 5
                value: motor.feedback.level ?? 1
                onMoved: level => root.pad.setVibration(motor.modelData, "level", level)
            }
            FormCard.FormButtonDelegate {
                objectName: "vaderRestoreStrength" + motor.index
                visible: motor.feedback.strengthZero === true
                text: "Restore strength to level 1"
                description: "Keep the current trigger mode."
                onClicked: root.pad.setVibration(motor.modelData, "level", 1)
            }
        }
    }
}
