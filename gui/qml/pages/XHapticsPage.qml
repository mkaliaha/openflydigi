// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import OpenFlydigi
import "../components"

Kirigami.ScrollablePage {
    id: page
    objectName: "xhapticsPage"
    title: "xHaptics"
    readonly property var engine: App.xhaptics
    readonly property var editor: engine.editor
    readonly property var values: editor.values || ({})
    readonly property var sources: engine.sources
    readonly property var caps: App.devices.capabilities
    readonly property bool grips: caps.haptic_grip === true
    readonly property bool triggers: caps.trigger_haptic === true
    readonly property bool global: !editor.game || editor.game === "default"
    readonly property bool locked: engine.running || editor.busy
    readonly property bool udp: editor.mode === "balanced" || editor.mode === "enhanced"
    readonly property var owner: caps.playback || ({})
    readonly property bool automatic: !!editor.auto && (editor.auto[App.devices.pad] || []).includes(editor.game)
    readonly property bool needsRacingSetup: udp && !editor.racingReady && !engine.running && !owner.path

    Component.onCompleted: engine.refresh()
    Timer {
        interval: 2000
        repeat: true
        running: !page.udp && page.visible && page.Window.window?.visible === true && !page.engine.running && !streams.popup.visible
        onTriggered: page.engine.pollStreams()
    }
    onGripsChanged: if (!grips && tabs.currentIndex === 1) tabs.currentIndex = 0
    onTriggersChanged: if (!triggers && tabs.currentIndex === 2) tabs.currentIndex = 0

    actions: [
        Kirigami.Action {
            objectName: "xhDownloadsAction"
            icon.name: "download"
            text: page.editor.fetching ? "Downloading…" : "Downloads"
            enabled: !page.locked && !page.owner.path
            onTriggered: downloads.open()
        },
        Kirigami.Action {
            icon.name: "view-refresh"
            text: "Refresh"
            enabled: !page.locked && !page.sources.busy
            onTriggered: page.engine.refresh()
        }
    ]

    component Picker: Controls.ComboBox {
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        Layout.preferredWidth: Kirigami.Units.gridUnit * 14
        wheelEnabled: false
    }

    header: Controls.ToolBar {
        contentItem: ColumnLayout {
            RowLayout {
                Controls.Label { text: "Game" }
                Picker {
                    id: games
                    objectName: "xhGame"
                    enabled: !page.locked
                    model: page.editor.titles || []
                    textRole: "label"
                    currentIndex: model.findIndex(t => t.key === page.editor.game)
                    onActivated: index => page.engine.change("select", model[index].key, null)
                }
                Controls.Button {
                    text: "Add game"
                    icon.name: "list-add"
                    enabled: !page.locked
                    onClicked: addGame.open()
                }
            }
            RowLayout {
                visible: !!page.editor.racing && page.triggers
                Controls.Label { text: "Playback" }
                Picker {
                    objectName: "xhHorizonMode"
                    enabled: !page.locked && !page.owner.path
                    model: [{key: "balanced", label: "Balanced (UDP)"}, {key: "enhanced", label: "Enhanced (UDP)"},
                            {key: "audio", label: "Audio and rumble"}]
                    textRole: "label"
                    currentIndex: model.findIndex(m => m.key === page.editor.mode)
                    onActivated: index => page.engine.change("racing", "", model[index].key)
                }
            }
            RowLayout {
                Controls.Label {
                    visible: page.udp
                    Layout.fillWidth: true
                    text: "Data Out · 127.0.0.1:5300"
                }
                Picker {
                    id: streams
                    visible: !page.udp
                    objectName: "xhStream"
                    model: page.sources.rows
                    currentIndex: model.findIndex(s => s.serial === page.sources.serial)
                    onActivated: index => page.engine.selectStream(model[index].serial)
                    textRole: "label"
                    enabled: count > 0 && !page.engine.running && !page.sources.busy
                    displayText: page.sources.busy ? "Looking for audio…"
                        : currentIndex >= 0 ? currentText
                        : count ? "Select a playback stream"
                        : page.global ? "No playback streams"
                        : "Waiting for audio from " + (page.editor.process || page.editor.game) + "…"
                }
                Controls.Button {
                    objectName: "xhPlay"
                    text: page.engine.running ? "Stop" : "Start"
                    icon.name: page.engine.running ? "media-playback-stop" : "media-playback-start"
                    enabled: page.engine.running || (App.padReady && !page.locked && !page.owner.path
                             && !App.dsmode.running && !App.dsmode.busy && !App.vibrationTesting
                             && (page.udp ? !!page.editor.racingReady : !!page.editor.values
                                 && !page.sources.busy && streams.currentIndex >= 0
                                 && ((page.grips && playGrips.checked) || (page.triggers && playTriggers.checked))))
                    onClicked: {
                        if (page.engine.running) page.engine.stop()
                        else page.engine.start(page.udp ? "" : streams.model[streams.currentIndex].serial,
                                               playGrips.checked, playTriggers.checked)
                    }
                }
            }
            Kirigami.InlineMessage {
                id: racingWarning
                objectName: "xhRacingWarning"
                Layout.fillWidth: true
                visible: page.needsRacingSetup
                type: Kirigami.MessageType.Warning
                readonly property bool needsSamples: page.editor.racingSamples !== "ready"
                text: setupHint + "\n" + App.downloadWarning
                readonly property string setupHint: {
                    if (!needsSamples)
                        return "UDP playback needs this game’s racing presets."
                    if (page.editor.racingSamples === "unavailable")
                        return "OpenFlydigi can’t read the shared racing samples required for UDP playback."
                    if (page.editor.racingSamples === "outdated")
                        return page.editor.racingInstalled
                            ? "The shared racing samples are outdated. Update them to enable UDP playback."
                            : "For UDP playback, update the outdated shared samples, then download this game’s racing presets."
                    return page.editor.racingInstalled
                        ? "The shared racing samples are missing. Download the shared presets to enable UDP playback."
                        : "To enable UDP playback, download the shared presets, then this game’s racing presets."
                }
                actions: [
                    Kirigami.Action {
                        objectName: "xhRacingDownload"
                        icon.name: "download"
                        text: racingWarning.needsSamples ? sharedPresets.text : gamePresets.text
                        enabled: page.needsRacingSetup && !page.locked
                        onTriggered: page.engine.download(racingWarning.needsSamples ? "presets" : "game")
                    }
                ]
            }
            Controls.Label {
                objectName: "xhConfigurationNotice"
                Layout.fillWidth: true
                visible: !page.needsRacingSetup
                wrapMode: Text.Wrap
                text: page.udp ? "Stop playback before changing the racing preset or controller settings."
                    : "Controller settings are unavailable while xHaptics runs. You can still adjust the mix."
            }
        }
    }

    Kirigami.Dialog {
        id: downloads
        objectName: "xhDownloads"
        title: "xHaptics downloads"
        standardButtons: Kirigami.Dialog.Close
        preferredWidth: Kirigami.Units.gridUnit * 26

        function fetch(kind: string) {
            downloads.close()
            page.engine.download(kind)
        }

        ColumnLayout {
            enabled: !page.locked && !page.owner.path
            Kirigami.InlineMessage {
                objectName: "xhDownloadWarning"
                Layout.fillWidth: true
                visible: true
                type: Kirigami.MessageType.Warning
                text: App.downloadWarning
            }
            FormCard.FormButtonDelegate {
                objectName: "xhUpdateList"
                Layout.fillWidth: true
                icon.name: "view-refresh"
                text: "Update game list"
                description: "Get the latest game names and executables from Flydigi."
                onClicked: downloads.fetch("catalog")
            }
            FormCard.FormButtonDelegate {
                id: sharedPresets
                objectName: "xhGetPresets"
                Layout.fillWidth: true
                icon.name: "download"
                text: page.editor.racingSamples === "outdated" ? "Update shared presets (61 MB)" : "Download shared presets (61 MB)"
                description: "Install the default audio mix, DSP presets and racing samples shared by Horizon 4, 5 and 6."
                onClicked: downloads.fetch("presets")
            }
            FormCard.FormButtonDelegate {
                id: gamePresets
                objectName: "xhGetGame"
                Layout.fillWidth: true
                icon.name: "applications-games"
                enabled: !!page.editor.racing || (!!page.editor.audioPackage && !!page.editor.values)
                text: page.editor.racing ? "Download racing presets" : "Check for game tuning"
                description: page.editor.racing ? "Install Balanced and Enhanced for " + games.currentText + " only. UDP playback also requires the shared presets."
                    : !page.editor.audioPackage ? "Select a catalog game with an audio package first."
                    : !page.editor.values ? "Download shared presets first."
                    : "Download and verify the audio mix for " + games.currentText + "."
                onClicked: downloads.fetch("game")
            }
        }
    }

    Kirigami.Dialog {
        id: addGame
        title: "Add custom game"
        standardButtons: Kirigami.Dialog.Ok | Kirigami.Dialog.Cancel
        onAccepted: page.engine.change("add", gameName.text.trim(), executable.text.trim())
        ColumnLayout {
            Controls.TextField { id: gameName; placeholderText: "Game name"; Layout.fillWidth: true }
            Controls.TextField { id: executable; placeholderText: "Executable for stream matching and Auto"; Layout.fillWidth: true }
        }
    }

    component Setting: RowLayout {
        id: row
        required property string field
        required property string label
        property string module: ""
        property real maximum: 0
        property real increment: 0.01
        readonly property var actual: page.values[field]
        readonly property bool overridden: (page.editor.overrides || []).includes(field)
        readonly property var base: (page.editor.inherited || ({}))[field]
        visible: actual !== undefined
        Layout.fillWidth: true
        enabled: !page.editor.busy
        ColumnLayout {
            Layout.fillWidth: true
            Layout.preferredWidth: Kirigami.Units.gridUnit * 11
            spacing: 0
            Controls.Label { Layout.fillWidth: true; text: row.label; wrapMode: Text.Wrap }
            Controls.Label {
                Layout.fillWidth: true
                opacity: 0.7
                font: Kirigami.Theme.smallFont
                text: row.overridden ? "Override · reset to " + row.base
                                     : page.global ? "Downloaded default" : "Inherited"
                wrapMode: Text.WrapAnywhere
            }
        }
        Controls.Switch {
            id: toggle
            objectName: row.field + "Switch"
            visible: typeof row.actual === "boolean"
            Binding {
                target: toggle
                property: "checked"
                value: row.actual === true
                when: !page.editor.busy
                restoreMode: Binding.RestoreNone
            }
            onToggled: page.engine.change("set", row.field, checked)
        }
        Picker {
            objectName: row.field + "Preset"
            visible: !!row.module
            Layout.fillWidth: false
            model: (page.editor.choices || ({}))[row.module] || []
            currentIndex: model.indexOf(row.actual)
            displayText: currentText.split("/").pop()
            onActivated: index => page.engine.change("set", row.field, model[index])
        }
        Controls.Slider {
            id: slider
            objectName: row.field + "Slider"
            visible: row.maximum > 0 && row.width > Kirigami.Units.gridUnit * 24
            Layout.fillWidth: true
            Layout.preferredWidth: Kirigami.Units.gridUnit * 13
            Accessible.name: row.label
            to: Math.max(row.maximum, Number(row.actual) || 0)
            stepSize: row.increment
            snapMode: Controls.Slider.SnapAlways
            Binding {
                target: slider
                property: "value"
                value: Number(row.actual) || 0
                when: !slider.pressed && !page.editor.busy
                restoreMode: Binding.RestoreNone
            }
            // Write once on release. The text field also accepts values above the slider range.
            property bool adjusted: false
            function commit() {
                if (!adjusted) return
                adjusted = false
                page.engine.change("set", row.field, Number(value.toFixed(4)))
            }
            onMoved: {
                adjusted = true
                if (!pressed) commit()
            }
            onPressedChanged: if (!pressed) commit()
            SliderWheelGuard {}
        }
        Controls.TextField {
            id: number
            objectName: row.field + "Value"
            visible: typeof row.actual === "number"
            Layout.preferredWidth: Kirigami.Units.gridUnit * 6
            horizontalAlignment: TextInput.AlignRight
            inputMethodHints: Qt.ImhFormattedNumbersOnly
            Accessible.name: row.label
            text: slider.pressed ? String(Number(slider.value.toFixed(4))) : String(row.actual)
            onEditingFinished: {
                if (!visible || !acceptableInput || text === String(row.actual)) return
                const value = text.trim() === "" ? NaN : Number(text)
                text = Qt.binding(() => slider.pressed ? String(Number(slider.value.toFixed(4))) : String(row.actual))
                page.engine.change("set", row.field, value)
            }
        }
        Controls.ToolButton {
            objectName: row.field + "Reset"
            icon.name: "edit-undo"
            text: "Reset " + row.label
            display: Controls.AbstractButton.IconOnly
            enabled: row.overridden
            onClicked: page.engine.change("reset", row.field, null)
            Controls.ToolTip.visible: hovered
            Controls.ToolTip.text: text
        }
    }

    component Mix: ColumnLayout {
        id: mix
        required property string pair
        readonly property string prefix: pair + ".mix."
        readonly property string audio: prefix + pair + "."
        readonly property string fusion: prefix + "fusion."
        Setting { field: mix.audio + "enabled"; label: "Audio" }
        Setting { field: mix.audio + "profile"; label: "Audio preset"; module: mix.pair + "_dsp" }
        Setting { field: mix.audio + "gain"; label: "Audio gain"; maximum: 2 }
        Kirigami.Separator { Layout.fillWidth: true }
        Setting { field: mix.fusion + "enabled"; label: "Fusion with game rumble" }
        Setting { field: mix.fusion + "profile"; label: "Fusion preset"; module: "fusion_dsp" }
        Setting { field: mix.fusion + "gain"; label: "Fusion gain"; maximum: 2 }
        Setting { field: mix.fusion + "leftWeight"; label: "Left rumble weight"; maximum: 1 }
        Setting { field: mix.fusion + "rightWeight"; label: "Right rumble weight"; maximum: 1 }
        Setting { field: mix.prefix + "handoverMs"; label: "Handover (ms)"; maximum: 1000; increment: 1 }
    }

    ColumnLayout {
        spacing: Kirigami.Units.largeSpacing
        Controls.ProgressBar {
            Layout.fillWidth: true
            visible: !!page.editor.fetching
            indeterminate: visible
        }
        Controls.Label {
            Layout.fillWidth: true
            visible: !!text
            wrapMode: Text.Wrap
            text: page.editor.fetching === "catalog" ? "Updating the Flydigi game list…"
                : page.editor.fetching === "presets" ? "Downloading and verifying shared presets…"
                : page.editor.fetching === "game" && page.editor.racing ? "Downloading and verifying racing presets…"
                : page.editor.fetching === "game" ? "Checking game tuning…"
                : page.editor.notice || ""
        }
        Kirigami.InlineMessage {
            Layout.fillWidth: true
            visible: !!text
            text: [page.editor.error, page.sources.error].filter(Boolean).join("\n")
            type: Kirigami.MessageType.Error
        }
        Controls.Label {
            Layout.fillWidth: true
            visible: !!text
            wrapMode: Text.Wrap
            text: App.dsmode.running || App.dsmode.busy ? "Stop DualSense before starting xHaptics."
                : page.owner.path && !page.engine.running ? "Another session is playing " + page.owner.game + " on stream " + page.owner.stream + "."
                : page.needsRacingSetup ? ""
                : page.engine.status || (page.udp ? "Enable Data Out in the game and start driving."
                    : "Experimental playback combines game audio and rumble. Changes save on this computer and apply live.")
        }
        RowLayout {
            visible: !page.udp
            enabled: !page.engine.running
            Controls.Label { text: "Outputs" }
            Controls.CheckBox { id: playGrips; objectName: "xhGrips"; visible: page.grips; checked: page.engine.output.grips !== false; text: "Linear grips" }
            Controls.CheckBox { id: playTriggers; objectName: "xhTriggers"; visible: page.triggers; checked: page.engine.output.triggers !== false; text: "Triggers" }
        }
        Controls.Label {
            Layout.fillWidth: true
            visible: !!text
            wrapMode: Text.Wrap
            text: page.editor.telemetry && !page.udp && !(page.triggers && page.editor.racing)
                ? "This controller and game use the shared audio mix."
                : !page.editor.catalogCount ? "Open Downloads → Update game list to add catalog games."
                : ""
        }
        FormCard.FormCard {
            visible: !page.global
            Layout.alignment: Qt.AlignLeft
            FormCard.FormSwitchDelegate {
                id: autoToggle
                objectName: "xhAuto"
                text: "Auto on this controller"
                description: page.editor.process ? page.editor.process + " · Enable game detection in Setup."
                                                 : "Auto requires a game executable."
                enabled: !page.editor.busy && (page.automatic || (!!page.editor.process && (!page.udp || !!page.editor.racingReady)))
                Binding {
                    target: autoToggle
                    property: "checked"
                    value: page.automatic
                    when: !page.editor.busy
                    restoreMode: Binding.RestoreNone
                }
                onToggled: page.engine.change("auto", "", checked)
            }
        }
        Controls.TabBar {
            id: tabs
            visible: !page.udp
            objectName: "xhTabs"
            Layout.fillWidth: true
            Controls.TabButton { text: "Audio" }
            Controls.TabButton { text: "Grips"; enabled: page.grips }
            Controls.TabButton { text: "Triggers"; enabled: page.triggers }
            Controls.TabButton { text: "Routing" }
            Controls.TabButton { text: "Saved mixes" }
            Controls.TabButton { text: "Diagnostics" }
        }
        ColumnLayout {
            visible: !page.udp && tabs.currentIndex === 0
            Setting { field: "autoGain.enabled"; label: "Automatic gain" }
            Setting { field: "autoGain.profile"; label: "Gain preset"; module: "auto_gain" }
            Kirigami.Separator { Layout.fillWidth: true }
            Setting { field: "voiceVad.enabled"; label: "Filter speech" }
            Setting { field: "voiceVad.profile"; label: "Speech preset"; module: "voice_vad" }
            Controls.Label {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                text: page.sources.voice || "Checking speech filtering…"
            }
        }
        Mix { pair: "grip"; visible: !page.udp && tabs.currentIndex === 1 && page.grips }
        Mix { pair: "trigger"; visible: !page.udp && tabs.currentIndex === 2 && page.triggers }
        ColumnLayout {
            visible: !page.udp && tabs.currentIndex === 3
            ColumnLayout {
                visible: page.triggers
                Setting { field: "runtime.triggerMixStartPct"; label: "Start at trigger pressure (%)" }
                Setting { field: "runtime.triggerMixFullPct"; label: "Full mix at pressure (%)" }
                Setting { field: "runtime.triggerMixCurve"; label: "Pressure curve" }
            }
            ColumnLayout {
                visible: page.grips
                Setting { field: "runtime.triggerDuckGripPct"; label: "Grip reduction on trigger press (%)" }
                Setting { field: "runtime.gripActiveHoldSec"; label: "Grip activity hold (s)" }
            }
            Setting { field: "runtime.fusionReleaseMs"; label: "Fusion release (ms)"; maximum: 5000; increment: 1 }
        }
        ColumnLayout {
            visible: !page.udp && tabs.currentIndex === 4
            enabled: !page.editor.busy && !!page.editor.values
            Controls.Label {
                text: "Save the effective mix or restore it to the selected game or defaults. Auto stays unchanged."
                Layout.fillWidth: true
                wrapMode: Text.Wrap
            }
            RowLayout {
                Controls.TextField { id: snapshot; placeholderText: "Mix name"; Layout.fillWidth: true }
                Controls.Button {
                    text: (page.editor.saved || []).some(n => n.toLowerCase() === snapshot.text.trim().toLowerCase()) ? "Overwrite" : "Save"
                    enabled: !!snapshot.text.trim()
                    onClicked: page.engine.change("save", snapshot.text.trim(), null)
                }
            }
            RowLayout {
                Picker { id: saved; model: page.editor.saved || [] }
                Controls.Button {
                    text: "Restore"
                    enabled: saved.currentIndex >= 0
                    onClicked: page.engine.change("restore", saved.currentText, null)
                }
            }
            Controls.Button {
                text: page.global ? "Reset global defaults" : "Reset all game overrides"
                enabled: (page.editor.overrides || []).length > 0
                onClicked: page.engine.change("reset", "", null)
            }
        }
        XHapticsDiagnostics {
            Layout.fillWidth: true
            visible: page.udp || tabs.currentIndex === 5
        }
    }
}
