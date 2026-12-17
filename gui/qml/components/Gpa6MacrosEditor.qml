// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import OpenFlydigi

ColumnLayout {
    id: root
    required property Gpa6MacrosModel editor
    required property Gpa6Controller controller
    readonly property var rows: editor.macroRows
    readonly property bool available: enabled && visible && controller.editable
    readonly property bool canSelect: available && !editor.draftDirty
    spacing: Kirigami.Units.largeSpacing

    // Dialogs live on the window overlay, outside the page's enabled subtree.
    onAvailableChanged: if (!available) {
        editDialog.close()
        deleteDialog.close()
    }

    Kirigami.InlineMessage {
        objectName: "gpa6MacroError"
        Layout.fillWidth: true
        visible: text !== "" && !editDialog.visible
        text: root.editor.error || root.editor.readIssue
        type: Kirigami.MessageType.Error
    }

    FormCard.FormCard {
        FormCard.AbstractFormDelegate {
            background: null
            focusPolicy: Qt.NoFocus
            contentItem: ColumnLayout {
                spacing: Kirigami.Units.largeSpacing
                RowLayout {
                    Controls.Label { text: "Layer" }
                    Controls.ComboBox {
                        id: layer
                        objectName: "gpa6MacroLayer"
                        Layout.fillWidth: true
                        Accessible.name: "Layer"
                        enabled: root.canSelect
                        wheelEnabled: false
                        model: root.editor.layerNames
                        Binding on currentIndex { value: root.editor.layer; restoreMode: Binding.RestoreNone }
                        onActivated: (index) => root.editor.layer = index
                    }
                    Controls.Label {
                        visible: root.editor.layerExists
                        text: root.rows.length + " of 10 macros"
                        color: Kirigami.Theme.disabledTextColor
                    }
                }
                GridLayout {
                    Layout.fillWidth: true
                    visible: recorder.running || (root.editor.layerExists && !root.editor.draftDirty && root.rows.length < 10)
                    columns: width < Kirigami.Units.gridUnit * 24 ? 1 : 2
                    columnSpacing: Kirigami.Units.largeSpacing
                    RowLayout {
                        Controls.Button {
                            objectName: "gpa6MacroCreate"
                            text: "New macro…"
                            icon.name: "list-add"
                            focusPolicy: Qt.TabFocus
                            enabled: root.available && root.editor.canAdd && !newIdInput.invalid
                            onClicked: {
                                if (newIdInput.commitEdit() && root.editor.beginCreate(root.editor.newId))
                                    editDialog.open()
                            }
                        }
                        Gpa6LiveControls {
                            id: recorder
                            controller: root.controller
                            action: "record"
                            onRecordingClosed: {
                                if (root.available && root.editor.newDraft)
                                    editDialog.open()
                            }
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        Controls.Label {
                            text: "New macro ID"
                            Layout.fillWidth: true
                            horizontalAlignment: Text.AlignRight
                        }
                        EditorSpinBox {
                            id: newIdInput
                            objectName: "gpa6MacroNewId"
                            Accessible.name: "New macro ID"
                            from: 0
                            to: 255
                            Binding on value { value: root.editor.newId; restoreMode: Binding.RestoreNone }
                            enabled: root.available && root.editor.canAdd
                            onValueModified: root.editor.newId = value
                        }
                    }
                }
            }
        }
        FormCard.FormButtonDelegate {
            objectName: "gpa6MacroCreateLayer"
            visible: !root.editor.layerExists
            enabled: root.canSelect && !root.editor.readIssue
            text: "Create this Shift layer"
            icon.name: "list-add"
            onClicked: root.editor.createLayer()
        }
    }

    FormCard.FormCard {
        visible: root.editor.layerExists && root.rows.length > 0
        Repeater {
            objectName: "gpa6MacroRows"
            // Keep delegates alive when editing a name or selecting a row.
            model: root.rows.length
            delegate: FormCard.AbstractFormDelegate {
                id: row
                required property int index
                // A retiring delegate can outlive its entry by one binding update.
                readonly property var entry: root.rows[index] ?? ({ name: "", macroId: -1, summary: "",
                                                                    pending: false, editable: false, warning: "" })
                objectName: "gpa6MacroEdit_" + index
                enabled: root.available && (root.canSelect || entry.pending)
                Accessible.name: (entry.pending ? "Resume draft " : "Edit macro ") + entry.macroId + " " + entry.name
                Accessible.description: entry.summary + " " + entry.warning
                function openMacro() {
                    root.editor.current = index
                    if (root.editor.current === index)
                        editDialog.open()
                }
                onClicked: openMacro()
                contentItem: RowLayout {
                    spacing: Kirigami.Units.largeSpacing
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: Kirigami.Units.smallSpacing
                        Controls.Label {
                            Layout.fillWidth: true
                            Layout.preferredWidth: 0
                            textFormat: Text.PlainText
                            elide: Text.ElideRight
                            font.bold: true
                            text: row.entry.name
                        }
                        Controls.Label {
                            Layout.fillWidth: true
                            Layout.preferredWidth: 0
                            wrapMode: Text.Wrap
                            color: Kirigami.Theme.disabledTextColor
                            text: "ID " + row.entry.macroId + " · " + row.entry.summary
                        }
                        Controls.Label {
                            Layout.fillWidth: true
                            visible: row.entry.warning !== ""
                            text: "Playback warning"
                            color: Kirigami.Theme.neutralTextColor
                            HoverHandler { id: warningHover }
                            Controls.ToolTip.visible: warningHover.hovered
                            Controls.ToolTip.text: row.entry.warning
                        }
                    }
                    Controls.Button {
                        text: row.entry.pending ? "Resume draft…" : "Edit…"
                        icon.name: "document-edit"
                        onClicked: row.openMacro()
                    }
                    Controls.ToolButton {
                        objectName: "gpa6MacroCopy_" + row.index
                        visible: !root.editor.draftDirty
                        enabled: root.editor.canAdd && row.entry.editable && !newIdInput.invalid
                        focusPolicy: Qt.TabFocus
                        icon.name: "edit-copy"
                        text: "Copy to ID " + root.editor.newId
                        display: Controls.AbstractButton.IconOnly
                        Controls.ToolTip.visible: hovered || visualFocus
                        Controls.ToolTip.text: text
                        onClicked: {
                            if (!newIdInput.commitEdit())
                                return
                            root.editor.current = row.index
                            root.editor.duplicate(root.editor.newId)
                        }
                    }
                    Controls.ToolButton {
                        objectName: "gpa6MacroDelete_" + row.index
                        visible: !root.editor.draftDirty
                        icon.name: "edit-delete"
                        text: "Delete macro…"
                        display: Controls.AbstractButton.IconOnly
                        Controls.ToolTip.visible: hovered || visualFocus
                        Controls.ToolTip.text: text
                        onClicked: {
                            root.editor.current = row.index
                            deleteDialog.review()
                        }
                    }
                }
            }
        }
    }

    Kirigami.PlaceholderMessage {
        objectName: "gpa6MacrosEmpty"
        Layout.fillWidth: true
        Layout.maximumWidth: Kirigami.Units.gridUnit * 24
        Layout.alignment: Qt.AlignHCenter
        Layout.topMargin: Kirigami.Units.gridUnit * 2
        visible: root.editor.layerExists && !root.editor.readIssue && !root.rows.length
        icon.name: "input-gaming"
        text: "No macros in this layer"
        explanation: "Build a sequence step by step or record it on your controller. Then assign it on Buttons, Sticks or Triggers."
    }

    Controls.Label {
        Layout.fillWidth: true
        Layout.maximumWidth: Kirigami.Units.gridUnit * 30
        Layout.alignment: Qt.AlignHCenter
        visible: root.rows.length > 0
        wrapMode: Text.WordWrap
        color: Kirigami.Theme.disabledTextColor
        text: root.editor.draftDirty
            ? "Resume the draft to update or discard it before saving the profile."
            : "Assign macros on Buttons, Sticks or Triggers in this layer. Save profile sends your changes to the controller."
    }

    Gpa6MacroDialog {
        id: editDialog
        parent: Controls.Overlay.overlay
        editor: root.editor
        available: root.available
    }

    Kirigami.PromptDialog {
        id: deleteDialog
        parent: Controls.Overlay.overlay
        objectName: "gpa6MacroDeleteDialog"
        property int macroId: -1
        property int layerIndex: -1
        property int revision: -1
        property string selectedName
        onAboutToHide: revision = -1
        function review() {
            macroId = root.editor.macroId
            layerIndex = root.editor.layer
            revision = root.controller.revision
            title = "Delete macro " + macroId + " from " + layer.currentText + "?"
            selectedName = root.editor.name
            open()
        }
        Controls.Label {
            Layout.fillWidth: true
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            text: (deleteDialog.selectedName ? "Deleting “" + deleteDialog.selectedName + "”" : "Deleting this macro")
                + " also removes its button, stick and trigger bindings in this layer. Other layers stay unchanged."
        }
        standardButtons: Kirigami.Dialog.Cancel
        customFooterActions: Kirigami.Action {
            objectName: "gpa6MacroConfirmDelete"
            text: "Delete macro"
            icon.name: "edit-delete"
            enabled: deleteDialog.visible && root.canSelect && deleteDialog.revision === root.controller.revision
                     && deleteDialog.macroId === root.editor.macroId && deleteDialog.layerIndex === root.editor.layer
            onTriggered: {
                root.editor.remove()
                deleteDialog.close()
            }
        }
    }
}
