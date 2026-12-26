// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami
import OpenFlydigi

ColumnLayout {
    id: root
    required property TargetFields editor
    required property var usage
    required property var mask
    readonly property bool advanced: numbers.checked
    spacing: Kirigami.Units.smallSpacing

    // A pending keystroke or search belongs only to the current action.
    function cancelInput() {
        capture.reset()
        picker.close()
    }
    onVisibleChanged: if (!visible) cancelInput()
    onEnabledChanged: if (!enabled) cancelInput()
    Connections {
        target: root.editor
        function onFieldsChanged() { root.cancelInput() }
    }

    RowLayout {
        Layout.fillWidth: true
        Controls.Label { text: "Key" }
        Gpa6KeyPicker {
            id: picker
            Layout.fillWidth: true
            editor: root.editor
            currentUsage: root.usage.value
            onChosen: key => root.editor.setKeyboard(key, root.mask.value)
        }
        Gpa6KeyCapture {
            id: capture
            editor: root.editor
            onCaptured: (key, modifiers) => root.editor.setKeyboard(key, modifiers)
        }
    }

    Controls.Label {
        objectName: "gpa6CaptureMessage"
        Layout.fillWidth: true
        visible: text !== ""
        wrapMode: Text.WordWrap
        text: capture.message || (root.advanced ? "" : root.usage.warning)
    }

    GridLayout {
        Layout.fillWidth: true
        columns: 2
        columnSpacing: Kirigami.Units.largeSpacing
        rowSpacing: 0
        Repeater {
            model: root.editor.modifierOptions
            delegate: Controls.CheckBox {
                id: modifier
                required property int index
                required property var modelData
                readonly property int bit: modelData.mask
                readonly property bool selected: (root.mask.value & bit) !== 0
                objectName: "gpa6Modifier" + index
                Layout.row: index % 4
                Layout.column: Math.floor(index / 4)
                Layout.fillWidth: true
                text: modelData.name
                enabled: (root.mask.value ^ bit) >= root.mask.minimum
                Binding on checked { value: modifier.selected; restoreMode: Binding.RestoreNone }
                onToggled: {
                    root.editor.setKeyboard(root.usage.value, root.mask.value ^ bit)
                    checked = selected
                }
            }
        }
    }

    Controls.ToolButton {
        id: numbers
        objectName: "gpa6KeyboardNumbers"
        text: "Numeric values"
        icon.name: checked ? "arrow-down" : "arrow-right"
        checkable: true
    }
}
