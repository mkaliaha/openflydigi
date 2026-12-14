// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
//
// SPDX-License-Identifier: GPL-3.0-or-later

// Send real wheel events over enabled controls, in a direction that can
// change their value. Under org.kde.desktop a control that accepts the event
// can both edit a profile and prevent the page from scrolling.
// Use B for the mapping test. The first explicit target is A, so moving A
// from its default to that target would leave its output unchanged.

import QtQuick
import QtTest
import OpenFlydigi

import "../../gui/qml/pages"

TestCase {
    id: suite
    name: "Wheel"
    when: windowShown
    width: 900
    height: 700
    visible: true

    Component {
        id: buttonsComponent
        ButtonsPage {
            anchors.fill: parent
        }
    }

    // Sized rather than filled, unlike the other page tests here: a form page
    // that fits in the window has nothing to scroll, and "the page moved" is
    // half of what these cases are for.
    Component {
        id: triggersComponent
        TriggersPage {
            width: 600
            height: 220
        }
    }

    Component {
        id: gyroComponent
        GyroPage {
            width: 600
            height: 220
        }
    }

    Component {
        id: macrosComponent
        MacrosPage {
            anchors.fill: parent
        }
    }

    function init() {
        Pad.reset();
        Fixture.resetCounts();
        App.reload();
        tryVerify(() => Fixture.profileReads >= 1, 5000, "no profile read arrived");
        verify(App.profile.loaded, "no profile was opened");
        verify(!App.profile.dirty, "started dirty");
    }

    // One notch, delivered where a pointer resting on the control would be.
    function scrollOver(control, flickable, delta) {
        let where = control.mapToItem(flickable, control.width / 2,
                                      control.height / 2);
        verify(where.y > 0 && where.y < flickable.height,
               "the control is not on screen to be scrolled over: y=" + where.y);
        mouseWheel(flickable, where.x, where.y, 0, delta);
    }

    function buttonsPage() {
        let page = createTemporaryObject(buttonsComponent, suite);
        verify(page, "the buttons page did not load");
        waitForRendering(page);
        return page;
    }

    // The list is the Flickable on this page, and a row has to have been built
    // before anything can be scrolled over it.
    function rowInView(page, key) {
        let list = findChild(page, "keyList");
        verify(list, "the buttons page has no key list");
        list.positionViewAtIndex(App.profile.keys.rowForKey(key), ListView.Center);
        wait(50);
        verify(list.contentHeight > list.height,
               "the key list is not long enough to scroll");
        return list;
    }

    function test_a_scroll_over_a_target_picker_moves_the_list_not_the_mapping() {
        let page = buttonsPage();
        // B, near the top, so the list has somewhere to go downwards.
        let list = rowInView(page, "b");
        let row = App.profile.keys.rowForKey("b");
        let before = App.profile.keys.targetAt(row);

        let combo = findChild(page, "target_b");
        verify(combo, "no target picker on the B row");
        verify(combo.enabled, "a disabled picker would ignore a wheel anyway");
        let from = list.contentY;
        scrollOver(combo, list, -120);

        compare(App.profile.keys.targetAt(row), before,
                "scrolling over the picker remapped the key");
        verify(!App.profile.dirty, "scrolling is not an edit");
        tryVerify(() => list.contentY > from, 2000,
                  "the wheel never reached the list");
    }

    function test_a_scroll_over_a_turbo_box_moves_the_list_not_the_rate() {
        let page = buttonsPage();
        // M1 is far enough down to scroll upwards from, which is the direction
        // that takes a turbo rate off zero rather than clamping at it.
        let list = rowInView(page, "m1");
        let row = App.profile.keys.rowForKey("m1");

        let spin = findChild(page, "turbo_m1");
        verify(spin, "no turbo box on the M1 row");
        verify(spin.enabled, "a disabled box would ignore a wheel anyway");
        let before = App.profile.keys.turboAt(row);
        let from = list.contentY;
        verify(from > 0, "the list has nowhere to scroll upwards");
        scrollOver(spin, list, 120);

        compare(App.profile.keys.turboAt(row), before,
                "scrolling over the box turned turbo on");
        verify(!App.profile.dirty, "scrolling is not an edit");
        tryVerify(() => list.contentY < from, 2000,
                  "the wheel never reached the list");
    }

    // The same again for a FormCard row, which needs a separate mechanism: the
    // ComboBox is private to `FormComboBoxDelegate` and cannot be told
    // `wheelEnabled: false` from the page, so components/FormComboBox.qml finds
    // it. A page still on the addon's delegate passes neither half of this.
    function test_a_scroll_over_a_form_row_moves_the_page_not_the_setting() {
        let page = createTemporaryObject(gyroComponent, suite);
        verify(page, "the gyro page did not load");
        waitForRendering(page);

        let flickable = page.flickable;
        verify(flickable, "the gyro page has no flickable");
        verify(flickable.contentHeight > flickable.height,
               "the gyro page is not long enough to scroll");

        let combo = findChild(page, "gyroTarget");
        verify(combo, "no target picker on the gyro page");
        verify(!App.profile.motion.enabled, "the gyro should start off");
        let before = combo.currentIndex;
        let from = flickable.contentY;
        scrollOver(combo, flickable, -120);

        verify(!App.profile.motion.enabled,
               "scrolling over the row turned the gyro on");
        compare(combo.currentIndex, before, "the picker moved under the wheel");
        verify(!App.profile.dirty, "scrolling is not an edit");
        tryVerify(() => flickable.contentY > from, 2000,
                  "the wheel never reached the page");
    }

    // The desktop slider handles wheel events in its background MouseArea.
    // Check the guard even when the control has wheelEnabled set to false.
    function test_a_scroll_over_a_trigger_knob_moves_the_page_not_the_effect() {
        let page = createTemporaryObject(triggersComponent, suite);
        verify(page, "the triggers page did not load");
        waitForRendering(page);

        let flickable = page.flickable;
        verify(flickable, "the triggers page has no flickable");
        verify(flickable.contentHeight > flickable.height,
               "the triggers page is not long enough to scroll");

        let slider = findChild(page, "strokeStart_leftSlider");
        verify(slider, "no travel-start knob on the triggers page");
        verify(slider.enabled, "a disabled knob would ignore the wheel");
        // Leave room for a downward wheel event to decrease the value.
        App.profile.triggers.left.strokeStart = 40;
        tryCompare(slider, "value", 40, 2000);

        // Font metrics and footer height can put the knob below the viewport.
        // Scroll it into view before measuring the movement caused by the wheel.
        const centre = slider.mapToItem(flickable.contentItem, 0, slider.height / 2);
        flickable.contentY = Math.max(0, centre.y - flickable.height / 2);
        let from = flickable.contentY;
        verify(from < flickable.contentHeight - flickable.height,
               "the page has nowhere to scroll downwards");
        scrollOver(slider, flickable, -120);

        compare(App.profile.triggers.left.strokeStart, 40,
                "scrolling over the knob moved the trigger's travel window");
        compare(slider.value, 40, "the knob moved under the wheel");
        tryVerify(() => flickable.contentY > from, 2000,
                  "the wheel never reached the page");
    }

    // The macro dialog has no page to scroll. Check the control and model.
    function macroStepRow() {
        let page = createTemporaryObject(macrosComponent, suite);
        verify(page, "the macros page did not load");
        waitForRendering(page);

        App.profile.macros.build(App.profile.macros.triggerKeys.indexOf("M1"));
        let dialog = findChild(page, "stepDialog");
        verify(dialog, "the macros page has no step dialog");
        dialog.open();
        // Through `contentItem`: Kirigami.Dialog keeps its content in a control
        // that is not a QObject child of the dialog, so findChild on the dialog
        // -- or on the page, or on the suite -- never reaches a step row. See
        // tst_macros.qml for the measurement.
        tryVerify(() => findChild(dialog.contentItem, "macroStep_0") !== null,
                  2000, "no delegate for the first step");
        return findChild(dialog.contentItem, "macroStep_0");
    }

    function test_a_scroll_over_a_step_key_moves_nothing() {
        let row = macroStepRow();
        let combo = findChild(row, "macroStep_0Key");
        verify(combo, "no key picker on the step row");
        verify(combo.enabled, "a disabled picker would ignore a wheel anyway");

        let before = App.profile.macros.stepEditor.data(
            App.profile.macros.stepEditor.index(0, 0), 0);
        let index = combo.currentIndex;
        // Downwards, which for a picker sitting on its first entry is the
        // direction that could actually move it.
        mouseWheel(combo, combo.width / 2, combo.height / 2, 0, -120);

        compare(combo.currentIndex, index,
                "scrolling over the picker changed which key the step presses");
        compare(App.profile.macros.stepEditor.data(
                    App.profile.macros.stepEditor.index(0, 0), 0), before,
                "scrolling changed the first step's key");
        compare(App.profile.macros.stepEditor.count, 2,
                "the macro should be untouched");
    }

    function test_a_scroll_over_a_step_delay_moves_nothing() {
        let row = macroStepRow();
        let spin = findChild(row, "macroStep_0Delay");
        verify(spin, "no delay control on the step row");
        verify(spin.enabled, "a disabled box would ignore a wheel anyway");

        // Set off the floor first, so a notch in either direction is a value
        // the control could really take -- a box already at zero clamps and
        // would pass whatever the style does.
        App.profile.macros.setStepDelay(0, 100);
        tryCompare(spin, "value", 100, 2000);

        mouseWheel(spin, spin.width / 2, spin.height / 2, 0, 120);
        compare(spin.value, 100, "the delay moved under the wheel");
        compare(App.profile.macros.stepEditor.totalMs, 150,
                "scrolling over the box changed the macro's timing");
    }
}
