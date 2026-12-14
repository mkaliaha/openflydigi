// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import QtQuick.Dialogs as Dialogs
import org.kde.kirigami as Kirigami
import OpenFlydigi

Kirigami.Dialog {
    id: library
    objectName: "profileLibraryDialog"
    title: "Profile library"
    standardButtons: Kirigami.Dialog.Close
    preferredWidth: Kirigami.Units.gridUnit * 29

    readonly property var entry: App.library.entries[entries.currentIndex] ?? ({})
    // A native file picker may still deliver its result after close().
    // Keep each request pinned to the original library and controller.
    function retireRequests() {
        importFile.epoch = -1
        exportFile.epoch = -1
        removePrompt.epoch = -1
        importFile.close()
        exportFile.close()
        removePrompt.close()
        restorePrompt.retire()
    }

    onVisibleChanged: {
        if (visible)
            App.library.refresh()
        else
            retireRequests()
    }

    Connections {
        target: App.library
        function onEpochChanged() {
            library.retireRequests()
            name.clear()
            if (library.visible)
                App.library.refresh()
        }
        function onPreviewOpened() {
            // Some packages need an asynchronous preview on Controller.
            if (library.visible)
                library.close()
        }
    }

    ColumnLayout {
        spacing: Kirigami.Units.smallSpacing

        Controls.ComboBox {
            id: family
            objectName: "libraryFamily"
            Layout.fillWidth: true
            visible: App.library.canChoose
            enabled: !App.library.busy
            Accessible.name: "Controller family"
            wheelEnabled: false
            model: App.library.families
            Binding on currentIndex { value: App.library.familyIndex; restoreMode: Binding.RestoreNone }
            onActivated: index => App.library.selectFamily(index)
        }
        Controls.Label {
            Layout.fillWidth: true
            font.bold: true
            visible: !family.visible
            text: App.library.families[App.library.familyIndex] ?? ""
        }
        Controls.Label {
            Layout.fillWidth: true
            Layout.preferredWidth: Kirigami.Units.gridUnit * 26
            wrapMode: Text.Wrap
            visible: text !== ""
            text: App.library.note
        }
        Controls.Label { text: "Saved profiles"; font.bold: true }
        Controls.ComboBox {
            id: entries
            objectName: "libraryEntries"
            Layout.fillWidth: true
            wheelEnabled: false
            model: App.library.entries
            textRole: "label"
            enabled: count > 0 && !App.library.busy
            displayText: count > 0 ? currentText : "No saved profiles"
        }
        Controls.Label {
            Layout.fillWidth: true
            wrapMode: Text.WrapAnywhere
            textFormat: Text.PlainText
            text: library.entry.error || (library.entry.source
                  ? "Profile " + (library.entry.source.slot + 1) + " · " + library.entry.source.uid
                    + (library.entry.source.mock ? " · Simulated" : "")
                    + "\nCaptured " + library.entry.source.captured_at : "")
            visible: text !== ""
        }
        Flow {
            Layout.fillWidth: true
            spacing: Kirigami.Units.smallSpacing
            Controls.Button {
                objectName: "libraryImport"
                text: "Import…"
                enabled: !App.library.busy
                onClicked: {
                    importFile.epoch = App.library.epoch
                    importFile.open()
                }
            }
            Controls.Button {
                objectName: "libraryExport"
                text: "Export…"
                enabled: !App.library.busy && !!library.entry.name
                onClicked: {
                    exportFile.epoch = App.library.epoch
                    exportFile.entryId = library.entry.id
                    exportFile.open()
                }
            }
            Controls.Button {
                objectName: "libraryRemove"
                text: "Remove…"
                enabled: !App.library.busy && !!library.entry.id
                onClicked: {
                    removePrompt.epoch = App.library.epoch
                    removePrompt.entryId = library.entry.id
                    removePrompt.entryLabel = library.entry.label
                    removePrompt.open()
                }
            }
        }
        Kirigami.Separator { Layout.fillWidth: true }
        Controls.Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            text: App.library.slot > 0 ? App.devices.currentLabel + " · Profile " + App.library.slot
                : "Connect a compatible controller and load its active profile to back up or restore."
        }
        Controls.TextField {
            id: name
            objectName: "libraryBackupName"
            Layout.fillWidth: true
            placeholderText: "Name for a new backup"
            maximumLength: 120
            enabled: App.library.canBackup && !App.library.busy
        }
        Controls.Button {
            objectName: "libraryBackup"
            text: "Back up active slot"
            enabled: App.library.canBackup && !App.library.busy
            onClicked: App.library.backup(App.library.epoch, name.text)
        }
        Controls.Button {
            objectName: "libraryRestore"
            text: "Restore selected profile…"
            enabled: App.library.canRestore && !!library.entry.name && !App.library.busy
            onClicked: restorePrompt.request()
        }
        Controls.Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            visible: App.library.dirty
            text: "Backups read the slot on the controller. Apply or discard your pending edits before restoring."
        }
        Controls.Label {
            objectName: "libraryMessage"
            Layout.fillWidth: true
            wrapMode: Text.WrapAnywhere
            textFormat: Text.PlainText
            text: App.library.busy ? "Working…" : App.library.message
            visible: text !== ""
        }
    }

    Dialogs.FileDialog {
        id: importFile
        objectName: "libraryImportFile"
        property int epoch: -1
        title: "Import a profile"
        nameFilters: ["Profile packages (*.json)"]
        onRejected: epoch = -1
        onAccepted: {
            const request = epoch
            epoch = -1
            if (request === App.library.epoch)
                App.library.importFile(request, selectedFile)
        }
    }
    Dialogs.FileDialog {
        id: exportFile
        objectName: "libraryExportFile"
        property int epoch: -1
        property string entryId
        title: "Export a profile to a new file"
        nameFilters: ["Profile packages (*.json)"]
        defaultSuffix: "json"
        fileMode: Dialogs.FileDialog.SaveFile
        onRejected: epoch = -1
        onAccepted: {
            const request = epoch
            epoch = -1
            if (request === App.library.epoch)
                App.library.exportFile(request, entryId, selectedFile)
        }
    }
    Kirigami.PromptDialog {
        id: restorePrompt
        objectName: "libraryRestorePrompt"
        property int review
        property string chosenName
        property string chosenWarnings
        property string destination
        property string destinationLabel
        property int slot
        function retire() {
            App.navigation.cancel(review)
            review = 0
            close()
        }
        function request() {
            const epoch = App.library.epoch
            chosenName = library.entry.name
            destination = App.devices.pad
            destinationLabel = App.devices.currentLabel
            slot = App.library.slot
            const preview = App.library.reviewRestore(epoch, library.entry.id)
            if (!preview || epoch !== App.library.epoch)
                return
            review = App.navigation.reviewRestore(preview)
            if (!review)
                return
            if (!library.visible || epoch !== App.library.epoch) {
                retire()
                return
            }
            chosenWarnings = App.library.reviewWarnings(preview)
            open()
        }
        onClosed: {
            App.navigation.cancel(review)
            review = 0
        }
        title: "Restore " + chosenName + "?"
        subtitle: "Replace Profile " + slot + " on " + destinationLabel
                  + " (" + destination + "). A recovery copy will be saved before writing. "
                  + "The controller may retain these changes after a restart."
                  + (chosenWarnings ? "\n\n" + chosenWarnings : "")
        standardButtons: Kirigami.Dialog.Cancel
        customFooterActions: Kirigami.Action {
            text: "Restore"
            enabled: restorePrompt.review > 0 && restorePrompt.review === App.navigation.validReview
            onTriggered: {
                App.navigation.proceed(restorePrompt.review)
                restorePrompt.close()
            }
        }
    }
    Kirigami.PromptDialog {
        id: removePrompt
        objectName: "libraryRemovePrompt"
        property int epoch: -1
        property string entryId
        property string entryLabel
        title: "Remove " + entryLabel + " from the library?"
        standardButtons: Kirigami.Dialog.Cancel
        onClosed: epoch = -1
        customFooterActions: Kirigami.Action {
            text: "Remove"
            enabled: removePrompt.visible && removePrompt.epoch === App.library.epoch && !App.library.busy
            onTriggered: {
                App.library.remove(removePrompt.epoch, removePrompt.entryId)
                removePrompt.close()
            }
        }
    }
}
