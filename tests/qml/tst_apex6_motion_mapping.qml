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

    Component { id: gyro; Gpa6Page { anchors.fill: parent; controller: App.profile.native; sectionId: "gyro"; label: "Gyro" } }
    Component { id: sticks; Gpa6Page { anchors.fill: parent; controller: App.profile.native; sectionId: "sticks"; label: "Sticks" } }
    Component { id: triggers; Gpa6Page { anchors.fill: parent; controller: App.profile.native; sectionId: "triggers"; label: "Triggers" } }

    function connectPad(updated) {
        Fixture.useApex6(updated);
        tryCompare(App.profile, "loaded", true, 5000);
        tryCompare(App.lighting, "loaded", true, 5000);
        tryCompare(App.settings, "loaded", true, 5000);
        tryCompare(App.profile.nativeTilt, "available", updated);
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
        verify(!findChild(gyroPage, "nativeTiltEnabled"));
        verify(!findChild(sticksPage, "nativeMouseEnabled"));
        verify(!findChild(sticksPage, "nativeZoneOutput").visible);
        App.profile.nativeTilt.active = true;
        App.profile.nativeMouse.active = true;
        App.profile.nativeSticks.zoneOutput = 2;
        verify(!App.profile.dirty);
    }

    function test_edit_apply_and_save_all_three_modules() {
        failOnWarning(/.*/);
        connectPad(true);
        let gyroPage = createTemporaryObject(gyro, suite);
        let sticksPage = createTemporaryObject(sticks, suite);
        let triggerPage = createTemporaryObject(triggers, suite);
        verify(gyroPage && sticksPage && triggerPage);
        let tilt = findChild(gyroPage, "nativeTiltEnabled");
        verify(tilt && !tilt.checked);
        tilt.moved(true);
        choose(gyroPage, "nativeTiltAxisy", 2);
        let empty = findChild(gyroPage, "nativeTiltEmptyActivation");
        verify(!empty.visible);
        choose(gyroPage, "nativeTiltActivation", 1);
        tryCompare(empty, "visible", true);
        choose(gyroPage, "nativeTiltKey0", App.profile.nativeTilt.keyNames.indexOf("Right trigger"));
        tryCompare(empty, "visible", false);
        choose(gyroPage, "nativeTiltKey0", 0);
        tryCompare(empty, "visible", true);
        choose(gyroPage, "nativeTiltActivation", 0);
        tryCompare(empty, "visible", false);
        choose(gyroPage, "nativeTiltActivation", 1);
        choose(gyroPage, "nativeTiltKey0", App.profile.nativeTilt.keyNames.indexOf("Right trigger"));
        choose(gyroPage, "nativeTiltMode0", 1);
        choose(gyroPage, "nativeTiltMidpointCount", 1);
        findChild(sticksPage, "nativeMouseEnabled").moved(true);
        choose(sticksPage, "nativeMouseStick", 0);
        choose(sticksPage, "nativeZoneOutput", 2);
        choose(triggerPage, "nativeZoneOutput", 1);
        findChild(gyroPage, "applyButton").clicked();
        findChild(gyroPage, "nativeWriteDialog").customFooterActions[0].trigger();
        tryCompare(App.profile, "writing", false, 5000);
        verify(!App.profile.dirty);
        let saved = Fixture.nativeMappingFeatures();
        compare(saved.tilt_stick.axis_y, "acc_z");
        compare(saved.tilt_stick.activation_slots[0].button, "rt");
        compare(saved.tilt_stick.activation_slots[0].activation, "toggle");
        compare(saved.tilt_stick.curve.points.length, 1);
        compare(saved.stick_mouse.source, "left_stick");
        compare(saved.zone_suspend["0"].trigger_left, false);
        compare(saved.zone_suspend["0"].stick_left, true);
        choose(triggerPage, "nativeZoneOutput", 0);
        findChild(triggerPage, "saveButton").clicked();
        findChild(triggerPage, "nativeWriteDialog").customFooterActions[0].trigger();
        tryCompare(App.profile, "writing", false, 5000);
        compare(Fixture.nativeSaveCount(), 1);
        compare(Fixture.nativeMappingFeatures().zone_suspend["0"].trigger_left, undefined);
    }
}
