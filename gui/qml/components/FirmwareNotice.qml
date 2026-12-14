// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

// Each page supplies a live condition from its own model. A selected
// controller and a selected dock can belong to different devices.
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

Kirigami.InlineMessage {
    required property bool applies
    required property string symptom
    required property string workaround

    Layout.fillWidth: true
    Layout.leftMargin: Kirigami.Units.largeSpacing
    Layout.rightMargin: Kirigami.Units.largeSpacing
    visible: applies
    type: Kirigami.MessageType.Information
    text: symptom + " " + workaround
}
