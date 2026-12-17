// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami
import OpenFlydigi

Kirigami.Dialog {
    id: root
    objectName: "gpa6MacroDialog"
    required property Gpa6MacrosModel editor
    required property bool available
    readonly property var steps: editor.stepRows
    readonly property bool canEdit: available && visible && editor.macroId >= 0
    readonly property EditorSpinBox field: body.input

    title: "Macro " + editor.macroId + " · " + editor.layerNames[editor.layer]
    preferredWidth: Kirigami.Units.gridUnit * 40
    closePolicy: Controls.Popup.CloseOnEscape
    standardButtons: Kirigami.Dialog.NoButton
    onOpened: sequence.revealStep()

    ColumnLayout {
        id: body
        readonly property EditorSpinBox input: Window.window?.activeFocusItem?.parent as EditorSpinBox
        enabled: root.canEdit
        spacing: 0

        ColumnLayout {
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.largeSpacing * 2
            spacing: Kirigami.Units.largeSpacing

            RowLayout {
                Layout.fillWidth: true
                spacing: Kirigami.Units.largeSpacing
                ColumnLayout {
                    Layout.fillWidth: true
                    visible: root.editor.namesSupported
                    Controls.Label { text: "Name" }
                    Controls.TextField {
                        objectName: "gpa6MacroName"
                        Layout.fillWidth: true
                        Layout.preferredWidth: Kirigami.Units.gridUnit * 10
                        Accessible.name: "Macro name"
                        placeholderText: "Optional name"
                        Binding on text { value: root.editor.name; restoreMode: Binding.RestoreNone }
                        onTextEdited: root.editor.name = text
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    visible: root.editor.editable
                    Controls.Label { text: "Playback" }
                    Controls.ComboBox {
                        objectName: "gpa6MacroMode"
                        Layout.fillWidth: true
                        Layout.preferredWidth: Kirigami.Units.gridUnit * 15
                        Accessible.name: "Playback"
                        wheelEnabled: false
                        model: root.editor.modeNames
                        Binding on currentIndex { value: root.editor.mode; restoreMode: Binding.RestoreNone }
                        onActivated: (index) => root.editor.mode = index
                    }
                }
                ColumnLayout {
                    Controls.Label { text: "Repeat gap (ms)" }
                    EditorSpinBox {
                        objectName: "gpa6MacroInterval"
                        Accessible.name: "Repeat gap in milliseconds"
                        Layout.fillWidth: true
                        from: 0
                        // Preserve out-of-range stored gaps until explicitly edited.
                        to: Math.max(10000, root.editor.interval)
                        Binding on value { value: root.editor.interval; restoreMode: Binding.RestoreNone }
                        onValueModified: root.editor.interval = value
                    }
                }
            }

            Controls.Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                visible: !root.editor.editable || root.editor.mode === 3
                text: !root.editor.editable
                    ? "The stored sequence is read-only (playback " + root.editor.storedMode
                      + "). Editing the name or repeat gap preserves the steps."
                    : "Hold keeps outputs active until released or stopped. It cannot include stick movements."
            }

            Kirigami.Separator {
                Layout.fillWidth: true
                Layout.topMargin: Kirigami.Units.smallSpacing
                Layout.bottomMargin: Kirigami.Units.smallSpacing
            }

            GridLayout {
                Layout.fillWidth: true
                columns: width < Kirigami.Units.gridUnit * 33 ? 1 : 2
                columnSpacing: Kirigami.Units.largeSpacing * 2
                rowSpacing: Kirigami.Units.largeSpacing

                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.alignment: Qt.AlignTop
                    Layout.preferredWidth: Kirigami.Units.gridUnit * 18
                    spacing: Kirigami.Units.largeSpacing

                    RowLayout {
                        Kirigami.Heading { level: 4; text: "Sequence"; Layout.fillWidth: true }
                        Controls.Label {
                            text: root.editor.stepCount + " of 32 steps · " + root.editor.duration + " ms"
                            color: Kirigami.Theme.disabledTextColor
                        }
                    }

                    Controls.Frame {
                        Layout.fillWidth: true
                        Layout.preferredHeight: Kirigami.Units.gridUnit * 12
                        padding: 1

                        ListView {
                            id: sequence
                            objectName: "gpa6MacroStep"
                            anchors.fill: parent
                            clip: true
                            boundsBehavior: Flickable.StopAtBounds
                            Controls.ScrollBar.vertical: Controls.ScrollBar { id: scrollBar }

                            // Rebuilding a list model on every edit resets scrolling
                            // and focus. Only insert or retire rows when the count changes.
                            model: root.steps.length
                            currentIndex: count > 0 ? root.editor.step : -1
                            function revealStep() {
                                if (root.visible && currentIndex >= 0)
                                    positionViewAtIndex(currentIndex, ListView.Contain)
                            }
                            onCurrentIndexChanged: Qt.callLater(revealStep)
                            onCountChanged: Qt.callLater(revealStep)
                            highlightMoveDuration: 0
                            keyNavigationEnabled: false
                            Keys.onUpPressed: root.editor.step--
                            Keys.onDownPressed: root.editor.step++
                            delegate: Controls.ItemDelegate {
                                id: stepRow
                                required property int index
                                readonly property var step: root.steps[index] ?? ({ event: "", target: "", delay: 0 })
                                objectName: "gpa6MacroStep_" + index
                                width: sequence.width - (scrollBar.visible ? scrollBar.width : 0)
                                highlighted: ListView.isCurrentItem
                                Accessible.name: (index + 1) + ". " + step.event + " " + step.target + " after " + step.delay + " ms"
                                onClicked: root.editor.step = index
                                contentItem: RowLayout {
                                    spacing: Kirigami.Units.largeSpacing
                                    Controls.Label {
                                        Layout.preferredWidth: Kirigami.Units.gridUnit * 1.2
                                        horizontalAlignment: Text.AlignRight
                                        text: stepRow.index + 1
                                        opacity: 0.7
                                    }
                                    Controls.Label {
                                        Layout.fillWidth: true
                                        Layout.preferredWidth: 0
                                        wrapMode: Text.Wrap
                                        text: stepRow.step.event + " " + stepRow.step.target
                                    }
                                    Controls.Label {
                                        text: "+" + stepRow.step.delay + " ms"
                                        opacity: 0.8
                                    }
                                }
                            }
                            Controls.Label {
                                anchors.centerIn: parent
                                visible: !sequence.count
                                text: "No steps yet"
                                color: Kirigami.Theme.disabledTextColor
                            }
                        }
                    }
                    RowLayout {
                        visible: root.editor.editable
                        Controls.Button {
                            objectName: "gpa6MacroAddStep"
                            text: "Add step"
                            icon.name: "list-add"
                            enabled: root.editor.stepCount < 32
                            onClicked: root.editor.addStep()
                        }
                        Item { Layout.fillWidth: true }
                        Controls.ToolButton {
                            objectName: "gpa6MacroMoveUp"
                            text: "Move earlier"
                            icon.name: "go-up"
                            display: Controls.AbstractButton.IconOnly
                            Controls.ToolTip.visible: hovered || visualFocus
                            Controls.ToolTip.text: text
                            enabled: root.editor.step > 0
                            onClicked: root.editor.moveStep(-1)
                        }
                        Controls.ToolButton {
                            objectName: "gpa6MacroMoveDown"
                            text: "Move later"
                            icon.name: "go-down"
                            display: Controls.AbstractButton.IconOnly
                            Controls.ToolTip.visible: hovered || visualFocus
                            Controls.ToolTip.text: text
                            enabled: root.editor.step + 1 < root.editor.stepCount
                            onClicked: root.editor.moveStep(1)
                        }
                        Controls.ToolButton {
                            objectName: "gpa6MacroRemoveStep"
                            text: "Remove step"
                            icon.name: "list-remove"
                            display: Controls.AbstractButton.IconOnly
                            Controls.ToolTip.visible: hovered || visualFocus
                            Controls.ToolTip.text: text
                            enabled: root.editor.stepCount > 0
                            onClicked: root.editor.removeStep()
                        }
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.alignment: Qt.AlignTop
                    Layout.preferredWidth: Kirigami.Units.gridUnit * 18
                    visible: root.editor.editable && root.editor.stepCount > 0
                    spacing: Kirigami.Units.largeSpacing

                    Kirigami.Heading { level: 4; text: "Step " + (root.editor.step + 1) }
                    RowLayout {
                        Controls.Label { text: "Event"; Layout.fillWidth: true }
                        Controls.ComboBox {
                            objectName: "gpa6MacroEvent"
                            Layout.preferredWidth: Kirigami.Units.gridUnit * 12
                            Accessible.name: "Event"
                            wheelEnabled: false
                            model: ["Press", "Release"]
                            Binding on currentIndex { value: root.editor.stepEvent; restoreMode: Binding.RestoreNone }
                            onActivated: (index) => root.editor.stepEvent = index
                        }
                    }
                    RowLayout {
                        Controls.Label { text: "Output"; Layout.fillWidth: true }
                        Controls.ComboBox {
                            objectName: "gpa6MacroTarget"
                            Layout.preferredWidth: Kirigami.Units.gridUnit * 12
                            Accessible.name: "Output"
                            wheelEnabled: false
                            model: root.editor.targetNames
                            Binding on currentIndex { value: root.editor.target; restoreMode: Binding.RestoreNone }
                            onActivated: (index) => root.editor.target = index
                        }
                    }
                    Gpa6ActionField { editor: root.editor.targetFields; fieldIndex: 0; Layout.fillWidth: true }
                    Gpa6ActionField { editor: root.editor.targetFields; fieldIndex: 1; Layout.fillWidth: true }
                    RowLayout {
                        Controls.Label { text: "Delay before step (ms)"; Layout.fillWidth: true; wrapMode: Text.WordWrap }
                        EditorSpinBox {
                            objectName: "gpa6MacroDelay"
                            Accessible.name: "Delay before step in milliseconds"
                            from: 0
                            to: 65535
                            Binding on value { value: root.editor.delay; restoreMode: Binding.RestoreNone }
                            onValueModified: root.editor.delay = value
                        }
                    }
                }
            }

            Kirigami.InlineMessage {
                objectName: "gpa6RecordingFull"
                Layout.fillWidth: true
                visible: root.editor.recordingFull
                text: "Recording stopped at 32 steps. Check the final presses and releases."
                type: Kirigami.MessageType.Information
            }
            Kirigami.InlineMessage {
                objectName: "gpa6MacroPlaybackWarning"
                Layout.fillWidth: true
                visible: text !== ""
                text: root.editor.playbackWarning
                type: Kirigami.MessageType.Warning
            }
            Kirigami.InlineMessage {
                objectName: "gpa6MacroValidation"
                Layout.fillWidth: true
                visible: text !== ""
                text: root.editor.error || root.editor.validation
                type: Kirigami.MessageType.Error
            }
        }
    }

    footer: Controls.ToolBar {
        position: Controls.ToolBar.Footer
        contentItem: RowLayout {
            enabled: root.canEdit
            Controls.Button {
                objectName: "gpa6MacroDiscard"
                text: "Discard draft"
                icon.name: "edit-undo"
                enabled: root.editor.draftDirty
                onClicked: {
                    root.editor.discard()
                    root.close()
                }
            }
            Item { Layout.fillWidth: true }
            Controls.Button {
                objectName: "gpa6MacroClose"
                text: root.editor.draftDirty || root.field?.pending ? "Keep draft" : "Close"
                onClicked: root.close()
            }
            Controls.Button {
                objectName: "gpa6MacroCommit"
                text: "Update macro"
                icon.name: "dialog-ok"
                // Submit a first edit or a correction still in the focused field.
                enabled: root.field?.pending ? !root.field.invalid : root.editor.canCommit
                focusPolicy: Qt.TabFocus
                onClicked: {
                    if (root.field?.commitEdit() !== false && root.editor.canCommit) {
                        root.editor.commit()
                        if (!root.editor.draftDirty)
                            root.close()
                    }
                }
            }
        }
    }
}
