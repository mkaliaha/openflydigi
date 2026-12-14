// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import QtQuick.Dialogs as Dialogs
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import OpenFlydigi

ColumnLayout {
    id: root
    required property LightingEditor lights
    property bool editsFrames: false
    spacing: 0

    // A native dialog can outlive a slot switch, mode change or reconnect.
    // Invalidate before closing to reject an already queued acceptance.
    onEnabledChanged: if (!enabled) colourDialog.cancelEdit()
    Connections {
        target: root.lights
        function onPaletteChanged() { colourDialog.cancelEdit() }
    }

    Dialogs.ColorDialog {
        id: colourDialog
        objectName: "colourDialog"
        title: "Lighting colour"
        property int row: -1
        property int revision
        function choose(index: int, colour: string) {
            revision = root.lights.paletteRevision
            row = index
            selectedColor = colour
            open()
        }
        function cancelEdit() {
            if (row >= 0) {
                row = -1
                close()
            }
        }
        onRejected: row = -1
        onAccepted: {
            const index = row
            row = -1
            if (index >= 0 && root.enabled)
                root.lights.setColour(revision, index, selectedColor.toString())
        }
    }

    FormCard.FormCard {
        visible: root.lights.loaded

        FormComboBox {
            objectName: "effectCombo"
            text: "Effect"
            // The stored mode byte uses Space Station's numbering, so on
            // load we cannot say which of our effects made what is on the
            // pad. The picker starts on "keep" rather than claiming one.
            description: !root.editsFrames ? "The controller generates the selected lighting effect"
                         : root.lights.effect === 0
                         ? "The pad's own frames are left alone until you pick one"
                         : "Choosing an effect rewrites the frames the pad plays"
            model: root.lights.effectNames
            Binding on currentIndex { value: root.lights.effect; restoreMode: Binding.RestoreNone }
            onActivated: root.lights.effect = currentIndex
        }

        FormCard.FormDelegateSeparator { visible: root.lights.hasBrightness }

        SliderRow {
            objectName: "brightness"
            visible: root.lights.hasBrightness
            label: "Brightness"
            to: root.lights.brightnessMax
            value: root.lights.brightness
            onMoved: (newValue) => root.lights.brightness = newValue
        }

        FormCard.FormDelegateSeparator { visible: root.lights.hasSpeed }

        SliderRow {
            objectName: "speed"
            visible: root.lights.hasSpeed
            label: "Speed"
            from: root.lights.speedMin
            to: root.lights.speedMax
            value: root.lights.speed
            onMoved: (newValue) => root.lights.speed = newValue
        }

        FormCard.FormDelegateSeparator { visible: root.lights.hasGripSync }

        // Keep the stored sync flag untouched on editors without this capability.
        ModelSwitch {
            objectName: "gripSync"
            visible: root.lights.hasGripSync
            enabled: visible
            text: "Vibration light effect"
            description: !root.editsFrames ? "Adds a light response while a grip motor vibrates."
                         : "The pad dims part of the ring while a grip motor "
                         + "runs, on top of whatever effect is playing."
            value: root.lights.gripSync
            onMoved: (wanted) => root.lights.gripSync = wanted
        }
    }

    FormCard.FormHeader {
        visible: root.lights.loaded && root.lights.colours.allowed > 0
        title: "Colours"
    }

    FormCard.FormCard {
        visible: root.lights.loaded && root.lights.colours.allowed > 0

        // The swatches sit side by side in one delegate rather than being
        // a row each. Colours are easier to compare next to each other,
        // and it keeps the Repeater out of the FormCard itself: adding a
        // colour there creates a form delegate on the fly, which trips a
        // bug in kirigami-addons 1.12 where FormDelegateBackground reads
        // `control.parent.visibleChildren` without the null guard it uses
        // on the line above.
        FormCard.AbstractFormDelegate {
            objectName: "colourRow"
            background: null
            hoverEnabled: false

            contentItem: Flow {
                spacing: Kirigami.Units.largeSpacing

                Controls.Label {
                    text: root.lights.colours.count === 1 ? "Colour" : "Colours"
                    height: Kirigami.Units.gridUnit * 1.75
                    verticalAlignment: Text.AlignVCenter
                }

                Repeater {
                    model: root.lights.colours

                    delegate: Controls.AbstractButton {
                        id: swatch

                        required property int index
                        required property string colour

                        objectName: "colourSwatch" + swatch.index
                        implicitWidth: Kirigami.Units.gridUnit * 3
                        implicitHeight: Kirigami.Units.gridUnit * 1.75
                        hoverEnabled: true

                        Controls.ToolTip.visible: swatch.hovered
                        Controls.ToolTip.text: "Click to change this colour ("
                                               + swatch.colour + ")"

                        onClicked: colourDialog.choose(swatch.index, swatch.colour)

                        background: Rectangle {
                            radius: Kirigami.Units.smallSpacing
                            color: swatch.colour
                            border.width: swatch.hovered ? 2 : 1
                            border.color: swatch.hovered
                                          ? Kirigami.Theme.highlightColor
                                          : Kirigami.Theme.disabledTextColor
                        }
                    }
                }

            }
        }

        FormCard.FormDelegateSeparator {
            visible: root.lights.colours.allowed > 1
        }

        FormCard.AbstractFormDelegate {
            visible: root.lights.colours.allowed > 1
            background: null
            hoverEnabled: false

            contentItem: RowLayout {
                spacing: Kirigami.Units.smallSpacing

                Item { Layout.fillWidth: true }

                Controls.Button {
                    objectName: "addColour"
                    text: "Add a colour"
                    icon.name: "list-add"
                    enabled: root.lights.colours.canAdd
                    onClicked: root.lights.colours.add()
                }

                Controls.Button {
                    objectName: "removeColour"
                    text: "Remove"
                    icon.name: "list-remove"
                    enabled: root.lights.colours.canRemove
                    onClicked: root.lights.colours.remove()
                }
            }
        }
    }
}
