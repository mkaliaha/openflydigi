// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import OpenFlydigi
import QtQuick.Layouts
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami

RowLayout {
    id: root
    required property TargetFields editor
    required property int fieldIndex
    readonly property var spec: editor.fields[fieldIndex]
    visible: spec.visible
    spacing: Kirigami.Units.largeSpacing

    Controls.Label {
        text: root.spec.label + (root.spec.warning ? "\n" + root.spec.warning : "")
        Layout.fillWidth: true
        wrapMode: Text.WordWrap
    }
    Controls.ComboBox {
        objectName: "nativeFieldChoice" + root.fieldIndex
        visible: root.spec.choices.length > 0
        model: root.spec.choices
        displayText: root.spec.storedLabel || currentText
        Binding on currentIndex {
            value: root.spec.selected
            restoreMode: Binding.RestoreNone
        }
        wheelEnabled: false
        Layout.preferredWidth: Kirigami.Units.gridUnit * 12
        onActivated: (index) => root.editor.setField(root.fieldIndex, index)
    }
    EditorSpinBox {
        objectName: "nativeFieldValue" + root.fieldIndex
        visible: root.spec.choices.length === 0
        // Keep the exact legacy value visible. The model still validates
        // new input against the destination range, including typed edits.
        from: Math.min(root.spec.minimum, root.spec.value)
        to: Math.max(root.spec.maximum, root.spec.value)
        multiple: root.spec.step
        Binding on value {
            value: root.spec.value
            restoreMode: Binding.RestoreNone
        }
        // A single arrow press can always reach the nearest legal value.
        stepSize: Math.max(root.spec.step, root.spec.value - root.spec.maximum,
                          root.spec.minimum - root.spec.value)
        onValueModified: root.editor.setField(root.fieldIndex, value)
    }
}
