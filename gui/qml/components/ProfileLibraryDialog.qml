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
    standardButtons: Kirigami.Dialog.NoButton
    preferredWidth: Kirigami.Units.gridUnit * 28
    padding: Kirigami.Units.largeSpacing + Kirigami.Units.smallSpacing

    readonly property var entry: App.library.entries[entries.currentIndex] ?? ({})
    readonly property string familyName: App.library.families[App.library.familyIndex] ?? ""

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
    }

    ColumnLayout {
        spacing: Kirigami.Units.largeSpacing

        RowLayout {
            visible: App.library.slot > 0
            spacing: Kirigami.Units.largeSpacing
            Kirigami.Icon {
                source: "input-gaming"
                implicitWidth: Kirigami.Units.iconSizes.smallMedium
                implicitHeight: width
            }
            Kirigami.Heading {
                level: 4
                Layout.fillWidth: true
                Layout.preferredWidth: 0
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                text: App.devices.currentLabel + " · Profile " + App.library.slot
            }
        }

        RowLayout {
            visible: App.library.slot > 0
            spacing: Kirigami.Units.largeSpacing
            Controls.TextField {
                id: name
                objectName: "libraryBackupName"
                Layout.fillWidth: true
                Accessible.name: "Backup name"
                placeholderText: "Backup name (optional)"
                maximumLength: 120
                enabled: App.library.canBackup && !App.library.busy
            }
            Controls.Button {
                objectName: "libraryBackup"
                text: "Back up active slot"
                icon.name: "document-save-as"
                enabled: App.library.canBackup && !App.library.busy
                onClicked: App.library.backup(App.library.epoch, name.text)
            }
        }

        RowLayout {
            visible: App.library.canChoose
            spacing: Kirigami.Units.largeSpacing
            Controls.Label { text: "Controller family" }
            Controls.ComboBox {
                id: family
                objectName: "libraryFamily"
                Layout.fillWidth: true
                enabled: !App.library.busy
                Accessible.name: "Controller family"
                wheelEnabled: false
                model: App.library.families
                Binding on currentIndex { value: App.library.familyIndex; restoreMode: Binding.RestoreNone }
                onActivated: index => App.library.selectFamily(index)
            }
        }

        Controls.Label {
            Layout.fillWidth: true
            Layout.preferredWidth: 0
            wrapMode: Text.Wrap
            color: Kirigami.Theme.disabledTextColor
            visible: App.library.slot === 0
            text: "Connect a compatible controller and load its active profile to back up or restore."
        }

        Kirigami.InlineMessage {
            Layout.fillWidth: true
            visible: App.library.dirty
            type: Kirigami.MessageType.Warning
            text: "Backups read the slot on the controller. Apply or discard your pending edits before restoring."
        }

        Kirigami.Separator {
            Layout.fillWidth: true
            Layout.topMargin: Kirigami.Units.smallSpacing
            Layout.bottomMargin: Kirigami.Units.smallSpacing
        }

        RowLayout {
            Kirigami.Heading {
                level: 4
                Layout.fillWidth: true
                text: App.library.canChoose ? "Saved profiles" : "Saved profiles · " + library.familyName
            }
            Controls.Button {
                objectName: "libraryImport"
                text: "Import…"
                icon.name: "document-import"
                enabled: !App.library.busy
                onClicked: {
                    importFile.epoch = App.library.epoch
                    importFile.open()
                }
            }
        }

        Controls.Label {
            Layout.fillWidth: true
            Layout.preferredWidth: 0
            wrapMode: Text.Wrap
            visible: text !== ""
            color: Kirigami.Theme.disabledTextColor
            text: App.library.note
        }

        Controls.Label {
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.largeSpacing
            visible: entries.count === 0 && !App.library.busy
            horizontalAlignment: Text.AlignHCenter
            color: Kirigami.Theme.disabledTextColor
            text: "No saved profiles yet"
        }

        Controls.ComboBox {
            id: entries
            objectName: "libraryEntries"
            Layout.fillWidth: true
            Layout.preferredWidth: 0
            Accessible.name: "Saved profiles"
            wheelEnabled: false
            model: App.library.entries
            textRole: "label"
            displayText: entryMetrics.elidedText
            visible: count > 0
            enabled: !App.library.busy
            Controls.ToolTip.visible: hovered && displayText !== currentText
            Controls.ToolTip.text: currentText

            TextMetrics {
                id: entryMetrics
                font: entries.font
                text: entries.currentText
                elide: Text.ElideMiddle
                elideWidth: Math.max(0, entries.availableWidth - Kirigami.Units.gridUnit)
            }
        }

        Controls.Label {
            Layout.fillWidth: true
            Layout.preferredWidth: 0
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            color: library.entry.error ? Kirigami.Theme.negativeTextColor : Kirigami.Theme.disabledTextColor
            visible: text !== ""
            text: {
                if (!library.entry.source)
                    return library.entry.error || ""
                const source = library.entry.source
                const date = new Date(source.captured_at)
                const captured = isNaN(date.getTime()) ? source.captured_at
                    : Qt.formatDateTime(date, "d MMM yyyy, hh:mm:ss")
                return "Profile " + (source.slot + 1) + (source.mock ? " (simulated)" : "")
                    + " · Captured " + captured + "\nuid:" + source.uid
            }
        }

        RowLayout {
            visible: entries.count > 0
            spacing: Kirigami.Units.largeSpacing
            Controls.Button {
                objectName: "libraryRestore"
                text: "Restore selected profile…"
                icon.name: "edit-undo"
                visible: App.library.slot > 0
                enabled: App.library.canRestore && !!library.entry.name && !App.library.busy
                onClicked: restorePrompt.request()
            }
            Controls.Button {
                objectName: "libraryExport"
                text: "Export…"
                icon.name: "document-export"
                enabled: !App.library.busy && !!library.entry.name
                onClicked: {
                    exportFile.epoch = App.library.epoch
                    exportFile.entryId = library.entry.id
                    exportFile.open()
                }
            }
            Item { Layout.fillWidth: true }
            Controls.Button {
                objectName: "libraryRemove"
                text: "Remove…"
                icon.name: "edit-delete"
                enabled: !App.library.busy && !!library.entry.id
                onClicked: {
                    removePrompt.epoch = App.library.epoch
                    removePrompt.entryId = library.entry.id
                    removePrompt.entryLabel = library.entry.label
                    removePrompt.open()
                }
            }
        }

        Controls.Label {
            objectName: "libraryMessage"
            Layout.fillWidth: true
            Layout.preferredWidth: 0
            wrapMode: Text.Wrap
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
                  + "Controller settings will stay unchanged. The controller may retain these changes after a restart."
                  + (chosenWarnings ? "\n\n" + chosenWarnings : "")
        standardButtons: Kirigami.Dialog.Cancel
        customFooterActions: Kirigami.Action {
            objectName: "libraryConfirmRestore"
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
