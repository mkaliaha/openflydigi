// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import OpenFlydigi

ColumnLayout {
    id: root
    required property Gpa6AnalogModel editor
    spacing: Kirigami.Units.largeSpacing

    Kirigami.InlineMessage {
        objectName: "nativeAnalogError"
        Layout.fillWidth: true
        visible: root.editor.error !== ""
        text: root.editor.error
        type: Kirigami.MessageType.Error
    }

    FormCard.FormCard {
        FormComboBox {
            objectName: "nativeAnalogSide"
            text: root.editor.isStick ? "Stick" : "Trigger"
            model: ["Left", "Right"]
            Binding on currentIndex {
                value: root.editor.side
                restoreMode: Binding.RestoreNone
            }
            onActivated: (index) => root.editor.side = index
        }
        FormCard.FormTextDelegate {
            text: "Response · all layers"
            description: "Input and output use 0–255 units: 0 is released or centred, 255 is full travel. Changes stay in this editor until you Apply or Save profile."
        }
        FormCard.FormTextDelegate {
            visible: root.editor.responseIssue !== ""
            text: "Stored response cannot be edited"
            description: root.editor.responseIssue + ". Its bytes are preserved; zones can still be edited."
        }
    }

    FormCard.FormCard {
        visible: root.editor.responseEditable
        FormComboBox {
            objectName: "nativeResponsePreset"
            text: "Sensitivity curve"
            description: "Choosing a preset resets the input window and curve points. Edit the points below for a custom curve."
            model: root.editor.presetNames
            Binding on currentIndex {
                value: root.editor.preset
                restoreMode: Binding.RestoreNone
            }
            onActivated: (index) => root.editor.preset = index
        }
        Gpa6CurveEditor {
            nodes: root.editor.nodes
            midpointCount: root.editor.midpointCount
            onCountModified: (count) => root.editor.midpointCount = count
            onCoordinateModified: (index, axis, value) => root.editor.setCoordinate(index, axis, value)
        }
        FormCard.FormTextDelegate {
            text: "Input window"
            description: "Start input sets the inner dead zone. End input sets where full travel is reached. Start and End output set the values at those limits. Equal inputs inside a wider window create a step."
                + (root.editor.playbackLimits ? " With equal Start and End inputs, this firmware bypasses the curve." : "")
        }
        ModelSwitch {
            objectName: "nativeCircular"
            visible: root.editor.isStick
            text: "Circular range"
            description: "Limits diagonal travel to the circular boundary."
            value: root.editor.circular
            onMoved: (wanted) => root.editor.circular = wanted
        }
        ModelSwitch {
            objectName: "nativeInvertX"
            visible: root.editor.isStick
            text: "Invert horizontal direction"
            value: root.editor.invertX
            onMoved: (wanted) => root.editor.invertX = wanted
        }
        ModelSwitch {
            objectName: "nativeInvertY"
            visible: root.editor.isStick
            text: "Invert vertical direction"
            value: root.editor.invertY
            onMoved: (wanted) => root.editor.invertY = wanted
        }
    }

    FormCard.FormHeader { title: "Zone actions" }
    Kirigami.InlineMessage {
        objectName: "nativeZoneWarning"
        Layout.fillWidth: true
        visible: root.editor.zoneWarning !== ""
        text: root.editor.zoneWarning
        type: Kirigami.MessageType.Warning
    }
    FormCard.FormCard {
        EditorComboBox {
            objectName: "nativeZoneLayer"
            text: "Mapping layer"
            description: "Zones belong to this layer and the selected side. Bind Hold Shift or Toggle Shift on the Buttons page to activate a Shift layer."
            labels: root.editor.layerNames
            editorIndex: root.editor.layer
            onActivated: (index) => root.editor.layer = index
        }
        FormComboBox {
            objectName: "nativeZoneOutput"
            visible: root.editor.zoneOutputAvailable && root.editor.layerExists
            text: "Native output for this control"
            description: !root.editor.playbackLimits ? ""
                : root.editor.zoneNames.length === 0
                    ? "This setting takes effect when you add a zone."
                    : "Suppression applies across the full travel, including outside these zones."
            model: ["Firmware default", "Keep native output", "Suppress native output"]
            Binding on currentIndex { value: root.editor.zoneOutput; restoreMode: Binding.RestoreNone }
            onActivated: index => root.editor.zoneOutput = index
        }
        FormCard.FormButtonDelegate {
            objectName: "nativeZoneCreateLayer"
            visible: !root.editor.layerExists
            text: "Create this layer"
            icon.name: "list-add"
            onClicked: root.editor.createLayer()
        }
        FormCard.FormTextDelegate {
            text: root.editor.zoneNames.length + " of " + root.editor.maximumZones + " zones used"
            description: {
                if (root.editor.isStick)
                    return root.editor.playbackLimits
                        ? "Start at a radius of 0–" + root.editor.maximumStart + " and end higher, up to 255. Choose 8 directions to use diagonals."
                        : "Each zone binds a direction and radius range (0–255) to an output. Overlapping zones and repeated directions are allowed."
                return root.editor.playbackLimits
                    ? "Start at " + root.editor.minimumStart + "–" + root.editor.maximumStart + " and end higher, up to 255. Leave room for the response curve to press and release the output."
                    : "Each zone binds a travel range (0–255) to an output. Overlapping zones are allowed. These controls do not change trigger resistance or vibration."
            }
        }
        FormCard.FormTextDelegate {
            visible: root.editor.layerExists && !root.editor.editable
            text: "Contains an unsupported zone"
            description: "Stored zones are preserved. Clear this side's zones in this layer before creating replacements."
        }
        FormComboBox {
            objectName: "nativeZoneAngle"
            visible: root.editor.isStick && root.editor.angle >= 0
            text: "Direction mode"
            model: root.editor.angleNames
            Binding on currentIndex {
                value: root.editor.angle
                restoreMode: Binding.RestoreNone
            }
            onActivated: (index) => {
                root.editor.angle = index
                currentIndex = root.editor.angle
            }
        }
        EditorComboBox {
            objectName: "nativeZone"
            visible: root.editor.zoneNames.length > 0
            text: "Zone"
            labels: root.editor.zoneNames
            editorIndex: root.editor.zone
            onActivated: (index) => root.editor.zone = index
        }
        FormCard.FormButtonDelegate {
            objectName: "nativeRepairZoneRange"
            visible: root.editor.repairStart > 0
            enabled: root.editor.editable
            text: "Set range to " + root.editor.repairStart + "–" + root.editor.repairStop
            description: "Change both endpoints together to avoid the response at rest. The assigned output stays the same."
            onClicked: root.editor.repairRange()
        }
        EditorComboBox {
            objectName: "nativeZoneDirection"
            visible: root.editor.isStick && root.editor.zoneNames.length > 0
            enabled: root.editor.editable
            text: "Direction"
            labels: root.editor.directionNames
            editorIndex: root.editor.direction
            onActivated: (index) => {
                root.editor.direction = index
                currentIndex = root.editor.direction
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.largeSpacing
            visible: root.editor.zoneNames.length > 0
            enabled: root.editor.editable
            RowLayout {
                Controls.Label { text: "Range start"; Layout.fillWidth: true }
                EditorSpinBox {
                    objectName: "nativeZoneStart"
                    // Keep out-of-range stored values visible until repaired.
                    from: Math.min(root.editor.minimumStart, root.editor.start)
                    to: root.editor.playbackLimits ? Math.max(root.editor.start, Math.min(root.editor.maximumStart, root.editor.stop - 1)) : root.editor.stop
                    Binding on value {
                        value: root.editor.start
                        restoreMode: Binding.RestoreNone
                    }
                    onValueModified: {
                        root.editor.start = value
                        value = root.editor.start
                    }
                }
            }
            RowLayout {
                Controls.Label { text: "Range end"; Layout.fillWidth: true }
                EditorSpinBox {
                    objectName: "nativeZoneStop"
                    from: root.editor.playbackLimits ? Math.min(root.editor.stop, root.editor.start + 1) : root.editor.start
                    to: 255
                    Binding on value {
                        value: root.editor.stop
                        restoreMode: Binding.RestoreNone
                    }
                    onValueModified: {
                        root.editor.stop = value
                        value = root.editor.stop
                    }
                }
            }
        }
        FormComboBox {
            objectName: "nativeZoneTarget"
            visible: root.editor.zoneNames.length > 0
            enabled: root.editor.editable
            text: "Output"
            model: root.editor.targetNames
            Binding on currentIndex {
                value: root.editor.target
                restoreMode: Binding.RestoreNone
            }
            onActivated: (index) => root.editor.target = index
        }
        ColumnLayout {
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.largeSpacing
            visible: root.editor.zoneNames.length > 0 && root.editor.editable
            Gpa6ActionField { Layout.fillWidth: true; editor: root.editor.targetFields; fieldIndex: 0 }
            Gpa6ActionField { Layout.fillWidth: true; editor: root.editor.targetFields; fieldIndex: 1 }
        }
        FormCard.FormButtonDelegate {
            objectName: "nativeAddZone"
            text: "Add zone"
            icon.name: "list-add"
            enabled: root.editor.editable && root.editor.zoneNames.length < root.editor.maximumZones
            onClicked: root.editor.addZone()
        }
        FormCard.FormButtonDelegate {
            objectName: "nativeRemoveZone"
            text: "Remove selected zone"
            icon.name: "list-remove"
            enabled: root.editor.editable && root.editor.zoneNames.length > 0
            onClicked: root.editor.removeZone()
        }
        FormCard.FormButtonDelegate {
            objectName: "nativeClearZones"
            text: "Clear this side's zones"
            description: "Only removes zones from this side in the selected layer."
            icon.name: "edit-clear"
            enabled: root.editor.layerExists
            onClicked: root.editor.clearZones()
        }
    }
}
