// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import OpenFlydigi

// Stop stays available while the worker holds the selected controller.
ColumnLayout {
    id: root
    required property Gpa6Controller controller
    required property string action
    readonly property Gpa6Live live: controller.live
    readonly property bool recorder: action === "record"
    readonly property bool running: live.running === action
    readonly property bool preparing: recorder && running && !live.ready
    readonly property EditorSpinBox numberInput: Window.window?.activeFocusItem?.parent as EditorSpinBox
    readonly property bool available: controller.editable && !controller.busy && !controller.reloadRequired
        && !controller.restoring && !numberInput?.invalid && (!recorder || live.canRecord)
    property int owned: 0
    signal recordingClosed()

    Component.onDestruction: {
        if (live) {
            live.dismiss(recordDialog.review)
            live.stop(owned)
        }
    }

    Kirigami.Action {
        id: activate
        objectName: root.recorder ? "recordAction" : "gpa6VibrationAction"
        text: root.preparing ? "Cancel recording setup"
            : root.recorder ? (root.running ? "Stop recording" : "Record a macro…")
                            : (root.running ? "Stop vibration test" : "Test vibration for 10 seconds")
        icon.name: root.running ? "media-playback-stop" : root.recorder ? "media-record" : "media-playback-start"
        enabled: root.running || root.available
        onTriggered: {
            if (root.running) {
                root.live.stop(root.owned || root.live.operation)
                return
            }
            if (root.numberInput?.commitEdit() === false || !root.available)
                return
            if (root.recorder) {
                recordDialog.review = root.live.prepareRecording()
                if (recordDialog.review) {
                    recordDialog.target = root.live.target
                    recordDialog.open()
                }
            } else {
                root.owned = root.live.start("vibration", 0)
            }
        }
    }

    Controls.Button {
        objectName: root.recorder ? "gpa6RecordMacro" : ""
        visible: root.recorder
        focusPolicy: Qt.TabFocus
        action: activate
    }

    FormCard.FormCard {
        visible: !root.recorder
        FormCard.FormButtonDelegate {
            objectName: root.recorder ? "" : "gpa6VibrationTest"
            focusPolicy: Qt.TabFocus
            text: activate.text
            enabled: activate.enabled
            icon.name: activate.icon.name
            description: "Uses the settings on the pad. Hold either trigger past 20% to feel rumble. Release both to stop the motors."
            onClicked: activate.trigger()
        }
    }

    Kirigami.Dialog {
        id: recordDialog
        objectName: root.recorder ? "recordDialog" : ""
        title: "Record a macro"
        preferredWidth: Kirigami.Units.gridUnit * 24
        standardButtons: Kirigami.Dialog.NoButton
        closePolicy: recording ? Controls.Popup.NoAutoClose : Controls.Popup.CloseOnEscape
        property int review: 0
        property string target: ""
        readonly property bool recording: root.recorder && root.running
        showCloseButton: !recording
        onRecordingChanged: if (!recording) close()
        onClosed: root.recordingClosed()
        onAboutToHide: {
            root.live.dismiss(review)
            review = 0
        }

        customFooterActions: [
            Kirigami.Action {
                objectName: root.recorder ? "recordStartAction" : ""
                text: root.preparing ? "Cancel recording setup"
                    : recordDialog.recording ? "Stop" : "Start recording"
                icon.name: recordDialog.recording ? "media-playback-stop" : "media-record"
                enabled: recordDialog.recording || (recordDialog.review > 0 && root.available)
                onTriggered: {
                    if (recordDialog.recording) {
                        root.live.stop(root.owned || root.live.operation)
                    } else {
                        root.owned = root.live.start("record", recordDialog.review)
                        if (!root.owned)
                            recordDialog.close()
                    }
                }
            },
            Kirigami.Action {
                objectName: root.recorder ? "recordCancelAction" : ""
                text: "Close"
                icon.name: "dialog-close"
                enabled: !recordDialog.recording
                onTriggered: recordDialog.close()
            }
        ]

        Controls.Label {
            padding: Kirigami.Units.largeSpacing
            wrapMode: Text.WordWrap
            text: root.preparing
                ? "Preparing the selected gamepad. Wait for Stop before pressing buttons."
                : recordDialog.recording
                ? "Recording — play the sequence on the pad. Recording stops at 32 steps or after 30 seconds."
                : "Record " + recordDialog.target + ". Play up to 32 steps using buttons, the D-pad and triggers. You can edit the recording before adding it to the profile."
        }
    }
}
