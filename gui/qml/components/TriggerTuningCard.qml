// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import OpenFlydigi

FormCard.FormCard {
    id: card
    required property TriggerTuningModel tuning
    property bool managed: false
    readonly property var draft: tuning.values

    onTuningChanged: {
        if (tuning && !tuning.dirty)
            tuning.reload();
    }

    component TuningSlider: SliderRow {
        required property var modelData
        objectName: "dsTuning_" + modelData.key
        label: modelData.label
        description: modelData.hint
        from: modelData.minimum
        to: modelData.maximum
        value: card.draft[modelData.key] ?? 0
        enabled: card.tuning.ready && (!modelData.requiresRelease || !!card.draft.release_after_break)
        onMoved: wanted => card.tuning.edit(modelData.key, wanted)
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

    ModelSwitch {
        objectName: "dsTuningRelease"
        visible: card.draft.release_after_break !== undefined
        enabled: card.tuning.ready
        text: "Release after breakthrough"
        description: "Switch to Normal after passing the break. This can soften the kick."
        value: !!card.draft.release_after_break
        onMoved: wanted => card.tuning.edit("release_after_break", wanted ? 1 : 0)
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
