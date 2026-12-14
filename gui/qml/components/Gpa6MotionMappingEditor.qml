// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import OpenFlydigi

ColumnLayout {
    id: root
    required property Gpa6MotionMappingModel editor
    readonly property string prefix: editor.tilt ? "nativeTilt" : "nativeMouse"
    readonly property var settings: editor.settings
    readonly property bool customActivation: settings.activation_slots !== undefined
    spacing: Kirigami.Units.largeSpacing

    Kirigami.InlineMessage {
        Layout.fillWidth: true
        visible: root.editor.error !== ""
        text: root.editor.error
        type: Kirigami.MessageType.Error
    }
    FormCard.FormCard {
        ModelSwitch {
            objectName: root.prefix + "Enabled"
            text: root.editor.tilt ? "Tilt to stick" : "Stick to mouse"
            description: root.editor.tilt ? "Map controller tilt to stick movement in every layer."
                                          : "Map one stick to mouse movement in every layer."
            value: root.editor.active
            onMoved: wanted => root.editor.active = wanted
        }
        FormComboBox {
            visible: root.editor.active
            id: stickRow
            objectName: root.prefix + "Stick"
            text: root.editor.tilt ? "Output stick" : "Source stick"
            model: ["Left stick", "Right stick"]
            readonly property var choices: root.editor.tilt ? ["left_joystick", "right_joystick"] : ["left_stick", "right_stick"]
            readonly property string field: root.editor.tilt ? "output" : "source"
            Binding on currentIndex { value: stickRow.choices.indexOf(root.settings[stickRow.field]); restoreMode: Binding.RestoreNone }
            onActivated: index => root.editor.setChoice(field, choices[index])
        }
        Repeater {
            model: root.editor.active && root.editor.tilt ? ["x", "y"] : []
            FormComboBox {
                id: axisRow
                objectName: root.prefix + "Axis" + modelData
                required property string modelData
                text: modelData === "x" ? "Horizontal tilt axis" : "Vertical tilt axis"
                model: ["Accelerometer X", "Accelerometer Y", "Accelerometer Z"]
                readonly property var axes: ["acc_x", "acc_y", "acc_z"]
                Binding on currentIndex { value: axisRow.axes.indexOf(root.settings["axis_" + axisRow.modelData]); restoreMode: Binding.RestoreNone }
                onActivated: index => root.editor.setChoice("axis_" + modelData, axes[index])
            }
        }
        ModelSwitch {
            visible: root.editor.active && root.editor.tilt
            text: "Invert horizontal tilt"
            value: root.settings.invert_x === true
            onMoved: wanted => root.editor.setFlag("invert_x", wanted)
        }
        ModelSwitch {
            visible: root.editor.active && root.editor.tilt
            text: "Invert vertical tilt"
            value: root.settings.invert_y === true
            onMoved: wanted => root.editor.setFlag("invert_y", wanted)
        }
        ModelSwitch {
            visible: root.editor.active && !root.editor.tilt
            text: "Suppress normal stick output"
            value: root.settings.suspend_native_output === true
            onMoved: wanted => root.editor.setFlag("suspend_native_output", wanted)
        }
    }
    FormCard.FormCard {
        visible: root.editor.active && root.editor.tilt
        FormComboBox {
            objectName: "nativeTiltActivation"
            text: "Tilt activation"
            model: ["Firmware default", "Choose buttons"]
            Binding on currentIndex { value: root.customActivation ? 1 : 0; restoreMode: Binding.RestoreNone }
            onActivated: index => {
                if ((index === 1) !== root.customActivation)
                    root.editor.resetActivation(index === 0);
            }
        }
        Kirigami.InlineMessage {
            objectName: "nativeTiltEmptyActivation"
            Layout.fillWidth: true
            visible: root.customActivation && root.editor.keys.length === 0
            type: Kirigami.MessageType.Warning
            text: "Tilt cannot activate without a button. Choose a button or switch to Firmware default."
        }
        Repeater {
            model: root.editor.active && root.editor.tilt && root.customActivation ? 2 : 0
            ColumnLayout {
                id: slotRow
                required property int index
                readonly property var key: root.editor.keys[index]
                Layout.fillWidth: true
                FormComboBox {
                    Layout.fillWidth: true
                    objectName: "nativeTiltKey" + slotRow.index
                    text: slotRow.index === 0 ? "First button" : "Second button"
                    description: slotRow.key && slotRow.key.index < 0
                        ? "Stored button " + slotRow.key.label + " is unavailable on this controller." : ""
                    enabled: slotRow.index <= root.editor.keys.length
                    model: root.editor.keyNames
                    Binding on currentIndex { value: slotRow.key ? slotRow.key.index : 0; restoreMode: Binding.RestoreNone }
                    onActivated: index => root.editor.setKey(slotRow.index, index, slotRow.key ? slotRow.key.toggle : false)
                }
                FormComboBox {
                    Layout.fillWidth: true
                    visible: !!slotRow.key
                    enabled: !!slotRow.key && slotRow.key.index >= 0
                    objectName: "nativeTiltMode" + slotRow.index
                    text: "Activation mode"
                    model: ["While held", "Press to toggle"]
                    Binding on currentIndex { value: slotRow.key && slotRow.key.toggle ? 1 : 0; restoreMode: Binding.RestoreNone }
                    onActivated: index => root.editor.setKey(slotRow.index, slotRow.key.index, index === 1)
                }
            }
        }
    }
    FormCard.FormCard {
        visible: root.editor.active
        Gpa6CurveEditor {
            namePrefix: root.prefix
            nodes: root.editor.nodes
            midpointCount: Math.max(0, nodes.length - 2)
            onCountModified: count => root.editor.setMidpointCount(count)
            onCoordinateModified: (index, axis, value) => root.editor.setCoordinate(index, axis, value)
        }
    }
}
