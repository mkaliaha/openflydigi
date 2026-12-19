// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
//
// SPDX-License-Identifier: GPL-3.0-or-later

// Controller access, feature prerequisites and the optional game daemon.
//
// The game daemon needs the host process list. Service actions use the
// host's systemd user manager, which must be reachable from the GUI.
// Offer privileged rule changes only when the checklist recommends them.

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import org.kde.kirigami as Kirigami
import OpenFlydigi

Kirigami.ScrollablePage {
    id: page
    objectName: "setupPage"
    title: "Setup"

    actions: [
        Kirigami.Action {
            objectName: "recheckAction"
            text: "Check again"
            icon.name: "view-refresh"
            enabled: !App.setup.busy
            onTriggered: App.setup.refresh()
        }
    ]

    // The first reading is taken when the page is first built rather than at
    // startup: it runs subprocesses, and nothing needs the answer until
    // somebody opens this page.
    Component.onCompleted: App.setup.refresh()

    Kirigami.PromptDialog {
        id: removeRulesDialog
        objectName: "removeRulesDialog"
        title: "Remove local device rules?"
        preferredWidth: Kirigami.Units.gridUnit * 28
        subtitle: "This deletes " + App.setup.removableRulesPath + " for all users.\n\n"
                  + "Other OpenFlydigi installations may lose device access. Packaged rules stay in place."
        standardButtons: Kirigami.Dialog.Cancel
        customFooterActions: Kirigami.Action {
            objectName: "confirmRemoveRules"
            text: "Remove local rules"
            icon.name: "edit-delete"
            enabled: !App.setup.busy && App.setup.removableRulesPath !== ""
            onTriggered: {
                removeRulesDialog.close()
                App.setup.removeRules()
            }
        }
    }

    ColumnLayout {
        spacing: Kirigami.Units.largeSpacing

        Kirigami.InlineMessage {
            objectName: "setupSummary"
            Layout.fillWidth: true
            visible: App.setup.loaded && App.setup.checks.count === 0
            type: Kirigami.MessageType.Warning
            text: "Setup checks are unavailable. Choose Check again to retry."
        }

        Kirigami.Separator { Layout.fillWidth: true }

        Repeater {
            objectName: "checkList"
            model: App.setup.checks

            delegate: RowLayout {
                id: checkRow

                required property int index
                required property string checkId
                required property string label
                required property string checkState
                required property string detail
                required property string fix

                objectName: "check_" + checkRow.checkId
                Layout.fillWidth: true
                spacing: Kirigami.Units.largeSpacing

                Kirigami.Icon {
                    source: {
                        if (checkRow.checkState === "ok") return "dialog-ok";
                        if (checkRow.checkState === "fail") return "dialog-error";
                        return "dialog-information";
                    }
                    implicitWidth: Kirigami.Units.iconSizes.small
                    implicitHeight: Kirigami.Units.iconSizes.small
                }

                ColumnLayout {
                    spacing: 0
                    Layout.fillWidth: true

                    Controls.Label {
                        text: checkRow.label
                        elide: Text.ElideRight
                        Layout.fillWidth: true
                    }

                    Controls.Label {
                        text: checkRow.detail + (checkRow.fix === "install-rules"
                              ? " Install or refresh the udev rules."
                              : checkRow.fix === "use-packaged-rules" ? " See Device access below." : "")
                        font: Kirigami.Theme.smallFont
                        color: Kirigami.Theme.disabledTextColor
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                }
            }
        }

        Kirigami.FormLayout {
            Layout.fillWidth: true

            Kirigami.Separator {
                Kirigami.FormData.isSection: true
                Kirigami.FormData.label: "Host helper"
            }

            Controls.Label {
                objectName: "daemonExplanation"
                text: "The host helper manages DualSense relays. Game detection watches for "
                      + "Apex 5 games and Apex 6 xHaptics mixes with Auto enabled."
                wrapMode: Text.WordWrap
                color: Kirigami.Theme.disabledTextColor
                font: Kirigami.Theme.smallFont
                Layout.maximumWidth: Kirigami.Units.gridUnit * 24
            }

            Controls.Button {
                objectName: "installUnitButton"
                Kirigami.FormData.label: "Service:"
                text: App.setup.unitPresent ? "Reinstall" : "Install"
                icon.name: "install"
                visible: App.setup.manageHelper
                enabled: !App.setup.busy
                onClicked: App.setup.installUnit()
            }

            Controls.Button {
                objectName: "removeUnitButton"
                text: "Remove helper"
                icon.name: "list-remove"
                visible: App.setup.unitPresent && App.setup.manageHelper
                enabled: !App.setup.busy
                onClicked: App.setup.removeUnit()
            }

            Controls.Switch {
                objectName: "runningSwitch"
                Kirigami.FormData.label: "Game detection:"
                checked: App.setup.running
                enabled: !App.setup.busy && App.setup.unitInstalled
                onToggled: App.setup.setRunning(checked)
            }

            Controls.Switch {
                objectName: "startAtLoginSwitch"
                Kirigami.FormData.label: "Detect games at login:"
                checked: App.setup.startAtLogin
                enabled: !App.setup.busy && App.setup.unitInstalled
                // Separate from "running now" on purpose: turning this on does
                // not start it, and starting it does not sign you up for every
                // login afterwards. systemd keeps the two apart and so does this.
                onToggled: App.setup.setStartAtLogin(checked)
            }

            Controls.Switch {
                objectName: "startOnLaunchSwitch"
                Kirigami.FormData.label: "Detect games at app launch:"
                checked: App.setup.startOnLaunch
                enabled: !App.setup.busy && (App.setup.unitInstalled || checked)
                onToggled: App.setup.startOnLaunch = checked
            }

            Kirigami.Separator {
                Kirigami.FormData.isSection: true
                Kirigami.FormData.label: "Desktop"
            }

            Controls.Button {
                text: "Releases and changelog"
                icon.name: "internet-services"
                onClicked: Qt.openUrlExternally("https://github.com/mkaliaha/openflydigi/releases")
            }

            Controls.Switch {
                objectName: "keepInTraySwitch"
                text: "Keep OpenFlydigi in the system tray"
                checked: App.setup.keepInTray
                onToggled: App.setup.keepInTray = checked
            }

            Controls.Label {
                text: "Without the tray, closing the window stops game detection and all DualSense sessions."
                wrapMode: Text.WordWrap
                color: Kirigami.Theme.disabledTextColor
                font: Kirigami.Theme.smallFont
                Layout.maximumWidth: Kirigami.Units.gridUnit * 24
            }

            RowLayout {
                visible: !App.setup.packaged
                Kirigami.FormData.label: "Menu entry:"
                spacing: Kirigami.Units.smallSpacing

                Controls.Button {
                    objectName: "installDesktopButton"
                    text: App.setup.desktopInstalled ? "Reinstall" : "Add"
                    icon.name: "list-add"
                    enabled: !App.setup.busy
                    onClicked: App.setup.installDesktop()
                }

                Controls.Button {
                    objectName: "removeDesktopButton"
                    text: "Remove"
                    icon.name: "list-remove"
                    enabled: !App.setup.busy
                    visible: App.setup.desktopInstalled
                    onClicked: App.setup.removeDesktop()
                }
            }

            Controls.Label {
                objectName: "desktopCommand"
                Kirigami.FormData.label: "Runs:"
                text: App.setup.desktopCommand
                font: Kirigami.Theme.smallFont
                color: Kirigami.Theme.disabledTextColor
                wrapMode: Text.WrapAnywhere
                Layout.maximumWidth: Kirigami.Units.gridUnit * 24
            }

            Kirigami.Separator {
                Kirigami.FormData.isSection: true
                Kirigami.FormData.label: "Device access"
            }

            Controls.Button {
                objectName: "installRulesButton"
                Kirigami.FormData.label: "udev rules:"
                text: "Install (asks for your password)"
                icon.name: "security-high"
                enabled: !App.setup.busy
                visible: App.setup.rulesNeeded
                onClicked: App.setup.installRules()
            }

            Controls.Button {
                objectName: "removeRulesButton"
                Kirigami.FormData.label: App.setup.rulesNeeded ? "" : "udev rules:"
                text: "Remove local rules…"
                icon.name: "edit-delete"
                enabled: !App.setup.busy
                visible: App.setup.removableRulesPath !== ""
                onClicked: removeRulesDialog.open()
            }

            Controls.Button {
                objectName: "usePackagedRulesButton"
                Kirigami.FormData.label: "udev rules:"
                text: "Use packaged rules"
                icon.name: "security-high"
                enabled: !App.setup.busy
                visible: App.setup.canUsePackagedRules
                onClicked: App.setup.usePackagedRules()
            }

            Controls.Label {
                text: "After authentication, Setup will back up the local copy in /etc/udev/rules.d/ "
                      + "and reload the rules supplied by your package."
                visible: App.setup.canUsePackagedRules
                wrapMode: Text.Wrap
                Layout.maximumWidth: Kirigami.Units.gridUnit * 24
            }

            Controls.Label {
                objectName: "rulesNotNeeded"
                Kirigami.FormData.label: App.setup.rulesNeeded ? "" : "udev rules:"
                text: App.setup.rulesMessage || "Installed."
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                Layout.maximumWidth: Kirigami.Units.gridUnit * 24
                color: Kirigami.Theme.disabledTextColor
                visible: App.setup.rulesMessage !== "" || (!App.setup.rulesNeeded
                         && App.setup.rulesInstalled && App.setup.removableRulesPath === "")
            }
        }

        Controls.BusyIndicator {
            objectName: "setupBusy"
            running: App.setup.busy
            visible: App.setup.busy
            Layout.alignment: Qt.AlignHCenter
        }

        Item { Layout.fillHeight: true }
    }
}
