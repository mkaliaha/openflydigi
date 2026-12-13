// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Templates as Templates
import Apex5

// The KDE style submits every acceptable prefix from its content item.
// Leave Return, focus loss and arrow steps to SpinBox itself. An unsubmitted
// number belongs only to the editor and controller where typing started.
Controls.SpinBox {
    id: root
    property int revision: App.draftRevision
    editable: true
    wheelEnabled: false

    onRevisionChanged: input.cancelEdit()
    onEnabledChanged: if (!enabled) input.cancelEdit()

    // Validate the whole string. Filtering digits as they arrive can turn
    // an out-of-range 1000 into a perfectly valid 100.
    valueFromText: (text, locale) => {
        if (!root.enabled)
            return root.value
        let n
        try {
            n = Number.fromLocaleString(locale, text)
        } catch (error) {
            n = NaN
        }
        if (Number.isInteger(n) && n >= root.from && n <= root.to)
            return n
        root.Controls.ToolTip.show("Enter a whole number from " + root.from + " to " + root.to + ".", 3000)
        return root.value
    }

    contentItem: Templates.TextField {
        id: input
        z: 2
        Binding on text { value: root.displayText; restoreMode: Binding.RestoreNone }
        font: root.font
        color: root.palette.text
        selectionColor: root.palette.highlight
        selectedTextColor: root.palette.highlightedText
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

        function cancelEdit() {
            text = root.textFromValue(root.value, root.locale)
        }
        Keys.onEscapePressed: cancelEdit()
    }
}
