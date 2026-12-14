// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import QtQuick.Dialogs as Dialogs
import org.kde.kirigami as Kirigami
import Apex5

Kirigami.Dialog {
    id: library
    objectName: "profileLibraryDialog"
    title: "Apex 6 profile library"
    standardButtons: Kirigami.Dialog.Close
    preferredWidth: Kirigami.Units.gridUnit * 29

    readonly property bool onPad: App.padReady && !App.devices.currentIsDock && App.profile.apex6
                                  && App.profile.loaded && App.profile.canSaveToFlash
    readonly property bool clean: !App.profile.dirty && !App.lighting.dirty
                                  && !App.profile.writing && !App.lighting.writing
    readonly property var entry: App.library.entries[entries.currentIndex] || ({})
    property string chosenId
    property string chosenName
    property string chosenWarnings
    property string destination
    property string destinationLabel
    property int slot
    onVisibleChanged: if (visible) App.library.refresh()

    ColumnLayout {
        spacing: Kirigami.Units.smallSpacing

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
            wrapMode: Text.Wrap
            text: library.entry.error || (library.entry.source
                  ? "Captured " + library.entry.source.captured_at + " from Profile "
                    + (library.entry.source.slot + 1) + " · " + library.entry.source.uid : "")
            visible: text !== ""
        }
        Flow {
            Layout.fillWidth: true
            spacing: Kirigami.Units.smallSpacing
            Controls.Button {
                objectName: "libraryImport"
                text: "Import…"
                enabled: !App.library.busy
                onClicked: importFile.open()
            }
            Controls.Button {
                objectName: "libraryExport"
                text: "Export…"
                enabled: !App.library.busy && !!library.entry.name
                onClicked: { library.chosenId = library.entry.id; exportFile.open() }
            }
            Controls.Button {
                objectName: "libraryRemove"
                text: "Remove…"
                enabled: !App.library.busy && !!library.entry.id
                onClicked: {
                    library.chosenId = library.entry.id
                    library.chosenName = library.entry.label
                    removePrompt.open()
                }
            }
        }
        Kirigami.Separator { Layout.fillWidth: true }
        Controls.Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            text: library.onPad ? App.devices.currentLabel + " · Profile " + (App.profile.cfgId + 1)
                                : "Connect an Apex 6 and load its active slot to back up or restore."
        }
        Controls.TextField {
            id: name
            objectName: "libraryBackupName"
            Layout.fillWidth: true
            placeholderText: "Name for a new backup"
            enabled: library.onPad && !App.library.busy
        }
        Controls.Button {
            objectName: "libraryBackup"
            text: "Back up active slot"
            enabled: library.onPad && !App.library.busy
            onClicked: App.library.backup(App.devices.pad, App.profile.cfgId, name.text)
        }
        Controls.Button {
            objectName: "libraryRestore"
            text: "Restore selected profile…"
            enabled: library.onPad && library.clean && !!library.entry.name && !App.library.busy
            onClicked: {
                library.chosenId = library.entry.id
                library.chosenName = library.entry.name
                library.destination = App.devices.pad
                library.destinationLabel = App.devices.currentLabel
                library.slot = App.profile.cfgId
                const review = App.library.reviewRestore(library.destination, library.slot,
                                                         library.chosenId, App.profile.nativePlaybackLimits)
                if (review) {
                    restorePrompt.review = App.navigation.reviewRestore(review)
                    library.chosenWarnings = App.library.reviewWarnings(review)
                    if (restorePrompt.review)
                        restorePrompt.open()
                }
            }
        }
        Controls.Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            visible: library.onPad && !library.clean
            text: "Backups read the slot on the controller. Apply or discard your pending edits before restoring."
        }
        Controls.Label {
            objectName: "libraryMessage"
            Layout.fillWidth: true
            wrapMode: Text.WrapAnywhere
            text: App.library.busy ? "Working…" : App.library.message
            visible: text !== ""
        }
    }

    Dialogs.FileDialog {
        id: importFile
        title: "Import Apex 6 profile"
        nameFilters: ["Profile packages (*.json)"]
        onAccepted: App.library.importFile(selectedFile)
    }
    Dialogs.FileDialog {
        id: exportFile
        title: "Export Apex 6 profile to a new file"
        nameFilters: ["Profile packages (*.json)"]
        defaultSuffix: "json"
        fileMode: Dialogs.FileDialog.SaveFile
        onAccepted: App.library.exportFile(library.chosenId, selectedFile)
    }
    Kirigami.PromptDialog {
        id: restorePrompt
        objectName: "libraryRestorePrompt"
        property int review
        onClosed: App.navigation.cancel(review)
        title: "Restore " + library.chosenName + "?"
        subtitle: "Replace Profile " + (library.slot + 1) + " on " + library.destinationLabel
                  + " (" + library.destination + "). A recovery copy will be saved before writing. "
                  + "The controller may retain these changes after a restart."
                  + (library.chosenWarnings ? "\n\n" + library.chosenWarnings : "")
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
        title: "Remove " + library.chosenName + " from the library?"
        standardButtons: Kirigami.Dialog.Cancel
        customFooterActions: Kirigami.Action {
            text: "Remove"
            onTriggered: { App.library.remove(library.chosenId); removePrompt.close() }
        }
    }
}
