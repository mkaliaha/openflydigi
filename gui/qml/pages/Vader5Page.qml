// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Dialogs as Dialogs
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import Apex5
import "../components"

Kirigami.ScrollablePage {
    id: root
    required property string section
    objectName: "vader" + section + "Page"
    title: section
    readonly property Vader5Model pad: App.vader5
    readonly property var globals: pad.settings
    readonly property var light: pad.light
    readonly property bool restoring: pad.restoreInfo !== ""
    readonly property bool ready: pad.canReload
    readonly property bool isLighting: section === "Lighting"
    readonly property bool isController: section === "Controller"
    readonly property bool pending: isLighting ? pad.lightingDirty : pad.profileDirty
    readonly property bool unfinishedMacro: !isLighting && pad.macros.draftDirty
    readonly property bool repairing: !isLighting && pad.mappingIssue !== ""
    readonly property EditorSpinBox numberInput: Window.window?.activeFocusItem?.parent as EditorSpinBox
    readonly property bool typingProfile: section !== "Macros" && numberInput?.pending === true
    readonly property bool canWrite: pad.editable && !unfinishedMacro && !repairing && !numberInput?.invalid
    // A background read can replace the entire profile while a combo or
    // slider has the grab. Cancel gestures before publishing the new data.
    property bool replacing: false
    Connections {
        target: root.pad
        function onProfileReplacing() {
            const focus = editorLoader.activeFocus ? root.Window.window.activeFocusItem : null
            // Disabling the loader can submit the focused spin box before
            // its own enabled state changes. Cancel while it still has focus.
            if (focus)
                root.numberInput?.cancelEdit()
            root.replacing = true
            // A closing popup can still accept Enter during its exit transition.
            if (focus)
                focus.focus = false
        }
        function onChanged() { root.replacing = false }
    }
    readonly property string editError: {
        switch (section) {
        case "Buttons": return pad.buttons.error
        case "Sticks": return pad.sticks.error || pad.mouse.error
        case "Triggers": return pad.triggers.error
        case "Macros": return pad.macros.error
        case "Gyro": return pad.gyro.error || pad.tilt.error
        default: return ""
        }
    }

    Dialogs.FileDialog {
        id: file
        property int revision
        property bool restore
        function choose(forRestore: bool) {
            revision = root.pad.revision
            restore = forRestore
            open()
        }
        title: restore ? "Open a Vader 5 Pro backup" : "Back up the active profile to a new file"
        nameFilters: ["Vader 5 Pro backups (*.json)"]
        defaultSuffix: "json"
        fileMode: restore ? Dialogs.FileDialog.OpenFile : Dialogs.FileDialog.SaveFile
        onAccepted: root.pad.chooseFile(revision, selectedFile, restore)
    }

    Kirigami.PromptDialog {
        id: confirm
        property int revision
        property string action
        function request(operation: string) {
            // Keep focus until clicked, so a rejected edit cannot open a
            // confirmation for the previous value.
            if (operation !== "reload" && (root.numberInput?.commitEdit() === false || !root.canWrite
                                           || (operation === "apply" && !root.pending)))
                return
            revision = root.pad.revision
            action = operation
            open()
        }
        title: action === "reload" ? "Discard edits and reload?"
             : action === "save" ? "Queue a save for profile " + root.pad.slot + "?"
             : root.isLighting ? "Apply lighting to profile " + root.pad.slot + "?"
             : "Apply to profile " + root.pad.slot + "?"
        subtitle: action === "reload" ? "Unapplied changes and any macro draft will be lost."
            : App.devices.pad + "\nThe app will create a recovery backup first. "
              + (root.isLighting && root.pad.profileDirty ? "Other edits will stay in the profile editor. "
                 : !root.isLighting && root.pad.lightingDirty ? "Lighting edits will stay in the lighting editor. " : "")
              + (action === "save"
                 ? "Save includes controller settings and the entire active profile, including any earlier unsaved changes."
                 : "The controller may keep these settings even without Save. Switching profiles can make them permanent.")
        standardButtons: Kirigami.Dialog.Cancel
        customFooterActions: Kirigami.Action {
            objectName: "vaderConfirmWrite"
            enabled: (confirm.action === "reload" ? root.ready : root.canWrite)
                && confirm.revision === root.pad.revision
            text: confirm.action === "reload" ? "Discard and reload" : confirm.action === "save" ? "Queue save" : "Apply"
            onTriggered: {
                if (confirm.action === "reload")
                    root.pad.reload(confirm.revision)
                else if (root.isLighting)
                    root.pad.writeLighting(confirm.revision, confirm.action === "save")
                else
                    root.pad.writeProfile(confirm.revision, confirm.action === "save")
                confirm.close()
            }
        }
    }

    footer: Controls.ToolBar {
        visible: root.pad.loaded && !root.restoring && root.section !== "Device"
        position: Controls.ToolBar.Footer
        contentItem: ColumnLayout {
            spacing: Kirigami.Units.smallSpacing
            Controls.Label {
                objectName: "vaderFooterMessage"
                Layout.fillWidth: true
                Layout.preferredWidth: 0
                wrapMode: Text.Wrap
                textFormat: Text.PlainText
                maximumLineCount: 3
                elide: Text.ElideRight
                text: root.editError || root.pad.message || (root.repairing ? root.pad.mappingIssue : "")
                visible: text !== "" && !root.pad.busy && root.flickable
                         && root.flickable.contentY > root.flickable.originY
                HoverHandler { id: details }
                Controls.ToolTip.visible: details.hovered && truncated
                Controls.ToolTip.text: text
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: Kirigami.Units.largeSpacing
                Controls.Label {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 0
                    elide: Text.ElideRight
                    text: root.pad.busy ? "Working…" : root.pad.verifyRequired ? "Check controller"
                        : root.pad.reloadRequired ? "Reload required"
                        : root.repairing ? "Finish repairing the profile"
                        : root.unfinishedMacro ? "Update or discard the macro draft"
                        : "Profile " + root.pad.slot + (root.pending ? " · Unapplied changes" : "")
                }
                Controls.Button {
                    objectName: "vaderApply"
                    focusPolicy: Qt.TabFocus
                    text: "Apply…"
                    icon.name: "dialog-ok-apply"
                    enabled: root.canWrite && (root.pending || root.typingProfile)
                    onClicked: confirm.request("apply")
                }
                Controls.Button {
                    objectName: "vaderSave"
                    focusPolicy: Qt.TabFocus
                    text: root.pending ? "Apply and save…" : "Save…"
                    icon.name: "document-save"
                    enabled: root.canWrite
                    onClicked: confirm.request("save")
                }
            }
        }
    }

    ColumnLayout {
        spacing: Kirigami.Units.largeSpacing
        Kirigami.InlineMessage {
            Layout.fillWidth: true
            visible: root.isController || root.section === "Device" || !root.pad.loaded
            type: Kirigami.MessageType.Warning
            text: "Experimental GPA6 support for firmware 7.2.2.8. Tested in emulation only. "
                + "Back up before editing. Apply can persist and a matching read-back does not guarantee playback."
        }
        Repeater {
            model: root.isController || !root.pad.loaded ? App.devices : null
            Controls.Label {
                required property int index
                required property bool mock
                required property int battery
                required property int batterySteps
                required property bool charging
                required property string selector
                Layout.fillWidth: true
                visible: index === App.devices.currentIndex
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                text: !root.pad.available ? "Select a single compatible controller on Devices."
                    : (mock ? "Simulated · " : "") + selector
                      + (charging ? " · Charging" : battery >= 0 ? " · Battery " + battery + "/" + batterySteps : "")
                      + (root.pad.slot > 0 ? " · Active profile " + root.pad.slot : "")
            }
        }
        Kirigami.InlineMessage {
            Layout.fillWidth: true
            visible: root.repairing && !root.pad.reloadRequired && root.section !== "Device"
            type: Kirigami.MessageType.Warning
            text: root.pad.mappingIssue
        }
        Kirigami.InlineMessage {
            Layout.fillWidth: true
            visible: root.pad.reloadRequired
            type: Kirigami.MessageType.Warning
            text: root.pad.verifyRequired
                ? "Check again with the original profile active. Editing resumes when the profile and controller settings match."
                : "The active profile is unconfirmed. The editor shows the previous data and any local edits. "
                  + "Reload from the controller before continuing."
        }
        Flow {
            Layout.fillWidth: true
            spacing: Kirigami.Units.smallSpacing
            visible: !root.restoring && (root.isController || !root.pad.loaded || root.pad.reloadRequired)
            enabled: root.ready
            Controls.Button {
                objectName: "vaderRead"
                text: root.pad.verifyRequired ? "Check again" : root.pad.loaded ? "Reload" : "Read active profile"
                icon.name: "view-refresh"
                onClicked: {
                    if (root.pad.verifyRequired)
                        root.pad.refreshOnConnect()
                    else if (root.pad.dirty)
                        confirm.request("reload")
                    else
                        root.pad.reload(root.pad.revision)
                }
            }
            Controls.Button {
                objectName: "vaderDiscardAndReload"
                visible: root.pad.verifyRequired && root.pad.dirty
                text: "Discard and reload…"
                onClicked: confirm.request("reload")
            }
            Controls.Button {
                objectName: "vaderBackup"
                enabled: !root.pad.reloadRequired
                text: "Back up from pad…"
                icon.name: "document-save-as"
                onClicked: file.choose(false)
            }
            Controls.Button {
                objectName: "vaderRestore"
                text: "Restore…"
                enabled: root.pad.editable && !root.pad.dirty
                icon.name: "document-open"
                onClicked: file.choose(true)
            }
        }
        Controls.Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            visible: text !== ""
            text: root.pad.busy ? "Working…" : root.pad.message
        }
        ColumnLayout {
            Layout.fillWidth: true
            visible: root.restoring
            enabled: !root.pad.busy
            Controls.Label {
                Layout.fillWidth: true
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                text: root.pad.restoreInfo + "\nRestore to profile " + root.pad.slot
                    + (root.pad.restoreProfileOnly ? " and keep the current controller settings? "
                                                  : " and replace the controller-wide settings? ")
                    + "A recovery copy will be saved first. Restore can persist without an explicit Save."
            }
            RowLayout {
                Controls.Button {
                    objectName: "vaderCancelRestore"
                    text: "Cancel"
                    onClicked: root.pad.cancelRestore()
                }
                Controls.Button {
                    objectName: "vaderConfirmRestore"
                    text: root.pad.restoreProfileOnly ? "Restore profile" : "Restore profile and settings"
                    onClicked: root.pad.restore(root.pad.revision)
                }
            }
        }
        Loader {
            Layout.fillWidth: true
            enabled: !root.replacing && !root.numberInput?.invalid
            active: root.pad.loaded && !root.restoring && (root.section === "Macros" || root.section === "Vibration")
            sourceComponent: VaderLiveControls {
                action: root.section === "Macros" ? "record" : "vibration"
            }
        }
        Loader {
            id: editorLoader
            Layout.fillWidth: true
            enabled: root.pad.editable && !root.replacing
            active: root.pad.loaded && !root.restoring
            sourceComponent: ({
                "Controller": controller, "Device": settings, "Buttons": buttons, "Macros": macros,
                "Sticks": sticks, "Triggers": triggers, "Gyro": gyro, "Vibration": vibration, "Lighting": lighting
            })[root.section] ?? null
        }
    }

    Component {
        id: controller
        ColumnLayout {
            VaderLibraryDialog { id: library }
            Kirigami.PromptDialog {
                id: switchPrompt
                objectName: "vaderSwitchPrompt"
                property int revision
                property int destination
                function request(slot: int) {
                    if (slot === root.pad.slot)
                        return
                    destination = slot
                    revision = root.pad.revision
                    open()
                }
                title: "Switch to profile " + destination + "?"
                subtitle: "Switching can save pending changes on the controller to profile " + root.pad.slot
                    + " even without Save. A recovery backup will be created before switching."
                    + (root.pad.dirty ? "\nUnapplied profile edits, lighting changes and any macro draft will be discarded." : "")
                standardButtons: Kirigami.Dialog.Cancel
                customFooterActions: Kirigami.Action {
                    objectName: "vaderSwitchConfirm"
                    text: root.pad.dirty ? "Discard and switch" : "Switch profile"
                    enabled: root.pad.editable && root.pad.revision === switchPrompt.revision
                    onTriggered: {
                        root.pad.switchSlot(switchPrompt.revision, switchPrompt.destination)
                        switchPrompt.close()
                    }
                }
            }
            FormCard.FormHeader { title: "Profiles" }
            FormCard.FormCard {
                Repeater {
                    objectName: "vaderProfileSlots"
                    model: 4
                    Controls.RadioDelegate {
                        id: slotRow
                        required property int index
                        objectName: "vaderSlot" + (index + 1)
                        Layout.fillWidth: true
                        autoExclusive: false
                        checkable: false
                        checked: root.pad.slot === index + 1
                        text: "Profile " + (index + 1) + (checked ? " · Active" : "")
                        onClicked: switchPrompt.request(slotRow.index + 1)
                    }
                }
            }
            FormCard.FormCard {
                FormCard.FormButtonDelegate {
                    objectName: "openVaderLibrary"
                    text: "Vader 5 Pro profile library…"
                    description: "Import, export or copy a profile without changing controller settings."
                    icon.name: "folder-open"
                    onClicked: library.open()
                }
            }
        }
    }

    Component { id: buttons; Apex6ButtonsEditor { editor: root.pad.buttons; visible: true } }
    Component { id: macros; Apex6MacrosEditor { editor: root.pad.macros } }
    Component { id: triggers; Apex6AnalogEditor { editor: root.pad.triggers } }
    Component {
        id: sticks
        ColumnLayout {
            Apex6AnalogEditor { Layout.fillWidth: true; editor: root.pad.sticks }
            Apex6MotionMappingEditor { Layout.fillWidth: true; editor: root.pad.mouse }
        }
    }
    Component {
        id: gyro
        ColumnLayout {
            Apex6GyroEditor { Layout.fillWidth: true; editor: root.pad.gyro }
            Apex6MotionMappingEditor { Layout.fillWidth: true; editor: root.pad.tilt }
        }
    }

    // Keep immediate settings on the confirmed value until the controller
    // replies. A failed write may never change the value in the model.
    component SettingCombo: FormComboBox {
        id: row
        required property string setting
        required property list<int> options
        readonly property int confirmed: options.indexOf(root.globals[setting])
        Binding on currentIndex { value: row.confirmed; restoreMode: Binding.RestoreNone }
        onActivated: index => {
            root.pad.writeSetting(setting, options[index])
            currentIndex = confirmed
        }
    }

    Component {
        id: settings
        FormCard.FormCard {
            FormCard.FormTextDelegate {
                text: "Controller-wide settings"
                description: "Changes take effect immediately for every profile. A recovery copy is saved before each write."
            }
            FormCard.AbstractFormDelegate {
                background: null
                contentItem: RowLayout {
                    Controls.Label { text: "Sleep after (minutes)"; Layout.fillWidth: true; wrapMode: Text.WordWrap }
                    EditorSpinBox {
                        objectName: "vaderSleep"
                        immediate: true
                        from: 0
                        to: 255
                        Binding on value { value: root.globals.sleep_time ?? 0; restoreMode: Binding.RestoreNone }
                        onValueModified: {
                            root.pad.writeSetting("sleep_time", value)
                            value = root.globals.sleep_time ?? 0
                        }
                    }
                }
            }
            SettingCombo {
                objectName: "vaderReportRate"
                text: "USB report rate"
                setting: "usb_report_rate_hz"
                options: [125, 250, 500, 1000]
                model: ["125 Hz", "250 Hz", "500 Hz", "1000 Hz"]
            }
            SettingCombo {
                objectName: "vaderStickResolution"
                text: "Stick resolution"
                setting: "stick_resolution"
                options: [8, 9, 10, 11, 12]
                model: ["8 bits", "9 bits", "10 bits", "11 bits", "12 bits"]
            }
            ModelSwitch {
                objectName: "vaderLocalMapping"
                text: "Local mapping and Turbo"
                description: "For a local remap, hold Turbo, the extra button and the target together. "
                    + "Omitting the target can prevent the profile from loading."
                value: root.globals.local_mapping === true
                onMoved: wanted => root.pad.writeSetting("local_mapping", wanted)
            }
            ModelSwitch {
                text: "Switch profiles from the pad"
                value: root.globals.quick_switch === true
                onMoved: wanted => root.pad.writeSetting("quick_switch", wanted)
            }
            ModelSwitch {
                text: "Stick centre auto-adjust"
                value: root.globals.stick_center_auto_adjust === true
                onMoved: wanted => root.pad.writeSetting("stick_center_auto_adjust", wanted)
            }
            ModelSwitch {
                text: "Allow third-party control"
                value: root.globals.allow_third_party === true
                onMoved: wanted => root.pad.writeSetting("allow_third_party", wanted)
            }
            ModelSwitch {
                text: "XInput Home button"
                value: root.globals.xinput_home === true
                onMoved: wanted => root.pad.writeSetting("xinput_home", wanted)
            }
        }
    }

    Component {
        id: vibration
        ColumnLayout {
            Repeater {
                objectName: "vaderVibrationRows"
                model: ["grips", "left", "right"]
                FormCard.FormCard {
                    id: motor
                    required property string modelData
                    required property int index
                    readonly property var feedback: root.pad.vibration[modelData] ?? ({})
                    ModelSwitch {
                        text: ["Rotary grips", "Left trigger", "Right trigger"][motor.index]
                        value: motor.feedback.enabled === true
                        onMoved: wanted => root.pad.setVibration(motor.modelData, "enabled", wanted)
                    }
                    SliderRow {
                        objectName: "vaderLevel" + motor.index
                        label: "Strength"
                        description: motor.index === 0 ? "Changing strength enables both grips."
                            : motor.feedback.strengthZero ? "The stored trigger strength is zero." : ""
                        from: 1
                        to: 5
                        value: motor.feedback.level ?? 1
                        onMoved: level => root.pad.setVibration(motor.modelData, "level", level)
                    }
                    FormCard.FormButtonDelegate {
                        objectName: "vaderRestoreStrength" + motor.index
                        visible: motor.feedback.strengthZero === true
                        text: "Restore strength to level 1"
                        description: "Keep the current trigger mode."
                        onClicked: root.pad.setVibration(motor.modelData, "level", 1)
                    }
                }
            }
        }
    }

    Dialogs.ColorDialog {
        id: colour
        property int revision
        property int index
        function choose(row: int) {
            revision = root.pad.revision
            index = row
            selectedColor = root.light.colours[row] ?? "#ffffff"
            open()
        }
        title: "Lighting colour"
        onAccepted: root.pad.setColour(revision, index, selectedColor.toString())
    }

    Component {
        id: lighting
        FormCard.FormCard {
            id: lights
            readonly property var colours: root.light.colours ?? []
            FormComboBox {
                objectName: "vaderLightMode"
                text: "Effect"
                model: root.pad.lightModes
                currentIndex: root.light.mode ?? 0
                onActivated: index => root.pad.setLight("mode", index)
            }
            SliderRow {
                objectName: "vaderBrightness"
                visible: root.light.mode > 0
                label: "Brightness"
                to: 100
                value: root.light.brightness ?? 0
                onMoved: n => root.pad.setLight("brightness", n)
            }
            SliderRow {
                objectName: "vaderSpeed"
                visible: root.light.mode > 1
                label: "Speed"
                to: 100
                value: root.light.speed ?? 0
                onMoved: n => root.pad.setLight("speed", n)
            }
            FormCard.AbstractFormDelegate {
                visible: root.light.mode > 0 && root.light.mode < 4
                background: null
                contentItem: Flow {
                    spacing: Kirigami.Units.smallSpacing
                    Repeater {
                        model: lights.colours
                        Controls.Button {
                            id: swatch
                            required property int index
                            required property string modelData
                            text: modelData
                            icon.name: "color-fill"
                            icon.color: modelData
                            onClicked: colour.choose(swatch.index)
                        }
                    }
                    Controls.Button {
                        text: "Add colour…"
                        visible: root.light.mode !== 1 && lights.colours.length < 8
                        onClicked: colour.choose(lights.colours.length)
                    }
                    Controls.Button {
                        text: "Remove last"
                        visible: lights.colours.length > 1
                        onClicked: root.pad.setColour(root.pad.revision, lights.colours.length - 1, "")
                    }
                }
            }
        }
    }
}
