// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import OpenFlydigi

ColumnLayout {
    id: root
    required property Gpa6AnalogModel editor
    required property Gpa6MotionMappingModel motion
    Gpa6AnalogEditor { Layout.fillWidth: true; editor: root.editor }
    Loader {
        Layout.fillWidth: true
        active: root.motion.available
        visible: active
        sourceComponent: Gpa6MotionMappingEditor { editor: root.motion }
    }
}
