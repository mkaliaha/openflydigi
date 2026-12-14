// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import OpenFlydigi

ColumnLayout {
    id: root
    readonly property var session: App.xhaptics.diagnostics
    readonly property int seconds: session.elapsed || 0
    readonly property string duration: Math.floor(seconds / 3600) + ":"
        + String(Math.floor(seconds / 60) % 60).padStart(2, "0") + ":" + String(seconds % 60).padStart(2, "0")
    spacing: Kirigami.Units.largeSpacing

    Timer {
        interval: 1000
        repeat: true
        triggeredOnStart: true
        running: root.visible && root.Window.window?.visible === true
        onTriggered: App.xhaptics.pollDiagnostics()
    }
    Controls.Label {
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
        visible: !root.session.status || !!root.session.error
        text: root.session.error || "Start playback to see diagnostics for this selection."
    }
    component Meter: RowLayout {
        id: meter
        required property string label
        required property var peak
        Controls.Label {
            Layout.preferredWidth: Kirigami.Units.gridUnit * 6
            text: meter.label
        }
        Rectangle {
            id: track
            Layout.fillWidth: true
            implicitHeight: Kirigami.Units.smallSpacing * 2
            radius: height / 2
            color: Qt.alpha(Kirigami.Theme.textColor, 0.13)
            Accessible.role: Accessible.ProgressBar
            Accessible.name: meter.label + " " + percent.text
            Rectangle {
                height: track.height
                width: track.width * Math.min(1, Math.max(0, meter.peak || 0))
                radius: track.radius
                color: Kirigami.Theme.highlightColor
            }
        }
        Controls.Label {
            id: percent
            Layout.preferredWidth: Kirigami.Units.gridUnit * 3
            horizontalAlignment: Text.AlignRight
            text: meter.peak === undefined ? "—" : Math.round(meter.peak * 100) + "%"
        }
    }
    ColumnLayout {
        Layout.fillWidth: true
        visible: !!root.session.status
        Kirigami.Heading {
            objectName: "xhSession"
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            level: 3
            text: [root.session.game, root.session.mode, root.session.status, root.duration].join(" · ")
        }
        Controls.Label {
            Layout.fillWidth: true
            wrapMode: Text.WrapAnywhere
            text: "Stream " + root.session.stream + " · Controller " + root.session.controller
        }
        Controls.Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            visible: !root.session.preset
            text: "Speech filter " + (root.session.voice === undefined ? "unknown" : root.session.voice ? "on" : "off")
                + " · " + (root.session.status === "Running" ? "Current peaks" : "Last peaks")
        }
        Controls.Label {
            visible: !!root.session.preset
            text: [root.session.preset, root.session.status === "Running" ? root.session.phase : ""].filter(Boolean).join(" · ")
        }
        Meter { label: "Audio input"; peak: root.session.input; visible: !root.session.preset }
        Meter { label: "Linear grips"; peak: root.session.gripPeak; visible: !!root.session.grips }
        Meter { label: "Triggers"; peak: root.session.triggerPeak; visible: !!root.session.triggers }
        Controls.Label {
            objectName: "xhCounters"
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            text: root.session.preset ? "Packets " + (root.session.packets || 0) + " · Dropped reports " + (root.session.dropped || 0)
                : "Packets " + (root.session.packets || 0) + " · Idle " + (root.session.idle || 0)
                + " · Dropped ticks " + (root.session.dropped || 0) + " · Underruns " + (root.session.underruns || 0)
                + " · Resyncs " + (root.session.resyncs || 0)
        }
        Kirigami.Separator { Layout.fillWidth: true }
        RowLayout {
            Kirigami.Heading { level: 3; text: "Session log"; Layout.fillWidth: true }
            Controls.Button {
                objectName: "xhCopyLog"
                text: "Copy log"
                icon.name: "edit-copy"
                onClicked: {
                    logText.selectAll()
                    logText.copy()
                    logText.deselect()
                }
            }
            Controls.Button {
                text: "Open log folder"
                icon.name: "folder-open"
                onClicked: Qt.openUrlExternally(App.xhaptics.logFolder)
            }
        }
        Controls.ScrollView {
            Layout.fillWidth: true
            Layout.preferredHeight: Kirigami.Units.gridUnit * 10
            Controls.TextArea {
                id: logText
                objectName: "xhLog"
                readOnly: true
                selectByMouse: true
                textFormat: TextEdit.PlainText
                wrapMode: TextEdit.Wrap
                text: root.session.log || ""
                onTextChanged: cursorPosition = length
            }
        }
    }
}
