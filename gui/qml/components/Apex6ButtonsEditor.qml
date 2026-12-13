// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import Apex5

ColumnLayout {
    id: root
    property Apex6ButtonsModel editor: App.profile.nativeButtons
    spacing: Kirigami.Units.largeSpacing
    visible: App.profile.loaded

    Kirigami.InlineMessage {
        Layout.fillWidth: true
        visible: root.editor.error !== ""
        text: root.editor.error
        type: Kirigami.MessageType.Error
        objectName: "nativeMappingError"
    }

    FormCard.FormCard {
        EditorComboBox {
            objectName: "nativeLayer"
            text: "Mapping layer"
            description: "Use a Hold Shift or Toggle Shift action on the base layer to activate another layer."
            labels: root.editor.layerNames
            editorIndex: root.editor.layer
            onActivated: (index) => root.editor.layer = index
        }
        FormCard.FormButtonDelegate {
            objectName: "nativeCreateLayer"
            visible: !root.editor.layerExists
            text: "Create this layer"
            icon.name: "list-add"
            onClicked: root.editor.createLayer()
        }
        FormComboBox {
            objectName: "nativeSource"
            text: "Button"
            enabled: root.editor.layerExists
            model: root.editor.sourceNames
            currentIndex: root.editor.source
            onActivated: (index) => root.editor.source = index
        }
        FormCard.FormTextDelegate {
            text: root.editor.bindingState
            description: "Changes stay in this editor until you Apply or Save profile."
        }
    }

    Kirigami.InlineMessage {
        Layout.fillWidth: true
        visible: root.editor.playbackWarning !== ""
        text: root.editor.playbackWarning
        type: Kirigami.MessageType.Warning
    }

    FormCard.FormCard {
        visible: root.editor.layerExists
        FormCard.FormTextDelegate {
            visible: !root.editor.editable
            text: "Contains an unsupported action"
            description: "The stored actions are preserved. Reset this button to remove its override before creating a replacement."
        }
        EditorComboBox {
            objectName: "nativeAction"
            visible: root.editor.actionNames.length > 0
            text: "Action"
            labels: root.editor.actionNames
            editorIndex: root.editor.action
            onActivated: (index) => root.editor.action = index
        }
        FormComboBox {
            objectName: "nativeActivator"
            visible: root.editor.actionNames.length > 0
            enabled: root.editor.editable
            text: "When"
            model: root.editor.activatorNames
            Binding on currentIndex { value: root.editor.activator; restoreMode: Binding.RestoreNone }
            onActivated: (index) => root.editor.activator = index
        }
        FormComboBox {
            objectName: "nativeTarget"
            visible: root.editor.actionNames.length > 0
            enabled: root.editor.editable
            text: "Output"
            model: root.editor.targetNames
            Binding on currentIndex { value: root.editor.target; restoreMode: Binding.RestoreNone }
            onActivated: (index) => root.editor.target = index
        }
        ColumnLayout {
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.largeSpacing
            visible: root.editor.actionNames.length > 0 && root.editor.editable
            Apex6ActionField { Layout.fillWidth: true; editor: root.editor; fieldIndex: 0 }
            Apex6ActionField { Layout.fillWidth: true; editor: root.editor; fieldIndex: 1 }
        }
        FormCard.FormButtonDelegate {
            objectName: "nativeAddAction"
            text: "Add action"
            icon.name: "list-add"
            enabled: root.editor.editable && root.editor.actionNames.length < 5
            onClicked: root.editor.addAction()
        }
        FormCard.FormButtonDelegate {
            objectName: "nativeRemoveAction"
            text: "Remove selected action"
            icon.name: "list-remove"
            enabled: root.editor.editable && root.editor.actionNames.length > 0
            onClicked: root.editor.removeAction()
        }
        FormCard.FormButtonDelegate {
            objectName: "nativeResetButton"
            text: "Reset this button"
            description: "Remove this button's override from the selected layer."
            icon.name: "edit-undo"
            onClicked: root.editor.resetButton()
        }
    }

    FormCard.FormHeader { title: "Press timing · all layers" }
    FormCard.FormCard {
        FormCard.FormTextDelegate {
            objectName: "nativeFixedLongPress"
            visible: root.editor.fixedLongPress > 0
            text: "Long press · " + root.editor.fixedLongPress + " ms"
            description: "This firmware ignores the stored value of " + root.editor.longPress
                         + " ms. The editor preserves it."
        }
        ColumnLayout {
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.largeSpacing
            RowLayout {
                visible: root.editor.fixedLongPress === 0
                Controls.Label { text: "Long press (ms)"; Layout.fillWidth: true }
                EditorSpinBox {
                    objectName: "nativeLongPress"
                    from: 1
                    to: 65535
                    Binding on value { value: root.editor.longPress; restoreMode: Binding.RestoreNone }
                    onValueModified: root.editor.longPress = value
                }
            }
            RowLayout {
                Controls.Label { text: "Double press (ms)"; Layout.fillWidth: true }
                EditorSpinBox {
                    objectName: "nativeDoublePress"
                    from: 1
                    to: 65535
                    Binding on value { value: root.editor.doublePress; restoreMode: Binding.RestoreNone }
                    onValueModified: root.editor.doublePress = value
                }
            }
        }
        FormCard.FormTextDelegate {
            text: "Output depends on controller mode"
            description: "Keyboard, mouse and consumer outputs depend on the controller's connection mode. Their IDs and modifier masks use the native mapping values."
        }
    }
}
