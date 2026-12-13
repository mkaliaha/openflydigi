// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
//
// SPDX-License-Identifier: GPL-3.0-or-later

// The application shell: a persistent sidebar of sections with the device
// status at the top of it, and failures as an inline message over the page
// rather than a status bar.
//
// No i18n() on our own strings. Kirigami apps get it from a KLocalizedContext
// installed on the engine from C++, which a PySide6 app has no equivalent for,
// so gui/i18n.py installs a shim for Kirigami's own components. i18n() does
// resolve -- it just does not translate. Strings are plain until there is a
// translation story.

// The sidebar's actions are built from `sections` inside a Component, and
// reaching `root` from there is what this pragma is for -- without it the
// reference resolves at runtime and qmllint reports it as unqualified, which is
// a warning this project does not carry.
pragma ComponentBehavior: Bound

import QtQuick
import org.kde.kirigami as Kirigami
import Apex5

import "components"

Kirigami.ApplicationWindow {
    id: root
    objectName: "mainWindow"

    title: "OpenFlydigi"
    width: Kirigami.Units.gridUnit * 48
    height: Kirigami.Units.gridUnit * 38
    minimumWidth: Kirigami.Units.gridUnit * 30
    minimumHeight: Kirigami.Units.gridUnit * 24

    // `kinds` is which sort of device a section belongs to, or null for one
    // that belongs to the installation rather than to a device. The sidebar
    // shows the sections of whichever device the picker is on -- see
    // `sectionVisible` -- so choosing a dock does not leave Buttons and
    // Macros on offer for a pad nobody is looking at.
    //
    // Legacy pad capabilities come from identity.CAPABILITIES. The native
    // Apex 6 reports its screen capability directly.
    readonly property var sections: [
        // Every Flydigi device attached, and which pad and dock the rest of the
        // window is showing. First because it is the answer to "what am I
        // looking at", which is a question that did not exist while there
        // could only be one of everything.
        {name: "Devices", icon: "network-card", url: "pages/DevicesPage.qml",
         kinds: null},
        {name: "Controller", icon: "input-gaming", url: "pages/ControllerPage.qml",
         kinds: ["pad"]},
        // Next to Controller because the two are the same scope: what the pad
        // itself holds, as opposed to what one of its four profiles does.
        {name: "Device", icon: "preferences-system", url: "pages/DeviceSettingsPage.qml",
         kinds: ["pad"]},
        {name: "Buttons", icon: "input-keyboard", url: "pages/ButtonsPage.qml",
         kinds: ["pad"]},
        {name: "Macros", icon: "media-record", url: "pages/MacrosPage.qml",
         kinds: ["pad"]},
        {name: "Sticks", icon: "input-gamepad-symbolic", url: "pages/SticksPage.qml",
         kinds: ["pad"]},
        // Beside Sticks because that is what it drives, and the two are read
        // together: a gyro mapping lands on a stick that already has a curve.
        {name: "Gyro", icon: "gnumeric-object-arrow", url: "pages/GyroPage.qml",
         kinds: ["pad"]},
        {name: "Vibration", icon: "media-playback-start", url: "pages/VibrationPage.qml",
         kinds: ["pad"]},
        {name: "Triggers", icon: "input-gamepad", url: "pages/TriggersPage.qml",
         kinds: ["pad"], needs: "adaptive_triggers"},
        {name: "Lighting", icon: "color-management", url: "pages/LightingPage.qml",
         kinds: ["pad"]},
        {name: "Screen", icon: "video-display", url: "pages/ScreenPage.qml",
         kinds: ["pad"], needs: "screen"},
        // A pad section, not a global one: what it does is write a game's preset
        // into a controller and choose that game's route.
        {name: "Games", icon: "applications-games", url: "pages/GamesPage.qml",
         kinds: ["pad"], needs: "adaptive_triggers"},
        {name: "xHaptics", icon: "audio-volume-high", url: "pages/XHapticsPage.qml",
         kinds: ["pad"]},
        {name: "DualSense", icon: "input-gaming-symbolic", url: "pages/DualSensePage.qml",
         kinds: ["pad"]},
        // The charging dock's own pages. `kinds` is what keeps them and the pad's
        // apart: a sidebar offering Buttons and Macros while a dock is
        // selected would be offering to edit something that is not on screen.
        {name: "Dock", icon: "battery-full-charging", url: "pages/DockPage.qml",
         kinds: ["dock"]},
        // Neither device's: udev rules, the daemon's unit and the menu entry
        // belong to the installation.
        {name: "Setup", icon: "configure", url: "pages/SetupPage.qml",
         kinds: null}
    ]

    readonly property bool showing: visible && visibility !== Window.Minimized
    onShowingChanged: {
        if (!showing && App.vader5.liveAction)
            App.vader5.stopLive()
        App.setWindowVisible(showing)
    }

    readonly property string discardWarning: [
        App.profile.dirty || App.lighting.dirty || App.vader5.dirty
            ? "Unapplied profile edits, lighting changes and any macro draft will be discarded." : "",
        App.stagedChanges
            ? "Changes applied only in memory may be lost when the controller sleeps. Save them first to keep them." : ""
    ].filter(line => line.length > 0).join(" ")
    property int closeRevision: -1

    function finishNumberEdit() {
        const field = activeFocusItem?.parent as EditorSpinBox
        field?.finishBeforeDiscard()
    }

    onClosing: (event) => {
        if (App.screen.busy) {
            event.accepted = false
            root.showPassiveNotification("The screen upload is still running. Keep the app open until it finishes.")
        } else if (App.vader5.writing) {
            event.accepted = false
            root.showPassiveNotification("Wait for the Vader 5 Pro write to finish before quitting.")
        } else {
            finishNumberEdit()
            if (App.needsDiscard && closeRevision !== App.draftRevision) {
                event.accepted = false
                quitPrompt.request(false)
            }
        }
    }

    Kirigami.PromptDialog {
        id: quitPrompt
        objectName: "quitDiscardDialog"
        property bool tray
        property int revision
        function request(fromTray: bool) {
            tray = fromTray
            revision = App.draftRevision
            open()
        }
        title: tray ? "Stop everything and quit?" : "Quit with unsaved changes?"
        subtitle: root.discardWarning
        standardButtons: Kirigami.Dialog.Cancel
        customFooterActions: Kirigami.Action {
            objectName: "confirmQuitDiscard"
            text: quitPrompt.tray ? "Discard, stop and quit" : "Discard and quit"
            enabled: !App.vader5.busy && !App.profile.writing && !App.lighting.writing
                && !App.screen.busy && !App.vader5.writing && quitPrompt.revision === App.draftRevision
            onTriggered: {
                quitPrompt.close()
                if (quitPrompt.tray) {
                    App.trayQuitConfirmed(quitPrompt.revision)
                } else {
                    root.closeRevision = quitPrompt.revision
                    root.close()
                    root.closeRevision = -1
                }
            }
        }
    }

    property int currentSection: -1
    readonly property var nativeEditors: [
        "Controller", "Device", "Buttons", "Macros", "Sticks", "Gyro", "Vibration", "Triggers", "Lighting"
    ]

    function indexOfSection(name) {
        for (let i = 0; i < sections.length; ++i)
            if (sections[i].name === name)
                return i
        return -1
    }

    // Whether a section belongs to the device the picker is on. Sections are
    // hidden so each action keeps its index when switching device kinds.
    function sectionVisible(index) {
        const section = sections[index]
        const kinds = section.kinds
        if (kinds && kinds.indexOf(App.devices.currentKind) < 0)
            return false
        // A shared Triggers page can be replaced before the new profile
        // loads or the cached capability bindings update. Decide using the
        // selected row, even across a GPA6/legacy transition.
        if (section.name === "Triggers")
            return App.devices.currentVader5Gpa6 || App.devices.currentCode === "k6"
                   || App.devices.capabilities[section.needs] === true
        if (vader5Gpa6 && kinds)
            return nativeEditors.indexOf(section.name) >= 0
        if (section.name === "xHaptics")
            return selectedCode === "k6" && (capabilities.trigger_haptic === true
                   || capabilities.haptic_grip === true || App.xhaptics.running)
        if (section.name === "DualSense")
            return supportsDualSense
        if (App.profile.apex6 && section.name === "Screen")
            return App.screen.nativePanel
        if (App.profile.apex6 && kinds && kinds.indexOf("pad") >= 0)
            // Native Triggers uses scenes and response/zones through GPA6.
            return nativeEditors.indexOf(section.name) >= 0
        // `needs` is hardware, where `kinds` is which sort of device. A Vader
        // is a pad and gets the pad's pages, but it has no screen and no force
        // triggers -- so a Screen page for a panel it does not have, or the six
        // trigger effects it cannot play, would be the window offering to
        // configure something that is not there.
        return !section.needs || capabilities[section.needs] === true
    }

    // Which kind of device the window last moved itself to. Picking a dock in
    // the header opens the Dock page and picking a pad brings you back, which
    // is what "one picker, one device" has to mean when the two kinds have
    // different pages -- but only when the *kind* changes. Choosing the other
    // pad while editing its lighting should not throw you back to Controller.
    property string shownKind: ""

    readonly property string deviceKind: App.devices.currentKind
    readonly property bool vader5Gpa6: App.devices.currentVader5Gpa6
    readonly property bool nativeProfile: App.profile.apex6
    readonly property string selectedCode: App.devices.currentCode
    readonly property var capabilities: App.devices.capabilities
    readonly property bool supportsDualSense: capabilities.dualsense_relay === true
    onSupportsDualSenseChanged: leaveHiddenPadPage()
    onSelectedCodeChanged: leaveHiddenPadPage()
    onNativeProfileChanged: leaveHiddenPadPage()
    // Same section name, different model and write transaction. Replace the
    // current page even when the sidebar index stays the same.
    onVader5Gpa6Changed: {
        if (currentSection >= 0)
            openSection(sectionVisible(currentSection) ? currentSection : deviceHome())
    }
    Connections {
        target: App.vader5
        function onTargetChanged() {
            App.vader5.refreshOnConnect()
        }
        function onOpenRequested() {
            if (root.vader5Gpa6)
                root.openSection(root.indexOfSection("Controller"))
        }
    }
    Connections {
        target: App
        function onConfirmTrayQuitRequested() {
            quitPrompt.request(true)
        }
        function onConfirmPadRequested(selector: string, configure: bool) {
            switchPad.selector = selector
            switchPad.configure = configure
            switchPad.revision = App.draftRevision
            switchPad.open()
        }
    }
    Kirigami.PromptDialog {
        id: switchPad
        objectName: "switchPadDialog"
        property string selector
        property bool configure
        property int revision
        title: "Switch controllers with unsaved changes?"
        subtitle: "Switch to " + selector + "? " + root.discardWarning
        standardButtons: Kirigami.Dialog.Cancel
        customFooterActions: Kirigami.Action {
            objectName: "confirmSwitchPad"
            text: "Discard and switch"
            enabled: !App.vader5.busy && !App.profile.writing && !App.lighting.writing
                && switchPad.revision === App.draftRevision
            onTriggered: {
                App.confirmPad(switchPad.selector, switchPad.configure, switchPad.revision)
                switchPad.close()
            }
        }
    }

    function deviceHome() {
        return indexOfSection(deviceKind === "dock" ? "Dock" : "Controller")
    }
    function leaveHiddenPadPage() {
        if (currentSection >= 0 && !sectionVisible(currentSection))
            openSection(deviceHome())
    }

    onDeviceKindChanged: {
        if (deviceKind === shownKind)
            return
        shownKind = deviceKind
        openSection(deviceHome())
    }

    // The window's own view of what it is showing. `pageStack` is a Kirigami
    // type, and anything outside QML that wants to know what is open should
    // ask the window rather than reach through it.
    readonly property int openPageCount: pageStack.depth
    readonly property string openPageTitle: {
        // currentItem is typed as a plain Item, so the page's own properties
        // are only reachable once it is asserted back to what it really is.
        const page = pageStack.currentItem as Kirigami.Page
        return page ? page.title : ""
    }

    // What the sidebar actually offers, and a way to press one of its entries.
    // Both exist for `test_the_drawer_offers_every_section`, which reads the
    // drawer rather than the list it is drawn from -- so it still asserts that
    // the sidebar shows what it should, in the order this file chose, and not
    // merely that a loop ran. Reaching in from Python cannot do it: the
    // drawer's own type has no Python converter.
    // `globalDrawer` is typed as the base OverlayDrawer, which has no actions,
    // so it is asserted back to what it really is -- the same move the page
    // stack's `currentItem` needs below.
    //
    // Only the visible ones, and only they are pressable, because that is what
    // the sidebar is: with a dock selected it offers three entries, and a test
    // that read the other twelve would be asserting about a menu nobody is
    // being shown.
    readonly property var drawerActions:
        (globalDrawer as Kirigami.GlobalDrawer).actions.filter(a => a.visible)

    readonly property var drawerSections: drawerActions.map(a => a.text)

    function pressDrawerAction(index) {
        drawerActions[index].trigger()
    }

    // One page exists at a time: the one being shown.
    //
    // Handing pageStack a URL or a Component makes it create the page with no
    // visual parent, which the engine reports as an object "not placed in the
    // graphics scene" -- invisible unless something is listening to
    // QQmlEngine::warnings, but there all the same. Creating it here, parented
    // and synchronously, is quiet.
    //
    // **They used to be kept, and that was the expensive mistake.** The old
    // cache never dropped anything and nothing called `pop`, `clear` or
    // `destroy`; Kirigami does not destroy a replaced page either, because
    // `ColumnView::replaceItem` gates its `deleteLater` on
    // `shouldDeleteOnRemove`, which is false once an item has a visual parent
    // -- and `createObject(pageStack)` gives it one. So every section visited
    // stayed alive for the session, and a live page's bindings re-evaluate
    // whether or not anyone can see them. Being hidden is not being idle. With
    // seven profile pages open, one `dirtyChanged` ran the footer's bindings
    // seven times over for six footers nobody was looking at; the review
    // measured the fan-out of a single stick-slider step going from 67 Python
    // calls on a cold window to 122 on a warm one.
    //
    // What this costs is the scroll position of the section you leave, and
    // rebuilding a page on each visit. That is paid once per section change,
    // which is a thing a person does occasionally, against a cost that was
    // being paid on every notification, which is a thing the pad does
    // constantly.
    property bool showingVaderPage: false

    function pageFor(index, vader) {
        const url = Qt.resolvedUrl(vader ? "pages/Vader5Page.qml" : sections[index].url)
        const component = Qt.createComponent(url, Component.PreferSynchronous)
        if (component.status === Component.Error) {
            console.error("cannot load " + url + ": " + component.errorString())
            return null
        }
        return component.createObject(pageStack, vader ? {section: sections[index].name} : {})
    }

    // Drop a page the window has navigated away from.
    //
    // `destroy` takes a delay because the page is still on screen when this
    // runs: `replace` animates the outgoing page away, and deleting an item
    // mid-transition is how a window crashes rather than how it saves work.
    // A second is far longer than the transition and costs nothing, since
    // nothing is bound to the page any more by then.
    function releaseSection(page) {
        page.destroy(1000)
    }

    function openSection(index) {
        const vader = vader5Gpa6 && nativeEditors.indexOf(sections[index].name) >= 0
        if (index === currentSection && vader === showingVaderPage)
            return
        const page = pageFor(index, vader)
        if (!page)
            return
        if (App.vader5.liveAction)
            App.vader5.stopLive()
        const leaving = pageStack.currentItem
        currentSection = index
        showingVaderPage = vader
        // replace() on an empty stack has nothing to replace and drops the
        // page on the floor -- it still gets created, just never shown.
        if (pageStack.depth === 0)
            pageStack.push(page)
        else
            pageStack.replace(page)
        if (leaving)
            releaseSection(leaving)
    }

    globalDrawer: Kirigami.GlobalDrawer {
        id: navigationDrawer
        objectName: "globalDrawer"
        isMenu: false
        modal: false
        collapsible: true

        // No title here: it would just repeat the window's own. The space is
        // worth more as the device status, which is the one thing that should
        // be visible from every section.
        header: DeviceStatus {
            objectName: "deviceStatus"
            onAboutToReload: root.finishNumberEdit()
        }

        // One action per entry in `sections`, built from the list rather than
        // written out fifteen times over.
        //
        // **They were copy-pasted, and nothing kept them in step.** Adding the
        // Screen page without adding its action shifted every label after it by
        // one and pushed Setup off the end entirely, where it stayed
        // unreachable from the sidebar until a screenshot showed it missing.
        // `test_the_drawer_offers_every_section` was written to catch that;
        // generated from the same list the pages come from, it cannot happen,
        // and the test now asserts something true by construction rather than
        // by vigilance. It is kept because it also asserts the *order*, which
        // is still a choice this file makes.
        Component {
            id: sectionAction

            Kirigami.Action {
                required property int section

                objectName: "section" + root.sections[section].name
                text: root.sections[section].name
                icon.name: root.sections[section].icon
                visible: root.sectionVisible(section)
                checkable: true
                checked: root.currentSection === section
                onTriggered: root.openSection(section)
            }
        }

        // Assigning actions in onCompleted triggers a binding loop in
        // Kirigami 6.13's drawer menu button during startup.
        actions: {
            const built = []
            for (let i = 0; i < root.sections.length; ++i)
                built.push(sectionAction.createObject(navigationDrawer, {section: i}))
            return built
        }

    }

    // Over the page area rather than in ApplicationWindow.header, which is not
    // positioned correctly when the global drawer is a persistent sidebar: it
    // gets the width of the content area but the x of the window, so it hangs
    // off the left edge. Anchored to pageStack it lines up with the content by
    // construction, and no page has to know about it.
    Kirigami.InlineMessage {
        objectName: "errorMessage"
        parent: root.pageStack
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.margins: Kirigami.Units.smallSpacing
        z: 100
        type: Kirigami.MessageType.Error
        text: App.device.error
        visible: App.device.error !== ""
        actions: [
            Kirigami.Action {
                objectName: "dismissError"
                text: "Dismiss"
                icon.name: "dialog-close"
                onTriggered: App.device.error = ""
            }
        ]
    }

    // DS mode's state comes from reading the process table, which is real work
    // on the GUI thread -- 4.6 to 11.3 ms a call, measured -- so it runs only
    // while a section that shows it is open.
    //
    // **Here rather than on the pages, because a page cannot own this.** Both
    // pages that read DS mode used to arm the poll from `Component.onCompleted`
    // with a comment saying it ran "while a page that cares is up". It did not:
    // Kirigami keeps a replaced page alive, so `Component.onCompleted` means
    // once and forever, and a single visit left /proc being scanned every two
    // seconds from every other page for the rest of the session. Two pages each
    // binding the same property would not fix it either -- both bindings would
    // be live at once, since both pages stay alive, and the later one would
    // simply win. The window is the one thing that knows which section is
    // actually open.
    Binding {
        target: App.dsmode
        property: "polling"
        value: root.showing && !root.vader5Gpa6 && (root.currentSection === root.indexOfSection("Controller")
                                || root.currentSection === root.indexOfSection("DualSense"))
    }

    // Progress messages are transient by nature, so they pass through rather
    // than occupying a permanent strip of the window.
    Connections {
        target: App.device
        function onStatusChanged() {
            if (App.device.status !== "")
                root.showPassiveNotification(App.device.status, "short")
        }
    }

    Component.onCompleted: {
        // Controller, not the first section: Devices sits first in the sidebar
        // because it answers "what is attached", but the pad is what the app is
        // for, and a desk with one of everything should not have to click past
        // an inventory of it on every launch.
        openSection(deviceHome())
        // Opening the device is deliberately not something App's constructor
        // does -- see gui/app.py. This is a no-op if a test already started it.
        //
        // Nothing kicks a first read off here any more. `start` begins the poll
        // and asks the pad how it is doing; the answer is what fills the window,
        // and a pad that is not there yet fills it whenever it arrives instead.
        // One path for both, so the second one cannot quietly stop working.
        App.start()
    }
}
