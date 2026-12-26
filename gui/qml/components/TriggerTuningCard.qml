// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import OpenFlydigi

FormCard.FormCard {
    id: card
    required property TriggerTuningModel tuning
    property bool managed: false
    readonly property var draft: tuning.values
    readonly property var defaults: tuning.defaults

    onTuningChanged: {
        if (tuning && !tuning.dirty)
            tuning.reload();
    }

    component ResetSetting: Controls.ToolButton {
        required property string setting
        required property string label
        readonly property var defaultValue: card.defaults[setting]
        objectName: "dsTuningReset_" + setting
        Layout.rightMargin: Kirigami.Units.largeSpacing
        icon.name: "edit-undo"
        display: Controls.AbstractButton.IconOnly
        text: "Reset " + label + " to default (" +
              (typeof defaultValue === "boolean" ? (defaultValue ? "on" : "off") : defaultValue) + ")"
        Controls.ToolTip.visible: hovered || visualFocus
        Controls.ToolTip.text: text
        enabled: card.tuning.ready && defaultValue !== undefined && card.draft[setting] !== defaultValue
        onClicked: card.tuning.edit(setting, Number(defaultValue))
    }

    component TuningSlider: RowLayout {
        id: row
        required property var modelData
        Layout.fillWidth: true
        spacing: 0
        SliderRow {
            Layout.fillWidth: true
            objectName: "dsTuning_" + row.modelData.key
            label: row.modelData.label
            description: row.modelData.hint
            from: row.modelData.minimum
            to: row.modelData.maximum
            value: card.draft[row.modelData.key] ?? 0
            enabled: card.tuning.ready && (!row.modelData.requiresRelease || !!card.draft.release_after_break)
            onMoved: wanted => card.tuning.edit(row.modelData.key, wanted)
        }
        ResetSetting {
            setting: row.modelData.key
            label: row.modelData.label
        }
    }

    FormCard.FormTextDelegate {
        text: "Feedback delay"
        description: "Applies to all effects. The game still receives trigger input immediately."
    }

    Repeater {
        model: card.tuning.delayFields
        delegate: TuningSlider {}
    }

    FormCard.FormDelegateSeparator {}

    FormComboBox {
        objectName: "dsTuningEffect"
        text: "Effect to fine-tune"
        description: "Settings are shared by all Apex 5 controllers. Offsets use the 0–255 trigger scale."
        model: card.tuning.names
        currentIndex: card.tuning.index
        enabled: card.tuning.ready
        onActivated: index => card.tuning.index = index
    }

    FormCard.FormDelegateSeparator {}

    Repeater {
        model: card.tuning.fields
        delegate: TuningSlider {}
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 0
        visible: card.draft.release_after_break !== undefined
        ModelSwitch {
            id: release
            Layout.fillWidth: true
            objectName: "dsTuningRelease"
            enabled: card.tuning.ready
            text: "Release after breakthrough"
            description: "Switch to Normal after passing the break. This can soften the kick."
            value: !!card.draft.release_after_break
            onMoved: wanted => card.tuning.edit("release_after_break", wanted ? 1 : 0)
        }
        ResetSetting {
            setting: "release_after_break"
            label: release.text
        }
    }

    FormCard.FormDelegateSeparator {}

    FormCard.FormTextDelegate {
        text: card.tuning.busy ? "Updating…" : card.tuning.dirty ? "Unsaved adjustments" : "Trigger tuning"
        description: card.tuning.error || (card.managed
                     ? "Apply restarts this controller client with the new settings."
                     : "The next adjustable trigger client will use the saved settings.")
        trailing: Controls.Button {
            objectName: "dsTuningSave"
            visible: !card.managed
            text: "Save tuning"
            icon.name: "dialog-ok-apply"
            enabled: card.tuning.ready && card.tuning.dirty
            onClicked: card.tuning.save()
        }
    }

    FormCard.AbstractFormDelegate {
        background: null
        hoverEnabled: false
        contentItem: Flow {
            spacing: Kirigami.Units.smallSpacing
            Controls.Button {
                objectName: "dsTuningReset"
                text: "Reset effect"
                enabled: card.tuning.ready
                onClicked: card.tuning.reset(false)
            }
            Controls.Button {
                objectName: "dsTuningResetAll"
                text: "Reset all"
                enabled: card.tuning.ready
                onClicked: card.tuning.reset(true)
            }
            Controls.Button {
                objectName: "dsTuningReload"
                text: "Reload saved"
                enabled: !card.tuning.busy
                onClicked: card.tuning.reload()
            }
        }
    }
}
