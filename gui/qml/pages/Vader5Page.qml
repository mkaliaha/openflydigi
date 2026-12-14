// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Dialogs as Dialogs
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import Apex5
import "../components"

Kirigami.ScrollablePage {
    id: root
    required property string sectionId
    required property string label
    required property Vader5Model pad
    objectName: "vader" + label + "Page"
    title: label
    readonly property bool restoring: pad.restoreInfo !== ""
    readonly property bool ready: pad.canReload
    readonly property bool isLighting: sectionId === "lighting"
    readonly property bool isController: sectionId === "controller"
    readonly property bool pending: isLighting ? pad.lightingDirty : pad.profileDirty
    readonly property bool unfinishedMacro: !isLighting && pad.macros.draftDirty
    readonly property bool repairing: !isLighting && pad.mappingIssue !== ""
    readonly property EditorSpinBox numberInput: Window.window?.activeFocusItem?.parent as EditorSpinBox
    readonly property bool typingProfile: sectionId !== "macros" && numberInput?.pending === true
    readonly property bool canWrite: pad.editable && !unfinishedMacro && !repairing && !numberInput?.invalid
    // A background read can replace the entire profile while a combo or
    // slider has the grab. Cancel gestures before publishing the new data.
    property bool replacing: false
    Connections {
        target: root.pad
        function onProfileReplacing() {
            const focus = editorLoader.activeFocus ? root.Window.window.activeFocusItem : null
            // Disabling the loader can submit the focused spin box before
            // its own enabled state changes. Cancel while it still has focus.
            if (focus)
                root.numberInput?.cancelEdit()
            root.replacing = true
            // A closing popup can still accept Enter during its exit transition.
            if (focus)
                focus.focus = false
        }
        function onChanged() { root.replacing = false }
    }
    readonly property string editError: {
        switch (sectionId) {
        case "buttons": return pad.buttons.error
        case "sticks": return pad.sticks.error || pad.mouse.error
        case "triggers": return pad.triggers.error
        case "macros": return pad.macros.error
        case "gyro": return pad.gyro.error || pad.tilt.error
        default: return ""
        }
    }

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

    Kirigami.PromptDialog {
        id: confirm
        property int revision
        property string action
        property int review
        onClosed: App.navigation.cancel(review)
        function request(operation: string) {
            if (operation === "reload") {
                review = App.navigation.requestVaderReload()
                if (!review)
                    return
            }
            // Keep focus until clicked, so a rejected edit cannot open a
            // confirmation for the previous value.
            if (operation !== "reload" && (root.numberInput?.commitEdit() === false || !root.canWrite
                                           || (operation === "apply" && !root.pending)))
                return
            revision = root.pad.revision
            action = operation
            open()
        }
        title: action === "reload" ? "Discard edits and reload?"
             : action === "save" ? "Queue a save for profile " + root.pad.slot + "?"
             : root.isLighting ? "Apply lighting to profile " + root.pad.slot + "?"
             : "Apply to profile " + root.pad.slot + "?"
        subtitle: action === "reload" ? App.navigation.warning
            : App.devices.pad + "\nThe app will create a recovery backup first. "
              + (root.isLighting && root.pad.profileDirty ? "Other edits will stay in the profile editor. "
                 : !root.isLighting && root.pad.lightingDirty ? "Lighting edits will stay in the lighting editor. " : "")
              + (action === "save"
                 ? "Save includes controller settings and the entire active profile, including any earlier unsaved changes."
                 : "The controller may keep these settings even without Save. Switching profiles can make them permanent.")
        standardButtons: Kirigami.Dialog.Cancel
        customFooterActions: Kirigami.Action {
            objectName: "vaderConfirmWrite"
            enabled: confirm.action === "reload"
                ? confirm.review > 0 && confirm.review === App.navigation.validReview
                : root.canWrite && confirm.revision === root.pad.revision
            text: confirm.action === "reload" ? "Discard and reload" : confirm.action === "save" ? "Queue save" : "Apply"
            onTriggered: {
                if (confirm.action === "reload")
                    App.navigation.proceed(confirm.review)
                else if (root.isLighting)
                    root.pad.writeLighting(confirm.revision, confirm.action === "save")
                else
                    root.pad.writeProfile(confirm.revision, confirm.action === "save")
                confirm.close()
            }
        }
    }

    footer: Controls.ToolBar {
        visible: root.pad.loaded && !root.restoring && root.sectionId !== "device"
        position: Controls.ToolBar.Footer
        contentItem: ColumnLayout {
            spacing: Kirigami.Units.smallSpacing
            Controls.Label {
                objectName: "vaderFooterMessage"
                Layout.fillWidth: true
                Layout.preferredWidth: 0
                wrapMode: Text.Wrap
                textFormat: Text.PlainText
                maximumLineCount: 3
                elide: Text.ElideRight
                text: root.editError || root.pad.message || (root.repairing ? root.pad.mappingIssue : "")
                visible: text !== "" && !root.pad.busy && root.flickable
                         && root.flickable.contentY > root.flickable.originY
                HoverHandler { id: details }
                Controls.ToolTip.visible: details.hovered && truncated
                Controls.ToolTip.text: text
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: Kirigami.Units.largeSpacing
                Controls.Label {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 0
                    elide: Text.ElideRight
                    text: root.pad.busy ? "Working…" : root.pad.verifyRequired ? "Check controller"
                        : root.pad.reloadRequired ? "Reload required"
                        : root.repairing ? "Finish repairing the profile"
                        : root.unfinishedMacro ? "Update or discard the macro draft"
                        : "Profile " + root.pad.slot + (root.pending ? " · Unapplied changes" : "")
                }
                Controls.Button {
                    objectName: "vaderApply"
                    focusPolicy: Qt.TabFocus
                    text: "Apply…"
                    icon.name: "dialog-ok-apply"
                    enabled: root.canWrite && (root.pending || root.typingProfile)
                    onClicked: confirm.request("apply")
                }
                Controls.Button {
                    objectName: "vaderSave"
                    focusPolicy: Qt.TabFocus
                    text: root.pending ? "Apply and save…" : "Save…"
                    icon.name: "document-save"
                    enabled: root.canWrite
                    onClicked: confirm.request("save")
                }
            }
        }
    }

    ColumnLayout {
        spacing: Kirigami.Units.largeSpacing
        Kirigami.InlineMessage {
            Layout.fillWidth: true
            visible: root.isController || root.sectionId === "device" || !root.pad.loaded
            type: Kirigami.MessageType.Warning
            text: "Experimental GPA6 support for firmware 7.2.2.8. Tested in emulation only. "
                + "Back up before editing. Apply can persist and a matching read-back does not guarantee playback."
        }
        Repeater {
            model: root.isController || !root.pad.loaded ? App.devices : null
            Controls.Label {
                required property int index
                required property bool mock
                required property int battery
                required property int batterySteps
                required property bool charging
                required property string selector
                Layout.fillWidth: true
                visible: index === App.devices.currentIndex
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                text: !root.pad.available ? "Select a single compatible controller on Devices."
                    : (mock ? "Simulated · " : "") + selector
                      + (charging ? " · Charging" : battery >= 0 ? " · Battery " + battery + "/" + batterySteps : "")
                      + (root.pad.slot > 0 ? " · Active profile " + root.pad.slot : "")
            }
        }
        Kirigami.InlineMessage {
            Layout.fillWidth: true
            visible: root.repairing && !root.pad.reloadRequired && root.sectionId !== "device"
            type: Kirigami.MessageType.Warning
            text: root.pad.mappingIssue
        }
        Kirigami.InlineMessage {
            Layout.fillWidth: true
            visible: root.pad.reloadRequired
            type: Kirigami.MessageType.Warning
            text: root.pad.verifyRequired
                ? "Check again with the original profile active. Editing resumes when the profile and controller settings match."
                : "The active profile is unconfirmed. The editor shows the previous data and any local edits. "
                  + "Reload from the controller before continuing."
        }
        Flow {
            Layout.fillWidth: true
            spacing: Kirigami.Units.smallSpacing
            visible: !root.restoring && (root.isController || !root.pad.loaded || root.pad.reloadRequired)
            enabled: root.ready
            Controls.Button {
                objectName: "vaderRead"
                text: root.pad.verifyRequired ? "Check again" : root.pad.loaded ? "Reload" : "Read active profile"
                icon.name: "view-refresh"
                onClicked: {
                    if (root.pad.verifyRequired)
                        root.pad.refreshOnConnect()
                    else
                        confirm.request("reload")
                }
            }
            Controls.Button {
                objectName: "vaderDiscardAndReload"
                visible: root.pad.verifyRequired && root.pad.dirty
                text: "Discard and reload…"
                onClicked: confirm.request("reload")
            }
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
        Controls.Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            visible: text !== ""
            text: root.pad.busy ? "Working…" : root.pad.message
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
                        if (visible && root.pad.revision === revision)
                            review = App.navigation.prepare("vader-restore")
                    }
                    onVisibleChanged: {
                        // Let the same preview notification reach the draft
                        // coordinator before capturing its revision.
                        if (visible)
                            Qt.callLater(restoreButton.reviewPreview, root.pad.revision)
                        else
                            App.navigation.cancel(review)
                    }
                    text: root.pad.restoreProfileOnly ? "Restore profile" : "Restore profile and settings"
                    enabled: review > 0 && review === App.navigation.validReview
                    onClicked: App.navigation.proceed(review)
                }
            }
        }
        Loader {
            Layout.fillWidth: true
            enabled: !root.replacing && !root.numberInput?.invalid
            active: root.pad.loaded && !root.restoring && (root.sectionId === "macros" || root.sectionId === "vibration")
            sourceComponent: VaderLiveControls {
                pad: root.pad
                action: root.sectionId === "macros" ? "record" : "vibration"
            }
        }
        Loader {
            id: editorLoader
            Layout.fillWidth: true
            enabled: root.pad.editable && !root.replacing
            active: root.pad.loaded && !root.restoring
            sourceComponent: NativeFeature { sectionId: root.sectionId }
        }
    }
}
