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
    required property Gpa6Controller controller
    readonly property bool restoring: controller.restoreInfo !== ""
    spacing: Kirigami.Units.largeSpacing

    Dialogs.FileDialog {
        id: file
        property int revision
        property bool restore
        function choose(forRestore: bool) {
            revision = root.controller.revision
            restore = forRestore
            open()
        }
        title: restore ? "Open a GPA6 backup" : "Back up the active profile to a new file"
        nameFilters: ["GPA6 backups (*.json)"]
        defaultSuffix: "json"
        fileMode: restore ? Dialogs.FileDialog.OpenFile : Dialogs.FileDialog.SaveFile
        onAccepted: root.controller.chooseFile(revision, selectedFile, restore)
    }

    Flow {
        Layout.fillWidth: true
        spacing: Kirigami.Units.smallSpacing
        visible: !root.restoring
        enabled: root.controller.connected && root.controller.canReload
        Controls.Button {
            objectName: "gpa6Backup"
            enabled: !root.controller.reloadRequired
            text: "Back up from pad…"
            icon.name: "document-save-as"
            onClicked: file.choose(false)
        }
        Controls.Button {
            objectName: "gpa6Restore"
            text: "Restore…"
            enabled: root.controller.editable && !root.controller.reloadRequired && !root.controller.dirty
            icon.name: "document-open"
            onClicked: file.choose(true)
        }
    }

    ColumnLayout {
        Layout.fillWidth: true
        visible: root.restoring
        enabled: !root.controller.busy
        Controls.Label {
            Layout.fillWidth: true
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            text: root.controller.restoreInfo + "\nRestore to profile " + root.controller.slot
                + " and replace the controller-wide settings? "
                + "A recovery copy will be saved first. Restore can persist without an explicit Save."
        }
        RowLayout {
            Controls.Button {
                objectName: "gpa6CancelRestore"
                text: "Cancel"
                onClicked: root.controller.cancelRestore()
            }
            Controls.Button {
                id: restoreButton
                objectName: "gpa6ConfirmRestore"
                property int review
                function reviewPreview(revision: int) {
                    if (visible && root.restoring && root.controller.revision === revision)
                        review = App.navigation.reviewGpa6Restore(root.controller, revision)
                }
                function updateReview() {
                    // Finish notifying the draft coordinator before capturing
                    // the preview. Returning to this page can start visible.
                    if (visible && root.restoring)
                        Qt.callLater(restoreButton.reviewPreview, root.controller.revision)
                    else
                        App.navigation.cancel(review)
                }
                Component.onCompleted: updateReview()
                onVisibleChanged: updateReview()
                text: "Restore profile and settings"
                enabled: review > 0 && review === App.navigation.validReview
                onClicked: App.navigation.proceed(review)
            }
        }
    }
}
