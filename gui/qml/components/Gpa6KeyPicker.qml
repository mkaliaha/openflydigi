// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami
import OpenFlydigi

Controls.Button {
    id: root
    required property TargetFields editor
    required property int currentUsage
    signal chosen(int usage)

    objectName: "gpa6ChooseKey"
    text: root.editor.keyboardKey
    icon.name: "arrow-down"
    Accessible.name: "Choose key, " + text
    onClicked: {
        search.clear()
        picker.open()
    }

    function close() {
        picker.close()
    }

    Controls.Popup {
        id: picker
        objectName: "gpa6KeyPicker"
        anchors.centerIn: Controls.Overlay.overlay
        z: Kirigami.OverlayZStacking.z
        implicitWidth: Kirigami.Units.gridUnit * 18
        implicitHeight: Kirigami.Units.gridUnit * 18
        margins: Kirigami.Units.largeSpacing
        modal: true
        focus: true
        // Accept typing immediately. The desktop fade otherwise
        // finishes after the first key and resets the search result.
        enter: null
        exit: null
        onOpened: {
            keys.currentIndex = keys.model.findIndex(item => item.usage === root.currentUsage)
            keys.positionViewAtIndex(keys.currentIndex, ListView.Center)
            search.forceActiveFocus()
        }

        function choose(index: int) {
            if (!opened || index < 0 || index >= keys.count)
                return
            const usage = keys.model[index].usage
            close()
            root.chosen(usage)
        }

        contentItem: ColumnLayout {
            Controls.TextField {
                id: search
                objectName: "gpa6KeySearch"
                Layout.fillWidth: true
                placeholderText: "Search keys…"
                Accessible.name: "Search keyboard keys"
                Keys.onDownPressed: keys.incrementCurrentIndex()
                Keys.onUpPressed: keys.decrementCurrentIndex()
                onAccepted: picker.choose(keys.currentIndex)
            }
            ListView {
                id: keys
                objectName: "gpa6KeyResults"
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                highlightMoveDuration: 0
                model: picker.visible ? root.editor.keyboardChoices(search.text) : []
                onModelChanged: currentIndex = count ? 0 : -1
                Controls.ScrollBar.vertical: Controls.ScrollBar { }
                delegate: Controls.ItemDelegate {
                    required property int index
                    required property var modelData
                    width: keys.width
                    text: modelData.name
                    highlighted: ListView.isCurrentItem
                    onClicked: picker.choose(index)
                }
                Controls.Label {
                    anchors.centerIn: parent
                    visible: keys.count === 0
                    text: "No matching keys"
                }
            }
        }
    }
}
