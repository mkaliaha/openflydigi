// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtTest
import OpenFlydigi
import "../../gui/qml/pages"

TestCase {
    id: suite
    name: "Apex6MotionMapping"
    when: windowShown
    width: 950
    height: 600
    visible: true

    Component { id: gyro; Gpa6Page { anchors.fill: parent; controller: App.profile.gpa6Controller; sectionId: "gyro"; label: "Gyro" } }
    Component { id: sticks; Gpa6Page { anchors.fill: parent; controller: App.profile.gpa6Controller; sectionId: "sticks"; label: "Sticks" } }
    Component { id: triggers; Gpa6Page { anchors.fill: parent; controller: App.profile.gpa6Controller; sectionId: "triggers"; label: "Triggers" } }

    function connectPad(updated) {
        Fixture.useApex6(updated);
        tryCompare(App.profile, "loaded", true, 5000);
        tryCompare(App.lighting, "loaded", true, 5000);
        tryCompare(App.settings, "loaded", true, 5000);
        tryCompare(App.profile.gpa6Tilt, "available", updated);
    }

    function cleanup() {
        Fixture.useLegacy();
        tryCompare(App.profile, "loaded", true, 5000);
        tryCompare(App.lighting, "loaded", true, 5000);
        tryCompare(App.settings, "loaded", true, 5000);
    }

    function choose(page, name, index) {
        let control = findChild(page, name);
        verify(control, name);
        control.activated(index);
    }

    function test_old_firmware_hides_controls_and_refuses_programmatic_edits() {
        failOnWarning(/.*/);
        connectPad(false);
        let gyroPage = createTemporaryObject(gyro, suite);
        let sticksPage = createTemporaryObject(sticks, suite);
        verify(!findChild(gyroPage, "gpa6TiltEnabled"));
        verify(!findChild(sticksPage, "gpa6MouseEnabled"));
        verify(!findChild(sticksPage, "gpa6ZoneOutput").visible);
        App.profile.gpa6Tilt.active = true;
        App.profile.gpa6Mouse.active = true;
        App.profile.gpa6Sticks.zoneOutput = 2;
        verify(!App.profile.dirty);
    }

    function test_edit_apply_and_save_all_three_modules() {
        failOnWarning(/.*/);
        connectPad(true);
        let gyroPage = createTemporaryObject(gyro, suite);
        let sticksPage = createTemporaryObject(sticks, suite);
        let triggerPage = createTemporaryObject(triggers, suite);
        verify(gyroPage && sticksPage && triggerPage);
        let tilt = findChild(gyroPage, "gpa6TiltEnabled");
        verify(tilt && !tilt.checked);
        tilt.moved(true);
        choose(gyroPage, "gpa6TiltAxisy", 2);
        let empty = findChild(gyroPage, "gpa6TiltEmptyActivation");
        verify(!empty.visible);
        choose(gyroPage, "gpa6TiltActivation", 1);
        tryCompare(empty, "visible", true);
        choose(gyroPage, "gpa6TiltKey0", App.profile.gpa6Tilt.keyNames.indexOf("Right trigger"));
        tryCompare(empty, "visible", false);
        choose(gyroPage, "gpa6TiltKey0", 0);
        tryCompare(empty, "visible", true);
        choose(gyroPage, "gpa6TiltActivation", 0);
        tryCompare(empty, "visible", false);
        choose(gyroPage, "gpa6TiltActivation", 1);
        choose(gyroPage, "gpa6TiltKey0", App.profile.gpa6Tilt.keyNames.indexOf("Right trigger"));
        choose(gyroPage, "gpa6TiltMode0", 1);
        choose(gyroPage, "gpa6TiltMidpointCount", 1);
        findChild(sticksPage, "gpa6MouseEnabled").moved(true);
        choose(sticksPage, "gpa6MouseStick", 0);
        choose(sticksPage, "gpa6ZoneOutput", 2);
        choose(triggerPage, "gpa6ZoneOutput", 1);
        findChild(gyroPage, "applyButton").clicked();
        findChild(gyroPage, "gpa6WriteDialog").customFooterActions[0].trigger();
        tryCompare(App.profile, "writing", false, 5000);
        verify(!App.profile.dirty);
        let saved = Fixture.gpa6MappingFeatures();
        compare(saved.tilt_stick.axis_y, "acc_z");
        compare(saved.tilt_stick.activation_slots[0].button, "rt");
        compare(saved.tilt_stick.activation_slots[0].activation, "toggle");
        compare(saved.tilt_stick.curve.points.length, 1);
        compare(saved.stick_mouse.source, "left_stick");
        compare(saved.zone_suspend["0"].trigger_left, false);
        compare(saved.zone_suspend["0"].stick_left, true);
        choose(triggerPage, "gpa6ZoneOutput", 0);
        findChild(triggerPage, "saveButton").clicked();
        findChild(triggerPage, "gpa6WriteDialog").customFooterActions[0].trigger();
        tryCompare(App.profile, "writing", false, 5000);
        compare(Fixture.gpa6SaveCount(), 1);
        compare(Fixture.gpa6MappingFeatures().zone_suspend["0"].trigger_left, undefined);
    }
}
