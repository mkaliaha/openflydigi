// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Dialogs as Dialogs
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import OpenFlydigi

ColumnLayout {
    id: root
    required property Gpa6Controller controller
    readonly property bool preview: controller.restoreInfo !== ""
    spacing: 0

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

    FormCard.FormHeader {
        visible: !root.controller.restoring || root.preview
        title: root.preview ? "Review restore" : "Backups"
    }

    FormCard.FormCard {
        visible: !root.controller.restoring
        enabled: root.controller.connected && root.controller.canReload
        FormCard.FormButtonDelegate {
            objectName: "gpa6Backup"
            enabled: !root.controller.reloadRequired
            text: "Back up from pad…"
            description: "Save the active profile and controller-wide settings to a file."
            icon.name: "document-save-as"
            onClicked: file.choose(false)
        }

        FormCard.FormDelegateSeparator {}

        FormCard.FormButtonDelegate {
            objectName: "gpa6Restore"
            text: "Restore…"
            description: "Replace the active profile and controller-wide settings from a backup."
            enabled: root.controller.editable && !root.controller.reloadRequired && !root.controller.dirty
            icon.name: "document-open"
            onClicked: file.choose(true)
        }
    }

    ProfileLibraryCard {
        Layout.fillWidth: true
        Layout.topMargin: Kirigami.Units.largeSpacing
        visible: !root.controller.restoring
        enabled: !root.controller.busy
    }

    FormCard.FormCard {
        visible: root.preview
        enabled: !root.controller.busy
        FormCard.AbstractFormDelegate {
            background: null
            focusPolicy: Qt.NoFocus
            contentItem: Controls.Label {
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                text: root.controller.restoreInfo
            }
        }
        FormCard.FormDelegateSeparator {}
        FormCard.FormTextDelegate {
            text: "Restore to Profile " + root.controller.slot + "?"
            description: "This replaces the profile and controller-wide settings. A recovery copy will be saved first. "
                + "Restore can persist without an explicit Save."
        }
        Flow {
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.largeSpacing
            spacing: Kirigami.Units.smallSpacing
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
                    if (visible && root.preview && root.controller.revision === revision)
                        review = App.navigation.reviewGpa6Restore(root.controller, revision)
                }
                function updateReview() {
                    // Finish notifying the draft coordinator before capturing
                    // the preview. Returning to this page can start visible.
                    if (visible && root.preview)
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
