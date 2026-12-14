// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import org.kde.kirigamiaddons.formcard as FormCard
import Apex5

FormCard.FormCard {
    id: root
    required property Vader5Model pad
    readonly property var globals: pad.settings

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
