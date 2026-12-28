// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
//
// SPDX-License-Identifier: GPL-3.0-or-later

// The CD2 charging dock: its four switches and its lighting.
//
// Whichever dock the picker has selected — there can be more than one, and they
// are told apart by uid, so nothing here says "the dock".
//
// Each switch has its own acknowledgement. The upload button sends a
// complete animation and reads the resulting lighting header back.

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import QtQuick.Dialogs as Dialogs
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import OpenFlydigi
import "../components"

Kirigami.ScrollablePage {
    id: page
    objectName: "dockPage"
    title: "Dock"

    readonly property bool dockLightingEnabled: App.dock.present
        && (App.dock.ledSync || App.dock.showAnimationWhenCharging)

    // Which swatch the colour dialog is editing.
    property int editingColour: -1
    Connections {
        target: App.dock
        function onSelectionChanged() {
            page.editingColour = -1
            colourDialog.close()
            pictureDialog.close()
            stockPicker.dismiss()
        }
    }

    // The wedge plays a chosen animation at the interval the dock will play it,
    // because a still frame of one says almost nothing and the upload is far
    // too long to be how you find out what you picked. Each tick samples one
    // frame and remembers it, so a second time round the loop costs nothing.
    Timer {
        objectName: "dockPreviewTimer"
        running: App.dock.present && App.dock.isPicture && App.dock.animated && page.visible
        // Floored, because the spin box goes below what a QML timer honours.
        interval: Math.max(20, App.dock.intervalMs)
        repeat: true
        onTriggered: App.dock.previewFrame = App.dock.previewFrame + 1
    }

    StockPicker {
        id: stockPicker
        prefix: "dock"
        currentLabel: "This dock"
        editions: App.dock.stockEditions
        onAboutToShow: App.dock.refreshStockCache()
        onPicked: (sku, allowDownload) => { if (App.dock.present) App.dock.pickStock(sku, allowDownload) }
    }

    Dialogs.FileDialog {
        id: pictureDialog
        objectName: "dockPictureDialog"
        title: "Choose a picture or stock animation for the dock"
        nameFilters: ["Images and animations (*.png *.jpg *.jpeg *.gif *.bmp *.webp *.dat)",
                      "Flydigi CD2 stock animations (*.dat)",
                      "All files (*)"]
        onAccepted: if (App.dock.present) App.dock.openImage(selectedFile)
    }

    ColumnLayout {
        spacing: Kirigami.Units.largeSpacing
        enabled: App.dock.present

        Kirigami.PlaceholderMessage {
            objectName: "noDock"
            Layout.fillWidth: true
            Layout.topMargin: Kirigami.Units.gridUnit * 3
            visible: !App.dock.loaded && App.devices.dockCount === 0
            icon.name: "battery-full-charging"
            text: "No charging dock"
            explanation: "A CD2 has to be plugged into the computer, not only "
                       + "into power. With one attached, pick it in the sidebar."
        }

        Kirigami.PlaceholderMessage {
            objectName: "dockNotSelected"
            Layout.fillWidth: true
            Layout.topMargin: Kirigami.Units.gridUnit * 3
            visible: App.devices.dockCount > 0 && !App.dock.loaded
            icon.name: "battery-full-charging"
            text: App.devices.currentIndex < 0 ? "Selected dock offline" : "Reading the dock…"
            explanation: App.dock.error !== "" ? App.dock.error : ""
        }

        Kirigami.InlineMessage {
            Layout.fillWidth: true
            visible: App.dock.loaded && !App.dock.present
            type: Kirigami.MessageType.Information
            text: "Dock offline. Reconnect it to edit these settings."
        }

        Kirigami.InlineMessage {
            Layout.fillWidth: true
            visible: App.dock.loaded && App.dock.error !== ""
            type: Kirigami.MessageType.Error
            text: App.dock.error
        }

        FormCard.FormHeader {
            Layout.fillWidth: true
            visible: App.dock.loaded
            title: "Device"
        }

        FormCard.FormCard {
            Layout.fillWidth: true
            visible: App.dock.loaded

            FormCard.FormTextDelegate {
                objectName: "dockModel"
                text: App.dock.model !== "" ? App.dock.model : "Charging dock"
                description: {
                    const bits = [];
                    if (App.dock.nickname !== "")
                        bits.push("named “" + App.dock.nickname + "”");
                    if (App.dock.firmware !== "")
                        bits.push("firmware " + App.dock.firmware);
                    if (App.dock.present)
                        bits.push(App.dock.dockedState);
                    return bits.join(" · ");
                }
            }

            FormCard.FormDelegateSeparator {}

            FormCard.FormTextDelegate {
                objectName: "dockUid"
                text: "Uid"
                // The name this dock keeps across reconnects, and what
                // `flydigi-charger --device` takes.
                description: App.dock.uid !== "" ? App.dock.uid : "not reported"
            }
        }

        FormCard.FormHeader {
            Layout.fillWidth: true
            visible: App.dock.loaded
            title: "Switches"
        }

        // Said rather than left to be inferred. These four take effect as they
        // move -- they are standalone commands with nothing to commit, exactly
        // like the pad's own device settings -- while the lighting below has an
        // Apply button, because an effect is 24 kB of frames and several
        // seconds. One page doing both without saying so reads as a page whose
        // top half you forgot to apply.
        Controls.Label {
            objectName: "dockSwitchNote"
            Layout.fillWidth: true
            Layout.leftMargin: Kirigami.Units.largeSpacing
            Layout.rightMargin: Kirigami.Units.largeSpacing
            visible: App.dock.loaded
            wrapMode: Text.WordWrap
            font: Kirigami.Theme.smallFont
            color: Kirigami.Theme.disabledTextColor
            text: "Each switch takes effect immediately. If the dock does not "
                + "acknowledge a change, the switch returns to its last confirmed position."
        }

        FirmwareNotice {
            objectName: "dockSleepConflict"
            applies: page.dockLightingEnabled && App.dock.sleepWhenCharging
            symptom: "“Sleep while docked” turns off both the pad and dock lights."
            workaround: "Turn it off to use " + (App.dock.ledSync && App.dock.showAnimationWhenCharging
                ? "Lighting sync and Power display." : App.dock.ledSync ? "Lighting sync." : "Power display.")
        }

        // CD2 reports occupancy and charge, but cannot identify the seated pad.
        FirmwareNotice {
            objectName: "dockWakeLighting"
            applies: page.dockLightingEnabled && !App.dock.sleepWhenCharging
            symptom: "After you turn off “Sleep while docked”, an Apex 6 Pro may return to its own lighting effect."
            workaround: {
                if (App.dock.showAnimationWhenCharging && App.dock.ledSync)
                    return "Toggle Power display off and back on for the charging animation, or Lighting sync for other effects.";
                if (App.dock.showAnimationWhenCharging)
                    return "Toggle Power display off and back on to restore the charging animation.";
                return "Toggle Lighting sync off and back on to restore the effect.";
            }
        }

        FormCard.FormCard {
            Layout.fillWidth: true
            visible: App.dock.loaded

            ModelSwitch {
                objectName: "dockSleepWhenCharging"
                // Named for what it does. Flydigi's own label is "Intelligent
                // start", which says nothing about taking two devices' lighting
                // down -- and that is the whole of what you notice.
                text: "Sleep while docked"
                description: "Both the pad and the dock go dark while a pad "
                           + "sits in it. Flydigi call this “Intelligent start”."
                value: App.dock.sleepWhenCharging
                onMoved: (wanted) => App.dock.sleepWhenCharging = wanted
            }

            FormCard.FormDelegateSeparator {}

            ModelSwitch {
                objectName: "dockLedSync"
                text: "Lighting sync"
                description: "Sync the pad’s light strip with ordinary dock effects."
                value: App.dock.ledSync
                onMoved: (wanted) => App.dock.ledSync = wanted
            }

            FormCard.FormDelegateSeparator {}

            ModelSwitch {
                objectName: "dockCloseWithSystem"
                text: "Close when shut down"
                description: "go dark when the host powers off"
                value: App.dock.closeWithSystem
                onMoved: (wanted) => App.dock.closeWithSystem = wanted
            }

            FormCard.FormDelegateSeparator {}

            ModelSwitch {
                objectName: "dockPowerDisplay"
                text: "Power display"
                // Space Station forces this and Intelligent start apart in its
                // own UI. Nothing in the firmware does, so nothing here does.
                description: "Show the charging animation even when Lighting sync is off."
                value: App.dock.showAnimationWhenCharging
                onMoved: (wanted) => App.dock.showAnimationWhenCharging = wanted
            }
        }

        FormCard.FormHeader {
            Layout.fillWidth: true
            visible: App.dock.loaded
            title: "Lighting"
        }

        FormCard.FormCard {
            Layout.fillWidth: true
            visible: App.dock.loaded

            FormComboBox {
                objectName: "dockModeBox"
                text: "Effect"
                description: App.dock.isDefault && !App.dock.hasStock
                    ? "The dock reports Default. Pick an animation to preview or restore it."
                    : "Applying lighting replaces the animation on all 162 LEDs."
                displayText: App.dock.isDefault ? "Default" : currentText
                model: App.dock.modeNames
                currentIndex: App.dock.modeIndex
                onActivated: (index) => App.dock.modeIndex = index
            }

            FormCard.FormDelegateSeparator {}

            FormCard.FormButtonDelegate {
                objectName: "dockPickStockButton"
                text: "Pick stock animation…"
                description: App.dock.hasStockEdition
                    ? "Restore this dock’s animation or use another edition as Custom."
                    : "No stock mapping for DeviceType " + App.dock.deviceType
                      + ". You can still send another edition as Custom."
                icon.name: "folder-pictures"
                enabled: !App.dock.busy && !App.dock.loadingStock
                onClicked: stockPicker.open()
            }

            FormCard.FormDelegateSeparator {
                visible: !App.dock.isPicture
            }

            FormCard.AbstractFormDelegate {
                objectName: "dockColourRow"
                background: null
                hoverEnabled: false
                visible: App.dock.coloursUsed > 0

                contentItem: RowLayout {
                    spacing: Kirigami.Units.largeSpacing

                    Controls.Label {
                        text: App.dock.coloursUsed === 1 ? "Colour" : "Colours"
                        Layout.minimumWidth: Kirigami.Units.gridUnit * 7
                    }

                    // One row per swatch, and the colour comes off the row.
                    // This used to run to `coloursUsed` and index into
                    // `App.dock.colours`, which rebuilt a Python list of hex
                    // strings per read and was read twice per swatch -- once
                    // for the length, once for the element. `DockColoursModel`
                    // is the same shape LightingPage's swatches already had.
                    Repeater {
                        model: App.dock.colours

                        delegate: Controls.AbstractButton {
                            id: swatch

                            required property int index
                            required property string colour

                            objectName: "dockColourSwatch" + swatch.index
                            implicitWidth: Kirigami.Units.gridUnit * 3
                            implicitHeight: Kirigami.Units.gridUnit * 1.75
                            hoverEnabled: true

                            Controls.ToolTip.visible: swatch.hovered
                            Controls.ToolTip.text: "Click to change this colour ("
                                                   + swatch.colour + ")"

                            onClicked: {
                                page.editingColour = swatch.index;
                                colourDialog.selectedColor = swatch.colour;
                                colourDialog.open();
                            }

                            background: Rectangle {
                                color: swatch.colour
                                radius: Kirigami.Units.smallSpacing
                                border.width: 1
                                border.color: Kirigami.Theme.disabledTextColor
                            }
                        }
                    }

                    Item { Layout.fillWidth: true }
                }
            }

            FormCard.FormDelegateSeparator {
                visible: App.dock.coloursUsed > 0
            }

            FormCard.AbstractFormDelegate {
                objectName: "dockBrightnessRow"
                background: null
                hoverEnabled: false
                // A picture goes up at full brightness with no control over it,
                // which is what Space Station does too. A slider that did
                // nothing would be worse than none.
                visible: !App.dock.isPicture

                contentItem: RowLayout {
                    spacing: Kirigami.Units.largeSpacing

                    Controls.Label {
                        text: "Brightness"
                        Layout.minimumWidth: Kirigami.Units.gridUnit * 7
                    }

                    Controls.Slider {
                        objectName: "dockBrightness"
                        Layout.fillWidth: true
                        from: 1
                        to: 100
                        stepSize: 1
                        value: Number(App.dock.brightness)
                        onMoved: App.dock.brightness = value

                        SliderWheelGuard {}
                    }

                    Controls.Label {
                        text: String(App.dock.brightness)
                        Layout.minimumWidth: Kirigami.Units.gridUnit * 2
                    }
                }
            }

            FormCard.FormDelegateSeparator {
                visible: App.dock.periodMax > App.dock.periodMin
            }

            FormCard.AbstractFormDelegate {
                objectName: "dockIntervalRow"
                background: null
                hoverEnabled: false
                // A mode with one allowed value has nothing to offer here.
                visible: App.dock.periodMax > App.dock.periodMin

                contentItem: RowLayout {
                    spacing: Kirigami.Units.largeSpacing

                    Controls.Label {
                        text: "Frame interval"
                        Layout.minimumWidth: Kirigami.Units.gridUnit * 7
                    }

                    Controls.Slider {
                        objectName: "dockInterval"
                        Layout.fillWidth: true
                        from: Number(App.dock.periodMin)
                        to: Number(App.dock.periodMax)
                        stepSize: 1
                        value: Number(App.dock.period)
                        onMoved: App.dock.period = value

                        SliderWheelGuard {}
                    }

                    Controls.Label {
                        // Flydigi's own number, and bigger is slower — said
                        // rather than inverted, because their UI says it too.
                        text: App.dock.period + " (bigger is slower)"
                        Layout.minimumWidth: Kirigami.Units.gridUnit * 9
                    }
                }
            }

            FormCard.FormDelegateSeparator {
                visible: App.dock.usesDirection
            }

            FormComboBox {
                objectName: "dockDirectionBox"
                text: "Direction"
                visible: App.dock.usesDirection
                model: App.dock.directionNames
                currentIndex: App.dock.directionIndex
                onActivated: (index) => App.dock.directionIndex = index
            }

            FormCard.FormDelegateSeparator {
                visible: !App.dock.isPicture
            }

            // Applying a computed effect is the end of this card, so the button
            // belongs here. A picture is not: it has a whole card of its own
            // below, and its copy of this row sits at the bottom of that.
            DockApplyRow {
                objectName: "dockApplyRow"
                visible: !App.dock.isPicture
                hint: "The dock has no effect generator: applying computes "
                    + "every frame here and uploads the lot, which takes a few "
                    + "seconds."
            }
        }

        // -- the picture ---------------------------------------------------
        //
        // Only while “Picture” is the chosen effect. It is a section of the
        // Lighting card's business rather than a page of its own: what it
        // produces is the frames that card's Apply button sends, and a separate
        // page with its own Apply would have two buttons writing one config.

        FormCard.FormHeader {
            Layout.fillWidth: true
            visible: App.dock.loaded && App.dock.isPicture
            title: App.dock.hasStock ? "Stock animation" : "Picture"
        }

        FormCard.FormCard {
            Layout.fillWidth: true
            visible: App.dock.loaded && App.dock.isPicture

            FormCard.FormTextDelegate {
                objectName: "dockStockReview"
                visible: App.dock.hasStock
                text: App.dock.imageName
                description: (App.dock.isDefault ? "Default" : "Custom") + " · "
                    + App.dock.frameCount + " frames · " + App.dock.intervalMs + " ms per frame · "
                    + App.dock.brightness + "% brightness"
            }

            // What the dock will show, on the panel it will show it on. One
            // pixel per LED is a drastic resampling — a photograph becomes 162
            // dots — so this is not a nicety: it is the only way to find out
            // whether a picture survives the trip before spending half a
            // minute of packets discovering that it does not.
            FormCard.AbstractFormDelegate {
                objectName: "dockWedgeRow"
                background: null
                hoverEnabled: false

                contentItem: ColumnLayout {
                    spacing: Kirigami.Units.largeSpacing

                    Rectangle {
                        Layout.fillWidth: true
                        Layout.maximumWidth: Kirigami.Units.gridUnit * 24
                        Layout.alignment: Qt.AlignHCenter
                        implicitWidth: Kirigami.Units.gridUnit * 18
                        implicitHeight: width * App.dock.wedgeViewHeight
                                              / App.dock.wedgeViewWidth
                        color: "#1b1c1e"
                        radius: Kirigami.Units.smallSpacing

                        LedWedge {
                            objectName: "dockWedge"
                            anchors.fill: parent
                            anchors.margins: Kirigami.Units.smallSpacing
                            centres: App.dock.wedgeCentres
                            outline: App.dock.wedgeOutline
                            viewWidth: Number(App.dock.wedgeViewWidth)
                            viewHeight: Number(App.dock.wedgeViewHeight)
                            ledRadius: App.dock.wedgeRadius
                            colours: App.dock.frameColours
                        }
                    }

                    Controls.Label {
                        objectName: "dockWedgeCaption"
                        Layout.alignment: Qt.AlignHCenter
                        font: Kirigami.Theme.smallFont
                        color: Kirigami.Theme.disabledTextColor
                        text: App.dock.hasImage
                            ? (App.dock.animated
                               ? "frame " + (App.dock.previewFrame + 1) + " of "
                                 + App.dock.frameCount
                               : "162 LEDs, one pixel each")
                            : "No picture chosen"
                    }
                }
            }

            FormCard.FormDelegateSeparator {}

            FormCard.AbstractFormDelegate {
                objectName: "dockPictureFileRow"
                background: null
                hoverEnabled: false

                contentItem: RowLayout {
                    spacing: Kirigami.Units.largeSpacing

                    Controls.Label {
                        Layout.fillWidth: true
                        Layout.preferredWidth: 0
                        elide: Text.ElideMiddle
                        text: App.dock.hasImage ? App.dock.imageName
                                                : "Image, animated GIF or stock .dat"
                        color: App.dock.hasImage ? Kirigami.Theme.textColor
                                                 : Kirigami.Theme.disabledTextColor
                    }

                    Controls.Button {
                        objectName: "dockChoosePictureButton"
                        text: "Choose picture…"
                        icon.name: "document-open"
                        enabled: !App.dock.busy && !App.dock.loadingStock
                        onClicked: pictureDialog.open()
                    }

                    Controls.Button {
                        objectName: "dockClearPictureButton"
                        text: "Clear"
                        icon.name: "edit-clear"
                        enabled: !App.dock.busy && App.dock.hasImage
                        onClicked: App.dock.clearImage()
                    }
                }
            }

            FormCard.FormDelegateSeparator {
                visible: App.dock.imageMessage !== ""
            }

            FormCard.FormTextDelegate {
                objectName: "dockPictureMessage"
                visible: App.dock.imageMessage !== ""
                text: App.dock.imageMessage
            }

            FormCard.FormDelegateSeparator {
                visible: App.dock.hasImage && !App.dock.hasStock
            }

            // The crop stage. The window in the middle is the 334x304 canvas
            // the LEDs are read out of, at Space Station's own size, and the
            // picture is dragged under it rather than the window over it.
            FormCard.AbstractFormDelegate {
                objectName: "dockCropRow"
                background: null
                hoverEnabled: false
                visible: App.dock.hasImage && !App.dock.hasStock

                contentItem: CropStage {
                    prefix: "dock"
                    frame: App.dock
                    // Clamped: a source that decoded fewer frames than the trim
                    // believes would otherwise be asked for a frame it does not
                    // have.
                    currentFrame: Math.min(App.dock.sourceFrameCount - 1,
                                           App.dock.trimMin + App.dock.previewFrame)
                }
            }

            FormCard.FormDelegateSeparator {
                visible: App.dock.hasImage && !App.dock.hasStock
            }

            FormComboBox {
                objectName: "dockFitBox"
                visible: App.dock.hasImage && !App.dock.hasStock
                text: "Fit"
                description: "how the picture starts out in the window — "
                           + "Space Station offers no choice here and always "
                           + "fills"
                model: App.dock.imageFitModes
                currentIndex: App.dock.imageFitMode
                onActivated: (index) => App.dock.imageFitMode = index
            }

            FormCard.FormDelegateSeparator {
                visible: App.dock.hasImage && !App.dock.hasStock && App.dock.sourceFrameCount > 1
            }

            // The trim bar. Both ends are inclusive frame indices, as Space
            // Station's are, and the range will not go below one frame or above
            // the two hundred their own bar stops at.
            FormCard.AbstractFormDelegate {
                objectName: "dockTrimRow"
                background: null
                hoverEnabled: false
                visible: App.dock.hasImage && !App.dock.hasStock && App.dock.sourceFrameCount > 1

                contentItem: ColumnLayout {
                    spacing: Kirigami.Units.smallSpacing

                    Controls.Label {
                        text: "Frames"
                        Layout.fillWidth: true
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: Kirigami.Units.gridUnit * 2.5
                        color: "black"
                        radius: Kirigami.Units.smallSpacing
                        clip: true

                        Image {
                            objectName: "dockFilmstrip"
                            anchors.fill: parent
                            source: Qt.resolvedUrl(App.dock.filmstripSource)
                            fillMode: Image.Stretch
                            smooth: true
                            cache: true
                        }

                        // The frames that will not be sent, greyed where they
                        // sit rather than only implied by two handles below.
                        Repeater {
                            model: [
                                {a: 0, b: App.dock.trimMin},
                                {a: App.dock.trimMax + 1, b: App.dock.sourceFrameCount}
                            ]

                            delegate: Rectangle {
                                id: dropped
                                required property var modelData

                                readonly property real step:
                                    parent.width / Math.max(1, App.dock.sourceFrameCount)
                                x: dropped.modelData.a * dropped.step
                                width: Math.max(0, (dropped.modelData.b - dropped.modelData.a)
                                                   * dropped.step)
                                height: parent.height
                                color: "#000000"
                                opacity: 0.65
                            }
                        }
                    }

                    Controls.RangeSlider {
                        id: trimSlider
                        objectName: "dockTrim"
                        Layout.fillWidth: true
                        from: 0
                        to: Math.max(1, App.dock.sourceFrameCount - 1)
                        stepSize: 1
                        snapMode: Controls.RangeSlider.SnapAlways

                        // Set rather than bound. Dragging a handle assigns to
                        // its own `value`, which destroys any binding that was
                        // there — so the model pushes both ends back on every
                        // change instead, and a range the model refuses visibly
                        // springs back.
                        // Each end clamps against the other as it is written,
                        // so a pair that moves wholesale one way or the other
                        // needs the first end written again once the second has
                        // made room. Cheaper than deciding which order applies.
                        function showTrim() {
                            trimSlider.first.value = App.dock.trimMin;
                            trimSlider.second.value = App.dock.trimMax;
                            trimSlider.first.value = App.dock.trimMin;
                        }

                        Component.onCompleted: trimSlider.showTrim()

                        Connections {
                            target: App.dock
                            function onImageChanged() { trimSlider.showTrim(); }
                        }

                        first.onMoved: App.dock.setTrim(trimSlider.first.value,
                                                        trimSlider.second.value)
                        second.onMoved: App.dock.setTrim(trimSlider.first.value,
                                                         trimSlider.second.value)
                    }

                    Controls.Label {
                        objectName: "dockTrimLabel"
                        Layout.fillWidth: true
                        font: Kirigami.Theme.smallFont
                        color: Kirigami.Theme.disabledTextColor
                        text: "frames " + (App.dock.trimMin + 1) + " to "
                            + (App.dock.trimMax + 1) + " of "
                            + App.dock.sourceFrameCount
                    }
                }
            }

            FormCard.FormDelegateSeparator {
                visible: App.dock.animated
            }

            FormCard.AbstractFormDelegate {
                objectName: "dockIntervalPictureRow"
                background: null
                hoverEnabled: false
                visible: App.dock.animated

                contentItem: RowLayout {
                    spacing: Kirigami.Units.largeSpacing

                    Controls.Label {
                        text: "Frame time"
                        Layout.minimumWidth: Kirigami.Units.gridUnit * 7
                    }

                    Controls.SpinBox {
                        id: frameInterval
                        objectName: "dockPictureInterval"
                        from: App.dock.intervalMin
                        to: App.dock.intervalMax
                        // One unit of what the dock stores, so every step of
                        // the box is a step the hardware can actually take.
                        stepSize: App.dock.intervalStep
                        value: App.dock.intervalMs
                        editable: true
                        // `org.kde.desktop` turns the wheel on for SpinBox and
                        // Qt's own default leaves it off, so without this a
                        // scroll over the box retimes the animation instead of
                        // moving the page. See components/FormComboBox.qml.
                        wheelEnabled: false
                        // Commit the same timing the wedge and the dock will use,
                        // even when a typed value rounds back to the current step.
                        valueFromText: (text, locale) => {
                            try {
                                const ms = Number.fromLocaleString(locale, text);
                                if (Number.isInteger(ms)) {
                                    const step = App.dock.hasStock ? frameInterval.stepSize : 1;
                                    return Math.round(ms / step) * step;
                                }
                            } catch (error) {}
                            return frameInterval.value;
                        }
                        onValueModified: App.dock.intervalMs = value
                    }

                    Controls.Label {
                        Layout.fillWidth: true
                        Layout.preferredWidth: 0
                        wrapMode: Text.WordWrap
                        font: Kirigami.Theme.smallFont
                        color: Kirigami.Theme.disabledTextColor
                        // Said because the wire is coarser than the box, and
                        // because the number is measured rather than assumed:
                        // Space Station writes it as though a unit were 10 ms
                        // and their animations play at half speed on the dock.
                        text: App.dock.hasStock
                            ? "ms per frame. Changing the original timing sends the animation as Custom."
                            : "ms per frame — the GIF's own average to start "
                            + "with. The dock stores this in units of "
                            + App.dock.intervalStep + " ms, so that is what it "
                            + "rounds to."
                    }
                }
            }

            FormCard.FormDelegateSeparator {
                visible: App.dock.hasImage
            }

            FormCard.FormTextDelegate {
                objectName: "dockPictureCost"
                visible: App.dock.hasImage
                text: App.dock.frameCount === 1
                      ? "One frame" : App.dock.frameCount + " frames"
                description: App.dock.imageEstimate
            }

            FormCard.FormDelegateSeparator {}

            // The bottom of everything it applies. The Lighting card's copy is
            // hidden while a picture is the effect, so there is one of these on
            // screen and it is always below the work.
            DockApplyRow {
                objectName: "dockPictureApplyRow"
                hint: App.dock.hasStock
                    ? (App.dock.isDefault ? "Restore this dock’s Default animation."
                                          : "Send this animation as Custom.")
                      + " This overwrites the current frames. They cannot be backed up."
                    : App.dock.hasImage
                    ? "The dock plays frames rather than generating them, so "
                      + "this sends every frame of the picture as it is framed "
                      + "above."
                    : "Choose a picture first — a custom effect with no frames "
                      + "would leave the dock playing whatever is still in its "
                      + "frame memory."
            }
        }
    }

    Dialogs.ColorDialog {
        id: colourDialog
        objectName: "dockColourDialog"
        title: "Dock lighting colour"
        onAccepted: {
            if (App.dock.present && page.editingColour >= 0)
                App.dock.setColour(page.editingColour, selectedColor);
            page.editingColour = -1;
        }
    }
}
