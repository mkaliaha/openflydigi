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
        capture.error = ""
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
            property string error
            property int pendingUsage
            property int pendingMask
            // A shortcut finishes on the first release, but the other keys can
            // still repeat. Keep their events away from the button and dialog.
            readonly property var heldKeys: new Set()
            text: listening ? "Cancel" : "Press to bind"
            icon.name: listening ? "dialog-cancel" : "input-keyboard"
            onClicked: {
                forceActiveFocus()
                error = ""
                pendingUsage = 0
                pendingMask = 0
                listening = !listening
            }
            function loseFocus() {
                listening = false
                heldKeys.clear()
            }
            onActiveFocusChanged: if (!activeFocus) loseFocus()
            Connections {
                target: root.Window.window
                function onActiveChanged() {
                    if (!root.Window.active)
                        capture.loseFocus()
                }
            }
            Keys.onShortcutOverride: event => {
                // Overrides lack scan codes, and releasing Shift can change the
                // logical key. Block repeat shortcuts until the chord is up.
                event.accepted = listening || (event.isAutoRepeat && heldKeys.size > 0)
            }
            Keys.onPressed: event => handleKey(event, true)
            Keys.onReleased: event => handleKey(event, false)

            function handleKey(event, pressed: bool) {
                // Keep scan codes distinct from fallback Qt keys.
                const id = event.nativeScanCode || -event.key
                if (!listening && !heldKeys.has(id))
                    return
                event.accepted = true
                if (event.isAutoRepeat)
                    return
                if (pressed)
                    heldKeys.add(id)
                else
                    heldKeys.delete(id)
                if (!listening)
                    return
                const keypad = Boolean(event.modifiers & Qt.KeypadModifier)
                recordKey(root.editor.captureKey(event.key, event.nativeScanCode, keypad), pressed)
            }

            function recordKey(key: var, pressed: bool) {
                const { usage, mask, cancel } = key
                if (!pressed) {
                    // A key already down before capture cannot finish this shortcut.
                    if ((usage && usage === pendingUsage) || (mask & pendingMask)) {
                        listening = false
                        root.editor.setKeyboard(pendingUsage, pendingMask)
                    }
                    return
                }
                if (cancel) {
                    listening = false
                } else if (usage === undefined) {
                    error = "Key not recognized. Choose a key from the list."
                    listening = false
                } else if (usage && pendingUsage && usage !== pendingUsage) {
                    error = "Use one key at a time with any modifiers. The binding is unchanged."
                    listening = false
                } else {
                    pendingUsage = usage || pendingUsage
                    pendingMask |= mask
                }
            }
        }
    }

    Controls.Label {
        objectName: "gpa6CaptureMessage"
        Layout.fillWidth: true
        visible: text !== ""
        wrapMode: Text.WordWrap
        text: capture.listening ? "Press a key or shortcut. Esc cancels."
              : capture.error || (root.advanced ? "" : root.usage.warning)
    }

    GridLayout {
        Layout.fillWidth: true
        columns: 2
        columnSpacing: Kirigami.Units.largeSpacing
        rowSpacing: 0
        Repeater {
            model: root.editor.modifierOptions
            delegate: Controls.CheckBox {
                id: modifier
                required property int index
                required property var modelData
                readonly property int bit: modelData.mask
                readonly property bool selected: (root.mask.value & bit) !== 0
                objectName: "gpa6Modifier" + index
                Layout.row: index % 4
                Layout.column: Math.floor(index / 4)
                Layout.fillWidth: true
                text: modelData.name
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
