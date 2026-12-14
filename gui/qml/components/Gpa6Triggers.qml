// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import org.kde.kirigamiaddons.formcard as FormCard
import OpenFlydigi

ColumnLayout {
    id: root
    required property Gpa6AnalogModel editor
    required property Gpa6Controller controller
    readonly property bool scenes: controller.featureName("triggerScenes") !== ""
    Loader {
        Layout.fillWidth: true
        active: root.scenes
        visible: active
        sourceComponent: NativeFeature { controller: root.controller; sectionId: "triggerScenes" }
    }
    FormCard.FormHeader {
        visible: root.scenes
        title: "Response and action zones"
    }
    Gpa6AnalogEditor { Layout.fillWidth: true; editor: root.editor }
}
