// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import org.kde.kirigamiaddons.formcard as FormCard
import OpenFlydigi

FormCard.FormCard {
    id: root
    required property Gpa6SettingsModel editor
    required property string mappingGuidance

    enabled: editor.editable

    component SettingSwitch: ModelSwitch {
        required property string setting
        enabled: !root.editor.pending.includes(setting)
        value: root.editor.values[setting] === true
        onMoved: wanted => root.editor.write(setting, wanted)
    }

    component SettingCombo: FormComboBox {
        id: row
        required property string setting
        required property int confirmed
        enabled: !root.editor.pending.includes(setting)
        Binding on currentIndex { value: row.confirmed; restoreMode: Binding.RestoreNone }
        onActivated: index => {
            root.editor.choose(setting, index)
            // A rejected edit leaves the confirmed value unchanged.
            currentIndex = confirmed
        }
    }

    FormCard.FormTextDelegate {
        text: root.editor.pending.length && !root.editor.pending.includes("sleep_time")
            ? "Applying…" : "These settings apply to all profiles."
    }

    SettingSwitch {
        objectName: root.visible ? "quickSwitchToggle" : ""
        setting: "quick_switch"
        text: "Switch profiles from the pad"
        description: "Use the controller’s shortcuts to select a saved profile."
    }

    SettingSwitch {
        objectName: root.visible ? "mappingSwitchToggle" : ""
        setting: "local_mapping"
        text: "Local mapping and Turbo"
        description: root.mappingGuidance + "\nReload from the pad to see profile changes."
    }

    SleepTimer {
        minutes: root.editor.sleepMinutes
        maximum: root.editor.sleepMax
        writing: root.editor.pending.includes("sleep_time")
        onWriteRequested: wanted => root.editor.write("sleep_time", wanted)
    }

    SettingSwitch {
        objectName: root.visible ? "autoCalibrationToggle" : ""
        setting: "stick_center_auto_adjust"
        text: "Stick centre auto-adjust"
        description: "Allow the controller to adjust its stick centres automatically."
    }

    SettingCombo {
        objectName: root.visible ? "precisionCombo" : ""
        text: "Stick resolution"
        setting: "stick_resolution"
        model: root.editor.resolutionNames
        confirmed: root.editor.resolutionIndex
    }

    SettingCombo {
        objectName: root.visible ? "reportRateCombo" : ""
        text: "USB report rate"
        setting: "usb_report_rate_hz"
        model: root.editor.rateNames
        confirmed: root.editor.rateIndex
    }

    SettingSwitch {
        objectName: root.visible ? "xboxHomeToggle" : ""
        setting: "xinput_home"
        text: "Home button in XInput"
        description: "Enable Home button output in XInput mode."
    }

    SettingSwitch {
        objectName: root.visible ? "allowThirdPartyToggle" : ""
        setting: "allow_third_party"
        text: "Allow third-party control"
        description: "Allow another driver to take control of the controller."
    }
}
