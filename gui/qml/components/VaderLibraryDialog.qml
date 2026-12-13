// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Dialogs as Dialogs
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import Apex5

Kirigami.Dialog {
    id: root
    objectName: "vaderLibraryDialog"
    title: "Vader 5 Pro profile library"
    standardButtons: Kirigami.Dialog.Close
    preferredWidth: Kirigami.Units.gridUnit * 29

    readonly property Vader5Model pad: App.vader5
    readonly property VaderLibraryModel library: pad.library
    readonly property var entry: library.entries[profiles.currentIndex] ?? ({})
    readonly property bool busy: library.busy || pad.busy
    readonly property bool padLoaded: pad.available && pad.slot > 0
    property string chosenId
    property string chosenName
    property bool readingPad: false
    onVisibleChanged: {
        if (visible) {
            readingPad = false
            library.refresh()
        }
    }

    Connections {
        target: root.pad
        function onOpenRequested() {
            if (root.visible && root.pad.restoreProfileOnly)
                root.close()
        }
    }

    ColumnLayout {
        spacing: Kirigami.Units.smallSpacing

        Controls.Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            Layout.preferredWidth: Kirigami.Units.gridUnit * 26
            text: "Profiles include mapping, macros, lighting and vibration. Importing a full GPA6 backup "
                  + "keeps only its profile. Controller settings stay on the original pad."
        }
        Controls.ComboBox {
            id: profiles
            objectName: "vaderLibraryEntries"
            Layout.fillWidth: true
            wheelEnabled: false
            model: root.library.entries
            textRole: "label"
            enabled: count > 0 && !root.busy
            displayText: count > 0 ? currentText : "No saved profiles"
        }
        Controls.Label {
            Layout.fillWidth: true
            wrapMode: Text.WrapAnywhere
            textFormat: Text.PlainText
            text: root.entry.error || (root.entry.source
                  ? "Profile " + (root.entry.source.slot + 1) + " · " + root.entry.source.uid
                    + (root.entry.source.mock ? " · Simulated" : "") + "\n" + root.entry.source.captured_at : "")
            visible: text !== ""
        }
        Flow {
            Layout.fillWidth: true
            spacing: Kirigami.Units.smallSpacing
            Controls.Button {
                objectName: "vaderLibraryImport"
                text: "Import…"
                enabled: !root.busy
                onClicked: importFile.open()
            }
            Controls.Button {
                objectName: "vaderLibraryExport"
                text: "Export…"
                enabled: !root.busy && !!root.entry.name
                onClicked: {
                    root.chosenId = root.entry.id
                    exportFile.open()
                }
            }
            Controls.Button {
                objectName: "vaderLibraryRemove"
                text: "Remove…"
                enabled: !root.busy && !!root.entry.id
                onClicked: {
                    root.chosenId = root.entry.id
                    root.chosenName = root.entry.label
                    removePrompt.open()
                }
            }
        }
        Kirigami.Separator { Layout.fillWidth: true }
        Controls.Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            text: root.padLoaded ? App.devices.currentLabel + " · Profile " + root.pad.slot
                            : "Select a compatible Vader 5 Pro and read its active profile to back up or restore."
        }
        Controls.TextField {
            id: name
            objectName: "vaderLibraryBackupName"
            Layout.fillWidth: true
            placeholderText: "Name for a new backup"
            maximumLength: 120
            enabled: root.pad.editable && !root.busy
        }
        Controls.Button {
            objectName: "vaderLibraryBackup"
            text: "Back up active slot"
            enabled: root.pad.editable && !root.busy
            onClicked: {
                root.readingPad = true
                root.library.backup(App.devices.pad, root.pad.slot - 1, name.text)
            }
        }
        Controls.Button {
            objectName: "vaderLibraryRestore"
            text: "Restore selected profile…"
            enabled: root.pad.editable && !root.pad.dirty && !!root.entry.name && !root.busy
            onClicked: {
                root.readingPad = true
                root.library.restore(App.devices.pad, root.pad.slot - 1, root.entry.id, "")
            }
        }
        Controls.Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            visible: root.padLoaded && root.pad.dirty
            text: "Backups read the controller. Apply or discard pending edits before restoring."
        }
        Controls.Label {
            objectName: "vaderLibraryMessage"
            Layout.fillWidth: true
            wrapMode: Text.WrapAnywhere
            textFormat: Text.PlainText
            text: root.busy ? "Working…" : root.readingPad ? root.pad.message : root.library.message
            visible: text !== ""
        }
    }

    Dialogs.FileDialog {
        id: importFile
        title: "Import a Vader 5 Pro GPA6 profile or backup"
        nameFilters: ["Vader 5 Pro profiles and backups (*.json)"]
        onAccepted: {
            root.readingPad = false
            root.library.importFile(selectedFile)
        }
    }
    Dialogs.FileDialog {
        id: exportFile
        title: "Export a Vader 5 Pro profile to a new file"
        nameFilters: ["Vader 5 Pro profile packages (*.json)"]
        defaultSuffix: "json"
        fileMode: Dialogs.FileDialog.SaveFile
        onAccepted: {
            root.readingPad = false
            root.library.exportFile(root.chosenId, selectedFile)
        }
    }
    Kirigami.PromptDialog {
        id: removePrompt
        title: "Remove " + root.chosenName + " from the library?"
        standardButtons: Kirigami.Dialog.Cancel
        customFooterActions: Kirigami.Action {
            text: "Remove"
            enabled: !root.busy
            onTriggered: {
                root.readingPad = false
                root.library.remove(root.chosenId)
                removePrompt.close()
            }
        }
    }
}
