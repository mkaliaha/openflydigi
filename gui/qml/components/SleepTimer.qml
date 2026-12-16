// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import OpenFlydigi

// Keep steps and focus changes local. Apply and Enter are the only paths
// to the controller, and both use the complete number still in the field.
FormCard.AbstractFormDelegate {
    id: root
    required property int minutes
    required property int maximum
    required property bool writing
    signal writeRequested(int minutes)
    property int draft: -1

    background: null
    onWritingChanged: if (!writing) draft = -1
    onEnabledChanged: if (!enabled) draft = -1
    Connections {
        target: App.navigation
        function onFinishInput() { root.draft = -1 }
    }

    contentItem: RowLayout {
        spacing: Kirigami.Units.smallSpacing
        ColumnLayout {
            Layout.fillWidth: true
            spacing: Kirigami.Units.smallSpacing
            Controls.Label {
                Layout.fillWidth: true
                text: "Sleep after (minutes)"
                wrapMode: Text.WordWrap
            }
            Controls.Label {
                objectName: root.visible ? "sleepExplanation" : ""
                Layout.fillWidth: true
                color: Kirigami.Theme.disabledTextColor
                wrapMode: Text.WordWrap
                text: root.writing ? "Applying…"
                    : field.wanted === 0 ? "The pad never sleeps on its own" : "Zero disables automatic sleep."
            }
        }
        EditorSpinBox {
            id: field
            objectName: root.visible ? "sleepMinutes" : ""
            Accessible.name: "Sleep after (minutes)"
            explicitApply: true
            enabled: !root.writing
            from: 0
            to: root.maximum
            readonly property real wanted: pending ? typed : value
            Binding on value {
                value: root.draft >= 0 ? root.draft : root.minutes
                restoreMode: Binding.RestoreNone
            }
            onValueModified: if (enabled) root.draft = value === root.minutes ? -1 : value
            onInputRetired: root.draft = -1
            onApplyRequested: apply.submit()
        }
        Controls.Button {
            id: apply
            objectName: root.visible ? "applySleepButton" : ""
            focusPolicy: Qt.TabFocus
            text: "Apply"
            Accessible.name: "Apply sleep time"
            enabled: field.enabled && !field.invalid && field.wanted !== root.minutes
            function submit() {
                if (enabled && field.commitEdit() && field.value !== root.minutes)
                    root.writeRequested(field.value)
            }
            onClicked: submit()
        }
    }
}
