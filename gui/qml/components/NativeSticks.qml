// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import Apex5

ColumnLayout {
    id: root
    required property Apex6AnalogModel editor
    required property Apex6MotionMappingModel motion
    Apex6AnalogEditor { Layout.fillWidth: true; editor: root.editor }
    Loader {
        Layout.fillWidth: true
        active: root.motion.available
        visible: active
        sourceComponent: Apex6MotionMappingEditor { editor: root.motion }
    }
}
