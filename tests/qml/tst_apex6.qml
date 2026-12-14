// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtTest
import OpenFlydigi
import "../../gui/qml/pages"

TestCase {
    id: suite
    name: "Apex6"
    when: windowShown
    width: 950
    height: 850
    visible: true

    Component { id: controller; Gpa6Page { anchors.fill: parent; controller: App.profile.native; sectionId: "controller"; label: "Controller" } }
    Component { id: settings; Gpa6Page { anchors.fill: parent; controller: App.profile.native; sectionId: "device"; label: "Device" } }
    Component { id: lighting; Gpa6Page { anchors.fill: parent; controller: App.profile.native; sectionId: "lighting"; label: "Lighting" } }
    Component { id: buttons; Gpa6Page { anchors.fill: parent; controller: App.profile.native; sectionId: "buttons"; label: "Buttons" } }
    Component { id: sticks; Gpa6Page { anchors.fill: parent; controller: App.profile.native; sectionId: "sticks"; label: "Sticks" } }
    Component { id: triggers; Gpa6Page { anchors.fill: parent; controller: App.profile.native; sectionId: "triggers"; label: "Triggers" } }

    function init() {
        failOnWarning(/.*/);
        Fixture.useApex6();
        tryCompare(App.profile, "loaded", true, 5000);
        tryCompare(App.settings, "loaded", true, 5000);
        tryCompare(App.lighting, "loaded", true, 5000);
        verify(App.profile.apex6);
    }

    function cleanup() {
        Fixture.useLegacy();
        tryCompare(App.profile, "loaded", true, 5000);
        tryCompare(App.settings, "loaded", true, 5000);
        tryCompare(App.lighting, "loaded", true, 5000);
        verify(!App.profile.apex6);
    }

    function test_settings_write_native_values() {
        let page = createTemporaryObject(settings, suite);
        verify(page);
        waitForRendering(page);
        verify(!findChild(page, "sensitivityCombo"));
        verify(!findChild(page, "stickDebounceToggle"));
        verify(findChild(page, "reportRateCombo").visible);
        verify(findChild(page, "autoCalibrationToggle").enabled);
        let toggle = findChild(page, "quickSwitchToggle");
        let seen = Fixture.settingsReads;
        toggle.toggle();
        toggle.toggled();
        tryVerify(() => Fixture.settingsReads > seen, 5000);
        tryVerify(() => Fixture.nativeSettings.quick_switch === false, 5000);
        let resolution = findChild(page, "precisionCombo");
        seen = Fixture.settingsReads;
        resolution.currentIndex = 1;
        resolution.activated(1);
        tryVerify(() => Fixture.settingsReads > seen, 5000);
        tryVerify(() => Fixture.nativeSettings.stick_resolution === 9, 5000);
        let rate = findChild(page, "reportRateCombo");
        seen = Fixture.settingsReads;
        rate.currentIndex = 0;
        rate.activated(0);
        tryVerify(() => Fixture.settingsReads > seen, 5000);
        tryVerify(() => Fixture.nativeSettings.usb_report_rate_hz === 125, 5000);
    }

    function test_dirty_slot_switch_waits_for_confirmation() {
        let page = createTemporaryObject(controller, suite)
        waitForRendering(page)
        let current = App.profile.cfgId
        let target = (current + 1) % 4
        App.profile.nativeButtons.addAction()
        verify(App.profile.dirty)
        mouseClick(findChild(page, "profileSlot" + target))
        let prompt = findChild(page, "discardProfileDialog")
        tryCompare(prompt, "visible", true)
        compare(App.profile.cfgId, current)
        compare(findChild(page, "profileSlot" + target).checked, false)
        compare(findChild(page, "profileSlot" + current).checked, true)
        prompt.close()
        verify(App.profile.dirty)
        mouseClick(findChild(page, "profileSlot" + target))
        prompt.customFooterActions[0].trigger()
        tryCompare(App.profile, "cfgId", target, 5000)
        compare(App.profile.cfgId, target)
        verify(!App.profile.dirty)
    }

    function test_library_dialog_shows_offline_and_controller_actions() {
        let page = createTemporaryObject(controller, suite)
        waitForRendering(page)
        findChild(page, "openProfileLibrary").clicked()
        let dialog = findChild(page, "profileLibraryDialog")
        tryCompare(dialog, "visible", true)
        tryCompare(App.library, "busy", false, 5000)
        verify(findChild(dialog.contentItem, "libraryImport").enabled)
        verify(findChild(dialog.contentItem, "libraryBackup").enabled)
        dialog.close()
    }

    function test_profiles_switch_and_save_without_legacy_actions() {
        let page = createTemporaryObject(controller, suite);
        verify(page);
        waitForRendering(page);
        verify(!findChild(page, "profileName"));
        verify(!findChild(page, "switchCopyButton"));
        verify(!findChild(page, "backupButton"));
        verify(!findChild(page, "resetAllButton"));
        let seen = Fixture.profileReads;
        mouseClick(findChild(page, "profileSlot2"));
        let prompt = findChild(page, "discardProfileDialog");
        tryCompare(prompt, "visible", true);
        verify(prompt.subtitle.includes("recovery backup"));
        compare(prompt.customFooterActions[0].text, "Switch profile");
        prompt.customFooterActions[0].trigger();
        tryVerify(() => Fixture.profileReads > seen, 5000);
        // Switching can complete before the modal finishes closing.
        tryCompare(prompt, "visible", false);
        compare(Fixture.nativeSlot, 2);
        compare(App.profile.cfgId, 2);
        let save = findChild(page, "saveButton");
        compare(save.text, "Save profile");
        verify(save.enabled);
        mouseClick(save);
        let write = findChild(page, "nativeWriteDialog");
        tryCompare(write, "visible", true);
        verify(write.customFooterActions[0].enabled);
        write.customFooterActions[0].trigger();
        tryVerify(() => Fixture.nativeSaveCount() === 1, 5000);
    }

    function test_lighting_uses_native_effects_and_apply_save() {
        let page = createTemporaryObject(lighting, suite);
        verify(page);
        waitForRendering(page);
        compare(App.lighting.effectNames.length, 6);
        let combo = findChild(page, "effectCombo");
        combo.currentIndex = 2;
        combo.activated(2);
        compare(App.lighting.colours.allowed, 8);
        findChild(page, "brightness").moved(37);
        findChild(page, "speed").moved(61);
        verify(App.lighting.dirty);
        mouseClick(findChild(page, "lightingApplyButton"));
        findChild(page, "nativeWriteDialog").customFooterActions[0].trigger();
        tryCompare(App.lighting, "dirty", false, 5000);
        compare(Fixture.nativeLighting.base.mode, 2);
        compare(Fixture.nativeLighting.base.config.brightness, 37);
        compare(Fixture.nativeLighting.base.config.speed, 61);
        compare(findChild(page, "lightingSaveButton").text, "Save applied changes");
        // A fast mock can finish before the modal Apply dialog has closed.
        tryCompare(findChild(page, "nativeWriteDialog"), "visible", false);
        mouseClick(findChild(page, "lightingSaveButton"));
        verify(findChild(page, "nativeWriteDialog").review > 0);
        findChild(page, "nativeWriteDialog").customFooterActions[0].trigger();
        tryCompare(App.lighting, "saveNeeded", false, 5000);
        compare(Fixture.nativeSaveCount(), 1);
    }

    function choose(page, name, index) {
        let control = findChild(page, name);
        verify(control, name);
        control.currentIndex = index;
        control.activated(index);
    }

    function number(page, name, value) {
        let control = findChild(page, name);
        verify(control, name);
        control.value = value;
        control.valueModified();
        verify(!control.wheelEnabled);
    }

    function test_analog_response_and_zone_apply_data() {
        return [{tag: "stick", stick: true}, {tag: "trigger", stick: false}];
    }

    function test_analog_response_and_zone_apply(data) {
        let page = createTemporaryObject(data.stick ? sticks : triggers, suite);
        verify(page);
        waitForRendering(page);
        let editor = data.stick ? App.profile.nativeSticks : App.profile.nativeTriggers;
        verify(findChild(page, "nativeAnalogSide").visible);
        verify(!findChild(page, data.stick ? "leftStick" : "leftTrigger"));
        verify(!App.profile.dirty);
        choose(page, "nativeAnalogSide", 1);
        number(page, "nativeCurveX0", 20);
        number(page, "nativeCurveY1", 240);
        choose(page, "nativeMidpointCount", 2);
        number(page, "nativeCurveY1", 70);
        number(page, "nativeCurveY2", 210);
        compare(editor.nodes[0].x, 20);
        compare(editor.nodes[3].y, 240);
        if (data.stick) {
            findChild(page, "nativeInvertX").moved(true);
            findChild(page, "nativeCircular").moved(false);
        } else {
            verify(!findChild(page, "nativeCircular").visible);
        }
        choose(page, "nativeZoneLayer", 2);
        verify(findChild(page, "nativeZoneCreateLayer").visible);
        findChild(page, "nativeZoneCreateLayer").clicked();
        findChild(page, "nativeAddZone").clicked();
        number(page, "nativeZoneStart", 90);
        number(page, "nativeZoneStop", 200);
        if (data.stick) {
            choose(page, "nativeZoneAngle", 1);
            choose(page, "nativeZoneDirection", 5);
        }
        choose(page, "nativeFieldChoice0", 1); // B
        findChild(page, "applyButton").clicked();
        findChild(page, "nativeWriteDialog").customFooterActions[0].trigger();
        tryCompare(App.profile, "writing", false, 5000);
        compare(App.profile.dirty, false);
        let stored = Fixture.nativeAnalog(data.stick ? "stick" : "trigger", "right", 2);
        compare(stored.response.curve.start[0], 20);
        compare(stored.response.curve.end[1], 240);
        compare(stored.response.curve.points[0][1], 70);
        compare(stored.response.curve.points[1][1], 210);
        let zones = data.stick ? stored.zones.zones : stored.zones;
        compare(zones.length, 1);
        compare(zones[0].start, 90);
        compare(zones[0].stop, 200);
        compare(zones[0].target.id, "b");
        if (data.stick) {
            compare(stored.response.invert_x, true);
            compare(stored.response.circular, false);
            compare(zones[0].dir, "up_right");
            compare(stored.zones.angle_mode, "8way");
        }
        findChild(page, "saveButton").clicked();
        findChild(page, "nativeWriteDialog").customFooterActions[0].trigger();
        tryVerify(() => Fixture.nativeSaveCount() === 1, 5000);
        choose(page, "nativeAnalogSide", 0);
        compare(editor.nodes[0].x, 0);
        compare(editor.zoneNames.length, 0);
        choose(page, "nativeAnalogSide", 1);
        findChild(page, "nativeClearZones").clicked();
        compare(editor.zoneNames.length, 0);
        compare(editor.nodes[0].x, 20);
    }

    function test_analog_controls_follow_external_model_updates() {
        let page = createTemporaryObject(sticks, suite);
        verify(page);
        waitForRendering(page);
        let editor = App.profile.nativeSticks;
        choose(page, "nativeResponsePreset", 3);
        compare(findChild(page, "nativeResponsePreset").currentIndex, 0);
        verify(!App.profile.dirty);
        number(page, "nativeCurveX0", 30);
        editor.side = 1;
        compare(findChild(page, "nativeCurveX0").value, 0);
        editor.side = 0;
        compare(findChild(page, "nativeCurveX0").value, 30);
        findChild(page, "nativeInvertY").moved(true);
        editor.invertY = false;
        compare(findChild(page, "nativeInvertY").checked, false);
        editor.layer = 3;
        verify(!editor.layerExists);
        App.profile.nativeButtons.layer = 3;
        App.profile.nativeButtons.createLayer();
        verify(!findChild(page, "nativeZoneCreateLayer").visible);
        verify(findChild(page, "nativeAddZone").enabled);
        editor.addZone();
        choose(page, "nativeZoneTarget", 7); // No macro exists.
        verify(findChild(page, "nativeAnalogError").visible);
        compare(editor.target, 0);
        compare(findChild(page, "nativeZoneTarget").currentIndex, 0);
    }

    function test_analog_keyboard_and_wheel_keep_model_bindings() {
        let page = createTemporaryObject(sticks, suite);
        verify(page);
        waitForRendering(page);
        let spin = findChild(page, "nativeCurveX0");
        let flickable = page.flickable;
        let offset = spin.mapToItem(flickable.contentItem, 0, 0).y;
        flickable.contentY = Math.max(0, offset - flickable.height / 2);
        wait(50);
        mouseClick(spin.contentItem);
        keyClick(Qt.Key_A, Qt.ControlModifier);
        keyClick(Qt.Key_3);
        keyClick(Qt.Key_0);
        keyClick(Qt.Key_Return);
        compare(App.profile.nativeSticks.nodes[0].x, 30);
        App.profile.nativeSticks.side = 1;
        compare(spin.value, 0);
        App.profile.nativeSticks.side = 0;
        compare(spin.value, 30);
        const before = flickable.contentY;
        const where = spin.mapToItem(flickable, spin.width / 2, spin.height / 2);
        verify(where.y > 0 && where.y < flickable.height);
        mouseWheel(flickable, where.x, where.y, 0, 120);
        compare(App.profile.nativeSticks.nodes[0].x, 30);
        tryVerify(() => flickable.contentY < before, 2000);
    }

    Component { id: legacyTriggers; TriggersPage { anchors.fill: parent } }
    function test_retired_native_page_cannot_edit_the_new_legacy_selection() {
        let page = createTemporaryObject(triggers, suite);
        verify(page);
        waitForRendering(page);
        verify(findChild(page, "nativeAnalogSide").visible);
        Fixture.useLegacy();
        tryCompare(App.profile, "loaded", true, 5000);
        waitForRendering(page);
        verify(!page.controller.active);
        verify(!findChild(page, "saveButton").enabled);
        verify(!findChild(page, "leftTrigger"));
        let legacy = createTemporaryObject(legacyTriggers, suite);
        waitForRendering(legacy);
        verify(findChild(legacy, "leftTrigger").visible);
        verify(findChild(legacy, "rightTrigger").visible);
        legacy.visible = false;
        Fixture.useApex6();
        tryCompare(App.profile, "loaded", true, 5000);
        waitForRendering(page);
        verify(findChild(page, "nativeAnalogSide").visible);
        verify(!findChild(page, "leftTrigger"));
        verify(!App.profile.dirty);
    }

    function test_buttons_layer_and_hold_shift_apply() {
        let page = createTemporaryObject(buttons, suite);
        verify(page);
        waitForRendering(page);
        verify(!App.profile.dirty); // Constructing the controls must not edit.
        choose(page, "nativeLayer", 1);
        verify(findChild(page, "nativeCreateLayer").visible);
        mouseClick(findChild(page, "nativeCreateLayer"));
        verify(App.profile.nativeButtons.layerExists);
        choose(page, "nativeSource", 0);
        findChild(page, "nativeAddAction").clicked();
        choose(page, "nativeFieldChoice0", 3); // Shift A -> Y
        choose(page, "nativeLayer", 0);
        choose(page, "nativeSource", 17); // M4
        findChild(page, "nativeAddAction").clicked();
        choose(page, "nativeTarget", 5); // Hold Shift
        compare(App.profile.nativeButtons.fields[0].choices.length, 2);
        compare(App.profile.nativeButtons.fields[0].selected, 1);
        let apply = findChild(page, "applyButton");
        verify(apply.visible && apply.enabled);
        mouseClick(apply);
        findChild(page, "nativeWriteDialog").customFooterActions[0].trigger();
        tryCompare(App.profile, "writing", false, 5000);
        compare(App.profile.dirty, false);
        compare(Fixture.nativeActions(0, "m4")[0].target.type, "layer_hold");
        compare(Fixture.nativeActions(0, "m4")[0].target.layer_id, 1);
        compare(Fixture.nativeActions(1, "a")[0].target.id, "y");
        // A fast mock can finish before the modal Apply dialog has closed.
        tryCompare(findChild(page, "nativeWriteDialog"), "visible", false);
        mouseClick(findChild(page, "saveButton"));
        verify(findChild(page, "nativeWriteDialog").review > 0);
        findChild(page, "nativeWriteDialog").customFooterActions[0].trigger();
        tryCompare(App.profile, "writing", false, 5000);
        compare(Fixture.nativeSaveCount(), 1);
    }

    function test_buttons_action_parameters_and_press_timing() {
        let page = createTemporaryObject(buttons, suite);
        verify(page);
        waitForRendering(page);
        findChild(page, "nativeAddAction").clicked();
        choose(page, "nativeActivator", 2); // Long press
        choose(page, "nativeTarget", 4); // Turbo
        choose(page, "nativeFieldChoice0", 1); // B
        let interval = findChild(page, "nativeFieldValue1");
        interval.value = 170;
        interval.valueModified();
        let timing = findChild(page, "nativeLongPress");
        timing.value = 750;
        timing.valueModified();
        compare(App.profile.nativeButtons.longPress, 750);
        verify(!interval.wheelEnabled);
        verify(!timing.wheelEnabled);
        choose(page, "nativeTarget", 7); // No macros: retain the existing action.
        verify(findChild(page, "nativeMappingError").visible);
        compare(App.profile.nativeButtons.target, 4);
        findChild(page, "applyButton").clicked();
        findChild(page, "nativeWriteDialog").customFooterActions[0].trigger();
        tryCompare(App.profile, "writing", false, 5000);
        compare(App.profile.dirty, false);
        let stored = Fixture.nativeActions(0, "a")[0];
        compare(stored.type, "timing_long");
        compare(stored.target.button_id, "b");
        compare(stored.target.turbo_interval_10ms, 17);
        findChild(page, "nativeRemoveAction").clicked();
        compare(App.profile.nativeButtons.actionNames.length, 0);
        verify(App.profile.nativeButtons.bindingState.indexOf("Empty override") >= 0);
        findChild(page, "nativeResetButton").clicked();
        compare(App.profile.nativeButtons.bindingState, "No override in this layer.");
    }
}
