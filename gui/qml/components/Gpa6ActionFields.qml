// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Layouts
import OpenFlydigi

ColumnLayout {
    id: root
    required property TargetFields editor
    readonly property bool showFields: !keyboard.visible || keyboard.advanced

    Gpa6KeyboardEditor {
        id: keyboard
        Layout.fillWidth: true
        editor: root.editor
        usage: first.spec
        mask: second.spec
        visible: editor.keyboardKey !== ""
    }
    Gpa6ActionField {
        id: first
        Layout.fillWidth: true
        editor: root.editor
        fieldIndex: 0
        visible: spec.visible && root.showFields
    }
    Gpa6ActionField {
        id: second
        Layout.fillWidth: true
        editor: root.editor
        fieldIndex: 1
        visible: spec.visible && root.showFields
    }
}
