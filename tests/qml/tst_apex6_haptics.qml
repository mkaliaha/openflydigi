// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtTest
import OpenFlydigi
import "../../gui/qml/pages"

TestCase {
    id: suite
    name: "Apex6Haptics"
    when: windowShown
    width: 950
    height: 600
    visible: true

    Component { id: vibration; Gpa6Page { anchors.fill: parent; controller: App.profile.gpa6Controller; sectionId: "vibration"; label: "Vibration" } }
    Component { id: triggers; Gpa6Page { anchors.fill: parent; controller: App.profile.gpa6Controller; sectionId: "triggers"; label: "Triggers" } }

    function init() {
        failOnWarning(/.*/);
        Fixture.useApex6();
        tryCompare(App.profile, "loaded", true, 5000);
        tryCompare(App.lighting, "loaded", true, 5000);
        tryCompare(App.settings, "loaded", true, 5000);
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
        control.currentIndex = index;
        control.activated(index);
    }

    function toggle(page, side, enabled) {
        let control = findChild(page, "gpa6FeedbackEnabled_" + side);
        verify(control);
        control.checked = enabled;
        control.toggled();
    }

    function test_grips_and_independent_feedback_apply_and_save() {
        let page = createTemporaryObject(vibration, suite);
        verify(page);
        waitForRendering(page);
        verify(!App.profile.dirty);
        verify(!findChild(page, "vibrationMaster"));
        findChild(page, "gpa6FeedbackLevel_grips").moved(2);
        toggle(page, "left", true);
        findChild(page, "gpa6FeedbackLevel_left").moved(3);
        verify(!App.profile.gpa6Haptics.right.enabled);
        findChild(page, "applyButton").clicked();
        findChild(page, "gpa6WriteDialog").customFooterActions[0].trigger();
        tryCompare(App.profile, "writing", false, 5000);
        compare(App.profile.dirty, false);
        compare(Fixture.gpa6Feedback("grips").vibration.level, 2);
        compare(Fixture.gpa6Feedback("left").vibration.enabled, true);
        compare(Fixture.gpa6Feedback("left").vibration.level, 3);
        compare(Fixture.gpa6Feedback("right").vibration.enabled, false);
        findChild(page, "saveButton").clicked();
        findChild(page, "gpa6WriteDialog").customFooterActions[0].trigger();
        tryVerify(() => Fixture.gpa6SaveCount() === 1, 5000);
        tryCompare(App.profile, "writing", false, 5000);
    }

    function test_scene_controls_and_normal_refresh_response_and_zones() {
        let page = createTemporaryObject(triggers, suite);
        verify(page);
        waitForRendering(page);
        verify(!App.profile.dirty);
        App.profile.gpa6Triggers.setCoordinate(0, 0, 30);
        App.profile.gpa6Triggers.addZone();
        choose(page, "gpa6Scene_left", 2); // Rifle
        choose(page, "gpa6SceneTravel_left", 2);
        choose(page, "gpa6SceneFrequency_left", 0);
        compare(App.profile.gpa6Haptics.left.modeText, "Rifle");
        compare(App.profile.gpa6Triggers.nodes[0].x, 30);
        findChild(page, "applyButton").clicked();
        findChild(page, "gpa6WriteDialog").customFooterActions[0].trigger();
        tryCompare(App.profile, "writing", false, 5000);
        compare(Fixture.gpa6Feedback("left").scene.scene, "rifle");
        compare(Fixture.gpa6Feedback("left").scene.travel, 3);
        compare(Fixture.gpa6Feedback("left").scene.frequency, 1);
        choose(page, "gpa6Scene_left", 5); // Pistol
        verify(!findChild(page, "gpa6SceneFrequency_left").visible);
        compare(findChild(page, "gpa6SceneTravel_left").currentIndex, 0);
        choose(page, "gpa6Scene_left", 0);
        compare(App.profile.gpa6Triggers.nodes[0].x, 0);
        compare(App.profile.gpa6Triggers.zoneNames.length, 0);
        verify(!findChild(page, "gpa6SceneTravel_left").visible);
        findChild(page, "applyButton").clicked();
        findChild(page, "gpa6WriteDialog").customFooterActions[0].trigger();
        tryCompare(App.profile, "writing", false, 5000);
        compare(App.profile.dirty, false);
        compare(Fixture.gpa6Feedback("left").scene.mode, "normal");
    }

    function test_scene_and_feedback_bindings_follow_cross_page_edits() {
        let page = createTemporaryObject(vibration, suite);
        verify(page);
        waitForRendering(page);
        toggle(page, "left", true);
        compare(findChild(page, "gpa6FeedbackEnabled_left").checked, true);
        App.profile.gpa6Haptics.left.scene = 8;
        compare(findChild(page, "gpa6FeedbackEnabled_left").checked, false);
        verify(findChild(page, "gpa6FeedbackRestore_left").visible);
        findChild(page, "gpa6FeedbackRestore_left").clicked();
        compare(App.profile.gpa6Haptics.left.strengthZero, false);
        compare(App.profile.gpa6Haptics.left.level, 1);
        compare(App.profile.gpa6Haptics.left.scene, 8);
        toggle(page, "left", true);
        compare(App.profile.gpa6Haptics.left.scene, 0);
        let scenes = createTemporaryObject(triggers, suite);
        verify(scenes);
        waitForRendering(scenes);
        choose(scenes, "gpa6Scene_right", 2);
        choose(scenes, "gpa6SceneTravel_right", 2);
        App.profile.gpa6Haptics.right.enabled = true;
        compare(findChild(scenes, "gpa6Scene_right").currentIndex, 0);
        compare(findChild(page, "gpa6FeedbackEnabled_right").checked, true);
        App.profile.gpa6Haptics.right.scene = 5;
        compare(findChild(scenes, "gpa6Scene_right").currentIndex, 5);
        compare(findChild(scenes, "gpa6SceneTravel_right").currentIndex, 0);
    }

    function test_actual_slider_drag_keyboard_and_wheel_scroll() {
        let page = createTemporaryObject(vibration, suite);
        verify(page);
        waitForRendering(page);
        let slider = findChild(page, "gpa6FeedbackLevel_gripsSlider");
        verify(slider);
        App.profile.gpa6Haptics.grips.level = 1;
        mousePress(slider, 5, slider.height / 2);
        for (let x = 15; x < slider.width - 5; x += 10)
            mouseMove(slider, x, slider.height / 2, 5);
        mouseRelease(slider, slider.width - 5, slider.height / 2);
        compare(App.profile.gpa6Haptics.grips.level, 5);
        App.profile.gpa6Haptics.grips.level = 3;
        compare(slider.value, 3);
        slider.forceActiveFocus();
        keyClick(Qt.Key_Left);
        compare(App.profile.gpa6Haptics.grips.level, 2);
        let bottom = findChild(page, "gpa6FeedbackLevel_rightSlider");
        let flickable = page.flickable;
        flickable.contentY = Math.max(0, flickable.contentHeight - flickable.height);
        wait(50);
        const before = flickable.contentY;
        verify(before > 0, "The page must overflow before checking wheel scrolling");
        const level = App.profile.gpa6Haptics.right.level;
        const where = bottom.mapToItem(flickable, bottom.width / 2, bottom.height / 2);
        verify(where.y > 0 && where.y < flickable.height);
        mouseWheel(flickable, where.x, where.y, 0, 120);
        compare(App.profile.gpa6Haptics.right.level, level);
        tryVerify(() => flickable.contentY < before, 2000);
    }

    Component { id: legacyVibration; VibrationPage { anchors.fill: parent } }
    Component { id: legacyTriggers; TriggersPage { anchors.fill: parent } }
    function test_navigation_preserves_edits_and_legacy_page_returns() {
        let page = createTemporaryObject(triggers, suite);
        verify(page);
        waitForRendering(page);
        choose(page, "gpa6Scene_right", 8);
        page.destroy();
        page = createTemporaryObject(triggers, suite);
        waitForRendering(page);
        compare(findChild(page, "gpa6Scene_right").currentIndex, 8);
        let feedback = createTemporaryObject(vibration, suite);
        waitForRendering(feedback);
        Fixture.useLegacy();
        tryCompare(App.profile.gpa6Controller, "active", false, 5000);
        tryCompare(App.profile, "loaded", true, 5000);
        tryCompare(App.lighting, "loaded", true, 5000);
        tryCompare(App.settings, "loaded", true, 5000);
        verify(!feedback.controller.active && !page.controller.active);
        feedback.destroy();
        page.destroy();
        feedback = createTemporaryObject(legacyVibration, suite);
        page = createTemporaryObject(legacyTriggers, suite);
        tryVerify(() => findChild(feedback, "vibrationMaster").visible, 5000);
        verify(findChild(feedback, "leftGrip").visible);
        verify(findChild(page, "leftTrigger").visible);
        verify(!App.profile.gpa6Haptics.right.editable);
    }
}
