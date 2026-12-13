// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import org.kde.kirigamiaddons.formcard as FormCard
import Apex5

FormCard.FormCard {
    id: root
    required property string action
    readonly property bool recorder: action === "record"
    readonly property bool running: App.vader5.liveAction === action
    FormCard.FormButtonDelegate {
        objectName: root.recorder ? "vaderRecordMacro" : "vaderVibrationTest"
        text: root.recorder ? (root.running ? "Stop recording" : "Record a macro")
                            : (root.running ? "Stop vibration test" : "Test vibration for 10 seconds")
        description: root.recorder
            ? "Record gamepad buttons, D-pad and trigger presses for up to 30 seconds. "
              + "Review the draft, choose Update macro, then bind it in this layer."
            : "Uses the settings on the pad. Hold either trigger past 20% to feel rumble. Release both to stop."
        icon.name: root.running ? "media-playback-stop" : root.recorder ? "media-record" : "media-playback-start"
        enabled: root.running || (App.vader5.editable && (!root.recorder || App.vader5.macros.canAdd))
        onClicked: {
            if (root.running)
                App.vader5.stopLive()
            else
                App.vader5.startLive(App.vader5.revision, root.action)
        }
    }
}
