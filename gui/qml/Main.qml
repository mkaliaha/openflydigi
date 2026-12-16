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
import OpenFlydigi

import "components"

Kirigami.ApplicationWindow {
    id: root
    objectName: "mainWindow"

    title: "OpenFlydigi"
    width: Kirigami.Units.gridUnit * 48
    height: Kirigami.Units.gridUnit * 38
    minimumWidth: Kirigami.Units.gridUnit * 30
    minimumHeight: Kirigami.Units.gridUnit * 24

    readonly property var sections: App.navigation.sections
    property string sectionId: ""
    property string currentPage: ""
    property string shownKind: ""
    // The same page URL can belong to a different controller after selection.
    property QtObject pageController

    function followSelection() {
        const next = App.navigation.nextSection(sectionId, shownKind)
        shownKind = App.navigation.kind
        navigate(next)
    }
    onSectionsChanged: if (sectionId !== "") followSelection()

    readonly property bool showing: visible && visibility !== Window.Minimized
    readonly property bool foreground: showing && active
    onShowingChanged: {
        if (!showing)
            App.navigation.leavePage()
    }
    onForegroundChanged: App.setWindowActive(foreground)

    property int closeReview: 0

    function finishNumberEdit() {
        const field = activeFocusItem?.parent as EditorSpinBox
        field?.finishBeforeDiscard()
    }

    onClosing: (event) => {
        if (closeReview) {
            event.accepted = App.navigation.confirmClose(closeReview)
            return
        }
        const review = App.navigation.prepare("close")
        if (!review) {
            event.accepted = false
            root.showPassiveNotification(App.device.error)
        } else if (App.navigation.requiresConfirmation) {
            event.accepted = false
            quitPrompt.request(false)
        } else {
            event.accepted = App.navigation.confirmClose(review)
        }
    }

    Kirigami.PromptDialog {
        id: quitPrompt
        objectName: "quitDiscardDialog"
        property bool tray
        property int review
        function request(fromTray: bool) {
            tray = fromTray
            review = App.navigation.validReview
            open()
        }
        title: tray ? "Stop everything and quit?" : "Quit with unsaved changes?"
        subtitle: App.navigation.warning
        standardButtons: Kirigami.Dialog.Cancel
        onClosed: App.navigation.cancel(review)
        customFooterActions: Kirigami.Action {
            objectName: "confirmQuitDiscard"
            text: quitPrompt.tray ? "Discard, stop and quit" : "Discard and quit"
            enabled: quitPrompt.review > 0 && quitPrompt.review === App.navigation.validReview
            onTriggered: {
                if (quitPrompt.tray) {
                    App.navigation.confirmTrayQuit(quitPrompt.review)
                } else {
                    root.closeReview = quitPrompt.review
                    root.close()
                    root.closeReview = 0
                }
                quitPrompt.close()
            }
        }
    }

    // A file read can outlive ControllerPage. Each review belongs to one
    // file and draft, even while a previous dialog is still closing.
    Connections {
        target: App.profile
        property bool replacing: false
        function onFilesChanged() { macroImport.sync() }
        function onProfileReplacing() {
            // A gesture or unfinished number must stay on the old slot.
            const field = root.activeFocusItem?.parent as EditorSpinBox
            field?.cancelEdit()
            if (root.activeFocusItem)
                root.activeFocusItem.focus = false
            replacing = root.pageStack.enabled
            if (replacing)
                root.pageStack.enabled = false
        }
        function onCfgIdChanged() {
            if (replacing) {
                replacing = false
                root.pageStack.enabled = true
            }
        }
    }

    Kirigami.PromptDialog {
        id: macroImport
        objectName: "macroImportDialog"
        property int review
        readonly property bool current: review > 0 && review === App.profile.macroReviewId
        function sync() {
            if (review && review !== App.profile.macroReviewId) {
                close()
            } else if (!review && App.profile.macroReviewId) {
                review = App.profile.macroReviewId
                open()
            }
        }
        title: "Keep the current macros?"
        subtitle: "This backup contains no macro recordings. Keep the macros last read from profile "
                  + (App.profile.cfgId + 1) + " or clear them in the draft. "
                  + "Both choices restore the file’s button mappings. A button mapped to a missing "
                  + "recording may do nothing. Check Buttons and Macros before applying the draft."
        standardButtons: Kirigami.Dialog.Cancel
        onClosed: {
            const previous = review
            review = 0
            App.profile.cancelMacroImport(previous)
            sync()
        }
        customFooterActions: [
            Kirigami.Action {
                objectName: "keepCurrentMacros"
                text: "Keep current macros"
                enabled: macroImport.current
                onTriggered: App.profile.resolveMacroImport(macroImport.review, "keep")
            },
            Kirigami.Action {
                objectName: "clearCurrentMacros"
                text: "Clear macros"
                enabled: macroImport.current
                onTriggered: App.profile.resolveMacroImport(macroImport.review, "clear")
            }
        ]
    }

    Connections {
        target: App.navigation
        function onFinishInput() { root.finishNumberEdit() }
        function onControllerRequested() { root.navigate("controller") }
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
            switchPad.review = App.navigation.validReview
            switchPad.open()
        }
    }
    Kirigami.PromptDialog {
        id: switchPad
        objectName: "switchPadDialog"
        property string selector
        property bool configure
        property int revision
        property int review
        onClosed: App.navigation.cancel(review)
        title: "Switch controllers with unsaved changes?"
        subtitle: "Switch to " + selector + "? " + App.navigation.warning
        standardButtons: Kirigami.Dialog.Cancel
        customFooterActions: Kirigami.Action {
            objectName: "confirmSwitchPad"
            text: "Discard and switch"
            enabled: switchPad.review > 0 && switchPad.review === App.navigation.validReview
            onTriggered: {
                App.confirmPad(switchPad.selector, switchPad.configure, switchPad.revision)
                switchPad.close()
            }
        }
    }

    // The window's own view of what it is showing. `pageStack` is a Kirigami
    // type, and anything outside QML that wants to know what is open should
    // ask the window rather than reach through it.
    readonly property Item openPage: pageStack.currentItem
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
    function pageFor(section, properties) {
        const url = Qt.resolvedUrl("pages/" + section.page + ".qml")
        const component = Qt.createComponent(url, Component.PreferSynchronous)
        if (component.status === Component.Error) {
            console.error("cannot load " + url + ": " + component.errorString())
            return null
        }
        return component.createObject(pageStack, properties)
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

    // Expose the sidebar by index for callers that inspect the entire drawer.
    function openSection(index) { navigate(sections[index].key) }

    function navigate(key) {
        const section = sections.find(item => item.key === key)
        if (!section)
            return
        // Only pages that receive an editor belong to that controller.
        // Devices can keep its library open across a change of selection.
        const properties = section.properties
        const controller = properties.controller ?? null
        if (key === sectionId && section.page === currentPage && controller === pageController)
            return
        finishNumberEdit()
        const page = pageFor(section, properties)
        if (!page)
            return
        App.navigation.leavePage()
        const leaving = pageStack.currentItem
        sectionId = key
        currentPage = section.page
        pageController = controller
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
                visible: root.sections[section].visible
                checkable: true
                checked: root.sectionId === root.sections[section].key
                onTriggered: root.navigate(root.sections[section].key)
            }
        }

        // Assigning actions in onCompleted triggers a binding loop in
        // Kirigami 6.13's drawer menu button during startup.
        actions: {
            const built = []
            // Allocate once. Availability changes update the existing actions.
            for (let i = 0; i < App.navigation.sectionCount; ++i)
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
        value: root.showing && App.navigation.pollController
               && (root.sectionId === "controller" || root.sectionId === "dualsense")
    }

    // Keep the running marker current while the profile picker is visible.
    Timer {
        interval: 2000
        repeat: true
        running: root.foreground && root.sectionId === "controller"
                 && (App.padReady || App.navigation.currentGpa6?.connected === true)
        onTriggered: App.pollProfile()
    }

    // Progress messages are transient by nature, so they pass through rather
    // than occupying a permanent strip of the window.
    Connections {
        target: App.navigation.currentGpa6
        function onWriteSucceeded(message: string) {
            root.showPassiveNotification(message, "short")
        }
    }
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
        App.navigation.activate()
        followSelection()
        // Opening the device is deliberately not something App's constructor
        // does -- see gui/app.py. This is a no-op if a test already started it.
        //
        // Nothing kicks a first read off here any more. `start` begins the poll
        // and asks the pad how it is doing; the answer is what fills the window,
        // and a pad that is not there yet fills it whenever it arrives instead.
        // One path for both, so the second one cannot quietly stop working.
        App.setWindowActive(foreground)
        App.start()
    }
}
