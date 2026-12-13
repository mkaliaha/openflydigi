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
    readonly property bool preparing: recorder && running && !App.vader5.recording
    FormCard.FormButtonDelegate {
        objectName: root.recorder ? "vaderRecordMacro" : "vaderVibrationTest"
        text: root.preparing ? "Cancel recording setup"
            : root.recorder ? (root.running ? "Stop recording" : "Record a macro")
                            : (root.running ? "Stop vibration test" : "Test vibration for 10 seconds")
        description: root.preparing ? "Preparing the selected gamepad. Wait for Stop recording before pressing buttons."
            : root.recorder
            ? "Record gamepad buttons, D-pad and trigger presses using the new macro ID. Recording stops at 32 steps or after 30 seconds. "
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
