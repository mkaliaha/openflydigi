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
        capture.listening = false
        capture.unsupported = false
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
        Controls.Button {
            objectName: "gpa6ChooseKey"
            Layout.fillWidth: true
            text: root.editor.keyboardKey
            icon.name: "arrow-down"
            Accessible.name: "Choose key, " + text
            onClicked: {
                search.clear()
                picker.open()
            }

            Controls.Popup {
                id: picker
                objectName: "gpa6KeyPicker"
                anchors.centerIn: Controls.Overlay.overlay
                z: Kirigami.OverlayZStacking.z
                implicitWidth: Kirigami.Units.gridUnit * 18
                implicitHeight: Kirigami.Units.gridUnit * 18
                margins: Kirigami.Units.largeSpacing
                modal: true
                focus: true
                // Accept typing immediately. The desktop fade otherwise
                // finishes after the first key and resets the search result.
                enter: null
                exit: null
                onOpened: {
                    keys.currentIndex = keys.model.findIndex(item => item.usage === root.usage.value)
                    keys.positionViewAtIndex(keys.currentIndex, ListView.Center)
                    search.forceActiveFocus()
                }

                function choose(index: int) {
                    if (!opened || index < 0 || index >= keys.count)
                        return
                    const usage = keys.model[index].usage
                    close()
                    root.editor.setKeyboard(usage, root.mask.value)
                }

                contentItem: ColumnLayout {
                    Controls.TextField {
                        id: search
                        objectName: "gpa6KeySearch"
                        Layout.fillWidth: true
                        placeholderText: "Search keys…"
                        Accessible.name: "Search keyboard keys"
                        Keys.onDownPressed: keys.incrementCurrentIndex()
                        Keys.onUpPressed: keys.decrementCurrentIndex()
                        onAccepted: picker.choose(keys.currentIndex)
                    }
                    ListView {
                        id: keys
                        objectName: "gpa6KeyResults"
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        clip: true
                        highlightMoveDuration: 0
                        model: picker.visible ? root.editor.keyboardChoices(search.text) : []
                        onModelChanged: currentIndex = count ? 0 : -1
                        Controls.ScrollBar.vertical: Controls.ScrollBar { }
                        delegate: Controls.ItemDelegate {
                            required property int index
                            required property var modelData
                            width: keys.width
                            text: modelData.name
                            highlighted: ListView.isCurrentItem
                            onClicked: picker.choose(index)
                        }
                        Controls.Label {
                            anchors.centerIn: parent
                            visible: keys.count === 0
                            text: "No matching keys"
                        }
                    }
                }
            }
        }
        Controls.Button {
            id: capture
            objectName: "gpa6CaptureKey"
            property bool listening: false
            property bool unsupported: false
            property var pending: null
            text: listening ? "Cancel" : "Press to bind"
            icon.name: listening ? "dialog-cancel" : "input-keyboard"
            onClicked: {
                forceActiveFocus()
                unsupported = false
                pending = null
                listening = !listening
            }
            onActiveFocusChanged: if (!activeFocus) listening = false
            Connections {
                target: root.Window.window
                function onActiveChanged() {
                    if (!root.Window.active)
                        capture.listening = false
                }
            }
            Keys.onShortcutOverride: event => event.accepted = listening
            Keys.onPressed: event => {
                if (!listening)
                    return
                event.accepted = true
                if (event.isAutoRepeat)
                    return
                if (event.key === Qt.Key_Escape) {
                    listening = false
                    return
                }
                if (pending?.usage)
                    return
                pending = root.editor.shortcut(event.key, event.nativeScanCode,
                                               event.modifiers, pending?.mask ?? 0)
                if (pending.usage === undefined) {
                    unsupported = true
                    listening = false
                }
            }
            Keys.onReleased: event => {
                if (!listening)
                    return
                event.accepted = true
                if (!event.isAutoRepeat && pending) {
                    listening = false
                    root.editor.setKeyboard(pending.usage, pending.mask)
                }
            }
        }
    }

    Controls.Label {
        Layout.fillWidth: true
        visible: text !== ""
        wrapMode: Text.WordWrap
        text: capture.listening ? "Press a key or shortcut. Esc cancels."
              : capture.unsupported ? "Key not recognized. Choose a key from the list."
              : root.advanced ? "" : root.usage.warning
    }

    GridLayout {
        Layout.fillWidth: true
        columns: 2
        columnSpacing: Kirigami.Units.largeSpacing
        rowSpacing: 0
        Repeater {
            model: root.editor.modifierNames
            delegate: Controls.CheckBox {
                id: modifier
                required property int index
                required property string modelData
                readonly property int bit: 1 << index
                readonly property bool selected: (root.mask.value & bit) !== 0
                objectName: "gpa6Modifier" + index
                Layout.row: index % 4
                Layout.column: Math.floor(index / 4)
                Layout.fillWidth: true
                text: modelData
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
