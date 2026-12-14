// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Dialogs as Dialogs
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import Apex5

FormCard.FormCard {
    id: root
    required property Vader5Model pad
    readonly property var light: pad.light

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
                model: root.colours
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
                visible: root.light.mode !== 1 && root.colours.length < 8
                onClicked: colour.choose(root.colours.length)
            }
            Controls.Button {
                text: "Remove last"
                visible: root.colours.length > 1
                onClicked: root.pad.setColour(root.pad.revision, root.colours.length - 1, "")
            }
        }
    }
}
