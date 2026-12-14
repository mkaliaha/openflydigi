// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Dialogs as Dialogs
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import OpenFlydigi

ColumnLayout {
    id: root
    required property Vader5Model pad
    required property Gpa6Controller controller
    readonly property bool restoring: pad.restoreInfo !== ""
    spacing: Kirigami.Units.largeSpacing

    Dialogs.FileDialog {
        id: file
        property int revision
        property bool restore
        function choose(forRestore: bool) {
            revision = root.pad.revision
            restore = forRestore
            open()
        }
        title: restore ? "Open a Vader 5 Pro backup" : "Back up the active profile to a new file"
        nameFilters: ["Vader 5 Pro backups (*.json)"]
        defaultSuffix: "json"
        fileMode: restore ? Dialogs.FileDialog.OpenFile : Dialogs.FileDialog.SaveFile
        onAccepted: root.pad.chooseFile(revision, selectedFile, restore)
    }

    Flow {
        Layout.fillWidth: true
        spacing: Kirigami.Units.smallSpacing
        visible: !root.restoring
        enabled: root.pad.canReload
        Controls.Button {
            objectName: "vaderBackup"
            enabled: !root.pad.reloadRequired
            text: "Back up from pad…"
            icon.name: "document-save-as"
            onClicked: file.choose(false)
        }
        Controls.Button {
            objectName: "vaderRestore"
            text: "Restore…"
            enabled: root.pad.editable && !root.pad.dirty
            icon.name: "document-open"
            onClicked: file.choose(true)
        }
    }

    ColumnLayout {
        Layout.fillWidth: true
        visible: root.restoring
        enabled: !root.pad.busy
        Controls.Label {
            Layout.fillWidth: true
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            text: root.pad.restoreInfo + "\nRestore to profile " + root.pad.slot
                + (root.pad.restoreProfileOnly ? " and keep the current controller settings? "
                                              : " and replace the controller-wide settings? ")
                + "A recovery copy will be saved first. Restore can persist without an explicit Save."
        }
        RowLayout {
            Controls.Button {
                objectName: "vaderCancelRestore"
                text: "Cancel"
                onClicked: root.pad.cancelRestore()
            }
            Controls.Button {
                id: restoreButton
                objectName: "vaderConfirmRestore"
                property int review
                function reviewPreview(revision: int) {
                    if (visible && root.restoring && root.pad.revision === revision)
                        review = App.navigation.reviewNativeRestore(root.controller, revision)
                }
                function updateReview() {
                    // Finish notifying the draft coordinator before capturing
                    // the preview. Returning to this page can start visible.
                    if (visible && root.restoring)
                        Qt.callLater(restoreButton.reviewPreview, root.pad.revision)
                    else
                        App.navigation.cancel(review)
                }
                Component.onCompleted: updateReview()
                onVisibleChanged: updateReview()
                text: root.pad.restoreProfileOnly ? "Restore profile" : "Restore profile and settings"
                enabled: review > 0 && review === App.navigation.validReview
                onClicked: App.navigation.proceed(review)
            }
        }
    }
}
