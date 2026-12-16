// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Templates as Templates
import org.kde.kirigami as Kirigami
import OpenFlydigi

// The KDE style submits every acceptable prefix from its content item.
// Leave whole-number edits to SpinBox. An unsubmitted
// number belongs only to the editor and controller where typing started.
Controls.SpinBox {
    id: root
    // A verified Apply can advance the draft while the user is already
    // typing the next value. Only a replacement retires that input.
    readonly property Gpa6Controller controller: App.navigation.currentGpa6
    signal inputRetired()
    property int multiple: 1
    property bool explicitApply: false
    signal applyRequested()
    readonly property bool pending: input.activeFocus && input.text !== textFromValue(value, locale)
    readonly property real typed: parse(input.text, locale)
    readonly property bool invalid: pending && (!Number.isInteger(typed) || typed < from || typed > to
                                                || typed % multiple !== 0)
    editable: true
    wheelEnabled: false

    onControllerChanged: inputRetired()
    onInputRetired: cancelEdit()
    onEnabledChanged: if (!enabled) cancelEdit()
    Connections {
        target: root.controller
        function onProfileReplacing() { root.inputRetired() }
    }
    Connections {
        target: App.profile
        enabled: !root.controller
        function onLoadedChanged() { root.inputRetired() }
    }

    // Validate the whole string. Filtering digits as they arrive can turn
    // an out-of-range 1000 into a perfectly valid 100.
    function parse(text: string, locale: var): real {
        try {
            return Number.fromLocaleString(locale, text)
        } catch (error) {
            return NaN
        }
    }

    Controls.ToolTip.visible: invalid
    Controls.ToolTip.text: "Enter a whole number from " + from + " to " + to
        + (multiple > 1 ? " in multiples of " + multiple : "") + "."

    valueFromText: (text, locale) => {
        if (!root.enabled)
            return root.value
        const n = root.parse(text, locale)
        if (Number.isInteger(n) && n >= root.from && n <= root.to)
            return n
        return root.value
    }

    function commitEdit(): bool {
        if (!pending)
            return true
        // Focus loss submits the full text. The model may reject even
        // in-range values, e.g. a zone active at the trigger's rest point.
        const wanted = typed
        focus = false
        return value === wanted
    }

    function cancelEdit() {
        input.text = textFromValue(value, locale)
    }

    function finishBeforeDiscard() {
        // Opening the discard prompt takes focus. Never let that send a
        // controller-wide setting, or change the draft after asking.
        if (explicitApply)
            inputRetired()
        else
            commitEdit()
    }

    // SpinBox normally steps its last committed value. While typing, step
    // the visible number once instead.
    function stepTyped(direction: int) {
        if (invalid)
            return
        const next = Math.max(from, Math.min(to, typed + direction * multiple))
        if (next !== value) {
            value = next
            valueModified()
        } else {
            cancelEdit()
        }
    }

    MouseArea {
        enabled: root.pending
        anchors.fill: parent
        z: 1
        onPressed: mouse => {
            const up = root.up.indicator
            const down = root.down.indicator
            if (up.contains(mapToItem(up, mouse.x, mouse.y)))
                root.stepTyped(1)
            else if (down.contains(mapToItem(down, mouse.x, mouse.y)))
                root.stepTyped(-1)
            else
                mouse.accepted = false
        }
    }

    contentItem: Templates.TextField {
        id: input
        z: 2
        Binding on text { value: root.displayText; restoreMode: Binding.RestoreNone }
        font: root.font
        // The desktop style paints a Kirigami View background even when
        // the platform plugin supplies a different application palette.
        color: Kirigami.Theme.textColor
        selectionColor: Kirigami.Theme.highlightColor
        selectedTextColor: Kirigami.Theme.highlightedTextColor
        verticalAlignment: TextInput.AlignVCenter
        selectByMouse: true
        clip: true
        implicitWidth: metrics.width + 2
        TextMetrics {
            id: metrics
            text: root.textFromValue(root.to, root.locale)
            font: root.font
        }
        inputMethodHints: root.inputMethodHints
        Accessible.name: root.Accessible.name
        Accessible.description: root.Accessible.description

        Keys.onEscapePressed: root.explicitApply ? root.inputRetired() : root.cancelEdit()
        Keys.onPressed: event => {
            if (root.explicitApply && (event.key === Qt.Key_Return || event.key === Qt.Key_Enter)) {
                event.accepted = true
                root.applyRequested()
            } else if (root.pending && (event.key === Qt.Key_Up || event.key === Qt.Key_Down)) {
                event.accepted = true
                root.stepTyped(event.key === Qt.Key_Up ? 1 : -1)
            }
        }
    }
}
