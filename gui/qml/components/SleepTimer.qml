// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import OpenFlydigi

// EditorSpinBox submits whole numbers on Return or focus loss. Keep that
// number across unrelated read-backs and combine repeated steps into one
// setting write. The page disables the editor when its pad is retired.
EditorSpinBox {
    id: root
    required property int minutes
    signal writeRequested(int minutes)

    Accessible.name: "Sleep after (minutes)"
    immediate: true
    from: 0

    property int submitted: -1
    Binding on value {
        value: root.submitted >= 0 ? root.submitted : root.minutes
        restoreMode: Binding.RestoreNone
    }

    onValueModified: if (enabled) {
        submitted = value
        settle.restart()
    }
    function cancelSubmission() {
        settle.stop()
        submitted = -1
    }
    onEnabledChanged: if (!enabled) cancelSubmission()
    onInputRetired: cancelSubmission()
    Connections {
        target: App.navigation
        // Never start a delayed write under a discard or quit prompt.
        function onFinishInput() { root.cancelSubmission() }
    }

    Timer {
        id: settle
        interval: 600
        onTriggered: {
            const wanted = root.submitted
            root.submitted = -1
            if (root.enabled && wanted >= 0 && wanted !== root.minutes)
                root.writeRequested(wanted)
        }
    }
}
