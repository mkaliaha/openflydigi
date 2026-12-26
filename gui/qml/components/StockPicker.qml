// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami
import OpenFlydigi

Kirigami.Dialog {
    id: picker

    required property string prefix
    required property string currentLabel
    required property var editions
    signal picked(int sku, bool allowDownload)

    parent: Controls.Overlay.overlay
    objectName: prefix + "StockPicker"
    title: "Pick stock animation"
    preferredWidth: Kirigami.Units.gridUnit * 28
    standardButtons: Kirigami.Dialog.Cancel
    function dismiss() {
        downloadPrompt.edition = null;
        downloadPrompt.close();
        close();
    }

    ColumnLayout {
        spacing: 0
        Repeater {
            model: picker.editions
            delegate: Controls.ItemDelegate {
                id: entry
                required property var modelData
                objectName: picker.prefix + "StockEdition" + modelData.sku
                Layout.fillWidth: true
                text: modelData.name
                icon.name: modelData.downloaded ? "image-x-generic" : "download"
                contentItem: RowLayout {
                    spacing: Kirigami.Units.mediumSpacing
                    Kirigami.Icon {
                        source: entry.icon.name
                        implicitWidth: Kirigami.Units.iconSizes.smallMedium
                        implicitHeight: width
                    }
                    Controls.Label {
                        Layout.fillWidth: true
                        text: entry.text
                        wrapMode: Text.Wrap
                    }
                    Controls.Label {
                        visible: entry.modelData.current
                        text: picker.currentLabel
                        font.bold: true
                    }
                    Controls.Label {
                        visible: !entry.modelData.downloaded
                        text: entry.modelData.size
                    }
                }
                onClicked: {
                    if (modelData.downloaded) {
                        picker.close();
                        picker.picked(modelData.sku, false);
                    } else {
                        downloadPrompt.edition = modelData;
                        downloadPrompt.open();
                    }
                }
            }
        }
    }

    readonly property Kirigami.PromptDialog prompt: Kirigami.PromptDialog {
        id: downloadPrompt
        parent: Controls.Overlay.overlay
        objectName: picker.prefix + "DownloadPrompt"
        property var edition
        title: "Download stock animation?"
        subtitle: edition ? edition.name + " · " + edition.size + "\n\n" + App.downloadWarning : ""
        standardButtons: Kirigami.Dialog.Cancel
        customFooterActions: Kirigami.Action {
            objectName: picker.prefix + "DownloadStock"
            text: "Download from Flydigi"
            icon.name: "download"
            onTriggered: {
                if (!downloadPrompt.edition)
                    return;
                downloadPrompt.close();
                picker.close();
                picker.picked(downloadPrompt.edition.sku, true);
            }
        }
    }
}
