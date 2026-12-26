// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls as Controls
import OpenFlydigi

Controls.Button {
    id: root
    required property TargetFields editor
    signal captured(int usage, int mask)

    objectName: "gpa6CaptureKey"
    property bool listening: false
    property string error
    readonly property string message: listening ? "Press a key or shortcut. Esc cancels." : error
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

    function reset() {
        listening = false
        error = ""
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
                root.loseFocus()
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
                captured(pendingUsage, pendingMask)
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
