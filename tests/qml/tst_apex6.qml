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

    Component { id: controller; Gpa6Page { anchors.fill: parent; controller: App.profile.gpa6Controller; sectionId: "controller"; label: "Controller" } }
    Component { id: settings; Gpa6Page { anchors.fill: parent; controller: App.profile.gpa6Controller; sectionId: "device"; label: "Device" } }
    Component { id: lighting; Gpa6Page { anchors.fill: parent; controller: App.profile.gpa6Controller; sectionId: "lighting"; label: "Lighting" } }
    Component { id: buttons; Gpa6Page { anchors.fill: parent; controller: App.profile.gpa6Controller; sectionId: "buttons"; label: "Buttons" } }
    Component { id: sticks; Gpa6Page { anchors.fill: parent; controller: App.profile.gpa6Controller; sectionId: "sticks"; label: "Sticks" } }
    Component { id: triggers; Gpa6Page { anchors.fill: parent; controller: App.profile.gpa6Controller; sectionId: "triggers"; label: "Triggers" } }

    function init() {
        failOnWarning(/.*/);
        Fixture.useApex6();
        tryCompare(App.profile, "loaded", true, 5000);
        tryCompare(App.settings, "loaded", true, 5000);
        tryCompare(App.lighting, "loaded", true, 5000);
        verify(App.profile.gpa6Controller.active);
    }

    function cleanup() {
        Fixture.useLegacy();
        tryCompare(App.profile, "loaded", true, 5000);
        tryCompare(App.settings, "loaded", true, 5000);
        tryCompare(App.lighting, "loaded", true, 5000);
        verify(!App.profile.gpa6Controller.active);
    }

    function test_settings_write_gpa6_values() {
        let page = createTemporaryObject(settings, suite);
        verify(page);
        waitForRendering(page);
        verify(!findChild(page, "sensitivityCombo"));
        verify(!findChild(page, "stickDebounceToggle"));
        verify(findChild(page, "reportRateCombo").visible);
        verify(findChild(page, "autoCalibrationToggle").enabled);
        let toggle = findChild(page, "quickSwitchToggle");
        let seen = Fixture.settingsReads;
        mouseClick(toggle);
        verify(!toggle.enabled);
        verify(findChild(page, "mappingSwitchToggle").enabled);
        tryVerify(() => Fixture.settingsReads > seen, 5000);
        tryVerify(() => Fixture.gpa6Settings.quick_switch === false, 5000);
        tryCompare(toggle, "enabled", true, 5000);
        let resolution = findChild(page, "precisionCombo");
        seen = Fixture.settingsReads;
        resolution.currentIndex = 1;
        resolution.activated(1);
        tryVerify(() => Fixture.settingsReads > seen, 5000);
        tryVerify(() => Fixture.gpa6Settings.stick_resolution === 9, 5000);
        let rate = findChild(page, "reportRateCombo");
        seen = Fixture.settingsReads;
        rate.currentIndex = 0;
        rate.activated(0);
        tryVerify(() => Fixture.settingsReads > seen, 5000);
        tryVerify(() => Fixture.gpa6Settings.usb_report_rate_hz === 125, 5000);
    }

    function test_controller_rows_share_the_profile_column() {
        let page = createTemporaryObject(controller, suite)
        waitForRendering(page)
        compare(findChild(page, "gpa6Identity").description, App.devices.pad)
        verify(findChild(page, "batteryRow").description.length > 0)
        const slot = findChild(page, "profileSlot0")
        verify(slot.width > 0)
        for (const name of ["gpa6Read", "profileSlot3", "gpa6Backup", "gpa6Restore", "openProfileLibrary"]) {
            const row = findChild(page, name)
            verify(row.visible, name)
            compare(row.mapToItem(page, 0, 0).x, slot.mapToItem(page, 0, 0).x, name)
            compare(row.width, slot.width, name)
        }
    }

    function test_dirty_slot_switch_waits_for_confirmation() {
        let page = createTemporaryObject(controller, suite)
        waitForRendering(page)
        let current = App.profile.cfgId
        let target = (current + 1) % 4
        App.profile.gpa6Buttons.addAction()
        verify(App.profile.dirty)
        mouseClick(findChild(page, "profileSlot" + target))
        let prompt = findChild(page, "discardProfileDialog")
        tryCompare(prompt, "visible", true)
        compare(prompt.subtitle, "Unapplied edits to profile " + (current + 1) + " will be discarded.")
        compare(prompt.customFooterActions[0].text, "Discard and switch")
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
        findChild(dialog.contentItem, "libraryBackupName").forceActiveFocus()
        keyClick(Qt.Key_Escape)
        tryCompare(dialog, "visible", false)
    }

    function test_profiles_switch_and_save_without_legacy_actions() {
        let page = createTemporaryObject(controller, suite);
        verify(page);
        waitForRendering(page);
        verify(!findChild(page, "profileName"));
        verify(!findChild(page, "switchCopyButton"));
        verify(!findChild(page, "backupButton"));
        verify(!findChild(page, "resetAllButton"));
        mouseClick(findChild(page, "profileSlot2"));
        let prompt = findChild(page, "discardProfileDialog");
        verify(!prompt.visible);
        tryCompare(App.profile, "cfgId", 2, 5000);
        compare(App.profile.gpa6Controller.message, "");
        compare(Fixture.gpa6Slot, 2);
        let save = findChild(page, "saveButton");
        const force = findChild(page, "forceWriteCheckBox");
        verify(!findChild(page, "applyButton"));
        compare(force.text, "Force write");
        verify(!force.checked);
        verify(force.Accessible.description.includes("turn off the controller too soon"));
        compare(save.text, "Save profile");
        verify(!save.enabled);
        mouseClick(force);
        verify(force.checked && !save.enabled);
        save.clicked();
        verify(!App.profile.writing);
        compare(Fixture.gpa6SaveCount(), 0);
        App.profile.gpa6Buttons.addAction();
        verify(save.enabled);
        mouseClick(save);
        tryCompare(App.profile, "dirty", false, 5000);
        compare(Fixture.gpa6SaveCount(), 1);
        verify(!save.enabled);
        compare(findChild(page, "gpa6FooterMessage").text, "");
        compare(findChild(page, "profileHint").text, "Profile 3");
    }

    function test_lighting_save_and_optional_force_write() {
        let page = createTemporaryObject(lighting, suite);
        verify(page);
        waitForRendering(page);
        compare(App.lighting.effectNames.length, 6);
        let save = findChild(page, "lightingSaveButton");
        const force = findChild(page, "forceWriteCheckBox");
        compare(save.text, "Save lighting");
        verify(!findChild(page, "lightingApplyButton"));
        verify(!force.checked);
        verify(!save.enabled);
        let combo = findChild(page, "effectCombo");
        combo.currentIndex = 2;
        combo.activated(2);
        compare(App.lighting.colours.allowed, 8);
        findChild(page, "brightness").moved(37);
        findChild(page, "speed").moved(61);
        verify(App.lighting.dirty);
        verify(save.enabled);
        mouseClick(save);
        tryCompare(App.lighting, "dirty", false, 5000);
        compare(Fixture.gpa6Lighting.base.mode, 2);
        compare(Fixture.gpa6Lighting.base.config.brightness, 37);
        compare(Fixture.gpa6Lighting.base.config.speed, 61);
        compare(Fixture.gpa6SaveCount(), 0);
        verify(!save.enabled);
        compare(findChild(page, "lightingHint").text, "Profile 1");
        mouseClick(force);
        verify(force.checked && save.enabled);
        compare(Fixture.gpa6SaveCount(), 0);
        mouseClick(save);
        tryCompare(App.lighting, "saveNeeded", false, 5000);
        compare(Fixture.gpa6SaveCount(), 1);
        verify(!save.enabled);
        compare(findChild(page, "lightingHint").text, "Profile 1");
        findChild(page, "brightness").moved(43);
        mouseClick(save);
        tryCompare(App.lighting, "dirty", false, 5000);
        compare(Fixture.gpa6Lighting.base.config.brightness, 43);
        compare(Fixture.gpa6SaveCount(), 2);
    }

    function test_save_respects_the_other_editors_draft() {
        const profile = createTemporaryObject(buttons, suite);
        const lights = createTemporaryObject(lighting, suite);
        const save = findChild(profile, "saveButton");
        const saveLights = findChild(lights, "lightingSaveButton");
        App.lighting.effect = 2;
        verify(saveLights.enabled && !save.enabled);
        saveLights.clicked();
        tryCompare(App.lighting, "saveNeeded", true, 5000);
        verify(!save.enabled && !saveLights.enabled);
        findChild(profile, "forceWriteCheckBox").click();
        verify(findChild(lights, "forceWriteCheckBox").checked);
        verify(save.enabled && saveLights.enabled);
        App.lighting.effect = 3;
        save.clicked();
        tryCompare(App.lighting, "saveNeeded", false, 5000);
        compare(Fixture.gpa6SaveCount(), 1);
        compare(Fixture.gpa6Lighting.base.mode, 2);
        verify(App.lighting.dirty && saveLights.enabled && !save.enabled);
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
        let editor = data.stick ? App.profile.gpa6Sticks : App.profile.gpa6Triggers;
        verify(findChild(page, "gpa6AnalogSide").visible);
        verify(!findChild(page, data.stick ? "leftStick" : "leftTrigger"));
        verify(!App.profile.dirty);
        choose(page, "gpa6AnalogSide", 1);
        number(page, "gpa6CurveX0", 20);
        number(page, "gpa6CurveY1", 240);
        choose(page, "gpa6MidpointCount", 2);
        number(page, "gpa6CurveY1", 70);
        number(page, "gpa6CurveY2", 210);
        compare(editor.nodes[0].x, 20);
        compare(editor.nodes[3].y, 240);
        if (data.stick) {
            findChild(page, "gpa6InvertX").moved(true);
            findChild(page, "gpa6Circular").moved(false);
        } else {
            verify(!findChild(page, "gpa6Circular").visible);
        }
        choose(page, "gpa6ZoneLayer", 2);
        verify(findChild(page, "gpa6ZoneCreateLayer").visible);
        findChild(page, "gpa6ZoneCreateLayer").clicked();
        findChild(page, "gpa6AddZone").clicked();
        number(page, "gpa6ZoneStart", 90);
        number(page, "gpa6ZoneStop", 200);
        if (data.stick) {
            choose(page, "gpa6ZoneAngle", 1);
            choose(page, "gpa6ZoneDirection", 5);
        }
        choose(page, "gpa6FieldChoice0", 1); // B
        findChild(page, "saveButton").clicked();
        tryCompare(App.profile, "writing", false, 5000);
        compare(App.profile.dirty, false);
        let stored = Fixture.gpa6Analog(data.stick ? "stick" : "trigger", "right", 2);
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
        findChild(page, "forceWriteCheckBox").click();
        findChild(page, "saveButton").clicked();
        tryVerify(() => Fixture.gpa6SaveCount() === 1, 5000);
        choose(page, "gpa6AnalogSide", 0);
        compare(editor.nodes[0].x, 0);
        compare(editor.zoneNames.length, 0);
        choose(page, "gpa6AnalogSide", 1);
        findChild(page, "gpa6ClearZones").clicked();
        compare(editor.zoneNames.length, 0);
        compare(editor.nodes[0].x, 20);
    }

    function test_analog_controls_follow_external_model_updates() {
        let page = createTemporaryObject(sticks, suite);
        verify(page);
        waitForRendering(page);
        let editor = App.profile.gpa6Sticks;
        choose(page, "gpa6ResponsePreset", 3);
        compare(findChild(page, "gpa6ResponsePreset").currentIndex, 0);
        verify(!App.profile.dirty);
        number(page, "gpa6CurveX0", 30);
        editor.side = 1;
        compare(findChild(page, "gpa6CurveX0").value, 0);
        editor.side = 0;
        compare(findChild(page, "gpa6CurveX0").value, 30);
        findChild(page, "gpa6InvertY").moved(true);
        editor.invertY = false;
        compare(findChild(page, "gpa6InvertY").checked, false);
        editor.layer = 3;
        verify(!editor.layerExists);
        App.profile.gpa6Buttons.layer = 3;
        App.profile.gpa6Buttons.createLayer();
        verify(!findChild(page, "gpa6ZoneCreateLayer").visible);
        verify(findChild(page, "gpa6AddZone").enabled);
        editor.addZone();
        choose(page, "gpa6ZoneTarget", 7); // No macro exists.
        verify(findChild(page, "gpa6AnalogError").visible);
        compare(editor.target, 0);
        compare(findChild(page, "gpa6ZoneTarget").currentIndex, 0);
    }

    function test_analog_keyboard_and_wheel_keep_model_bindings() {
        let page = createTemporaryObject(sticks, suite);
        verify(page);
        waitForRendering(page);
        let spin = findChild(page, "gpa6CurveX0");
        let flickable = page.flickable;
        let offset = spin.mapToItem(flickable.contentItem, 0, 0).y;
        flickable.contentY = Math.max(0, offset - flickable.height / 2);
        wait(50);
        mouseClick(spin.contentItem);
        keyClick(Qt.Key_A, Qt.ControlModifier);
        keyClick(Qt.Key_3);
        keyClick(Qt.Key_0);
        keyClick(Qt.Key_Return);
        compare(App.profile.gpa6Sticks.nodes[0].x, 30);
        App.profile.gpa6Sticks.side = 1;
        compare(spin.value, 0);
        App.profile.gpa6Sticks.side = 0;
        compare(spin.value, 30);
        const before = flickable.contentY;
        const where = spin.mapToItem(flickable, spin.width / 2, spin.height / 2);
        verify(where.y > 0 && where.y < flickable.height);
        mouseWheel(flickable, where.x, where.y, 0, 120);
        compare(App.profile.gpa6Sticks.nodes[0].x, 30);
        tryVerify(() => flickable.contentY < before, 2000);
    }

    Component { id: legacyTriggers; TriggersPage { anchors.fill: parent } }
    function test_retired_gpa6_page_cannot_edit_the_new_legacy_selection() {
        let page = createTemporaryObject(triggers, suite);
        verify(page);
        waitForRendering(page);
        verify(findChild(page, "gpa6AnalogSide").visible);
        const force = findChild(page, "forceWriteCheckBox");
        mouseClick(force);
        verify(force.checked);
        Fixture.useLegacy();
        tryCompare(App.profile, "loaded", true, 5000);
        waitForRendering(page);
        verify(!page.controller.active);
        verify(!findChild(page, "saveButton").enabled);
        verify(!findChild(page, "leftTrigger"));
        let legacy = createTemporaryObject(legacyTriggers, suite);
        waitForRendering(legacy);
        verify(!findChild(legacy, "forceWriteCheckBox"));
        verify(findChild(legacy, "leftTrigger").visible);
        verify(findChild(legacy, "rightTrigger").visible);
        legacy.visible = false;
        Fixture.useApex6();
        tryCompare(App.profile, "loaded", true, 5000);
        waitForRendering(page);
        verify(!force.checked);
        verify(findChild(page, "gpa6AnalogSide").visible);
        verify(!findChild(page, "leftTrigger"));
        verify(!App.profile.dirty);
    }

    function test_buttons_layer_and_hold_shift_apply() {
        let page = createTemporaryObject(buttons, suite);
        verify(page);
        waitForRendering(page);
        const source = findChild(page, "gpa6Source");
        compare(source.description, "");
        verify(!App.profile.dirty); // Constructing the controls must not edit.
        choose(page, "gpa6Layer", 1);
        verify(findChild(page, "gpa6CreateLayer").visible);
        mouseClick(findChild(page, "gpa6CreateLayer"));
        verify(App.profile.gpa6Buttons.layerExists);
        choose(page, "gpa6Source", 0);
        findChild(page, "gpa6AddAction").clicked();
        choose(page, "gpa6FieldChoice0", 3); // Shift A -> Y
        compare(source.description, "1 override · A");
        compare(source.model[0], "A → Y");
        choose(page, "gpa6Layer", 0);
        compare(source.description, "");
        compare(source.model[0], "A");
        choose(page, "gpa6Source", 17); // M4
        findChild(page, "gpa6AddAction").clicked();
        compare(source.currentIndex, 17);
        compare(source.model[17], "M4 → A");
        choose(page, "gpa6Target", 5); // Hold Shift
        compare(source.currentIndex, 17);
        compare(source.model[17], "M4 → Hold Shift layer 1");
        compare(App.profile.gpa6Buttons.fields[0].choices.length, 2);
        compare(App.profile.gpa6Buttons.fields[0].selected, 1);
        let save = findChild(page, "saveButton");
        verify(save.visible && save.enabled);
        mouseClick(save);
        tryCompare(App.profile, "writing", false, 5000);
        compare(App.profile.dirty, false);
        compare(Fixture.gpa6Actions(0, "m4")[0].target.type, "layer_hold");
        compare(Fixture.gpa6Actions(0, "m4")[0].target.layer_id, 1);
        compare(Fixture.gpa6Actions(1, "a")[0].target.id, "y");
        compare(source.description, "1 override · M4");
        choose(page, "gpa6Source", 1);
        compare(source.model[17], "M4 → Hold Shift layer 1");
        verify(!App.profile.dirty);
        verify(!save.enabled);
        compare(Fixture.gpa6SaveCount(), 0);
        mouseClick(findChild(page, "forceWriteCheckBox"));
        verify(save.enabled);
        mouseClick(save);
        tryCompare(App.profile, "writing", false, 5000);
        compare(Fixture.gpa6SaveCount(), 1);
        verify(!findChild(page, "saveButton").enabled);
    }

    function test_keyboard_capture_is_scoped_to_one_action() {
        const page = createTemporaryObject(buttons, suite);
        const editor = App.profile.gpa6Buttons;
        const m1 = editor.sourceNames.indexOf("M1");
        choose(page, "gpa6Source", m1);
        findChild(page, "gpa6AddAction").clicked();
        choose(page, "gpa6Target", editor.targetNames.indexOf("Keyboard key"));
        waitForRendering(page, 100);
        const capture = findChild(page, "gpa6CaptureKey");
        const key = findChild(page, "gpa6ChooseKey");
        mouseClick(capture);
        keyClick(Qt.Key_Shift);
        compare(editor.fields[0].value, 0);
        compare(editor.fields[1].value, 2);
        compare(editor.sourceLabels[m1], "M1 → Keyboard · Left Shift");
        mouseClick(capture);
        keyClick(Qt.Key_Tab);
        compare(key.text, "Tab");
        compare(editor.fields[1].value, 0);
        mouseClick(capture);
        keyClick(Qt.Key_A, Qt.ShiftModifier);
        compare(editor.sourceLabels[m1], "M1 → Keyboard · Left Shift + A");
        findChild(page, "forceWriteCheckBox").click();
        mouseClick(findChild(page, "saveButton"));
        tryCompare(App.profile, "writing", false, 5000);
        compare(Fixture.gpa6SaveCount(), 1);
        const stored = Fixture.gpa6Actions(0, "m1")[0].target;
        compare(stored.key_id, 4);
        compare(stored.modifier, 2);
        App.reload();
        tryCompare(App.profile.gpa6Controller, "busy", false, 5000);
        choose(page, "gpa6Source", m1);
        compare(key.text, "A");
        verify(findChild(page, "gpa6Modifier1").checked);
        compare(findChild(page, "gpa6Source").currentText, "M1 → Keyboard · Left Shift + A");
        mouseClick(capture);
        keyPress(Qt.Key_Control);
        verify(capture.listening);
        choose(page, "gpa6Source", 0);
        keyRelease(Qt.Key_Control);
        verify(!capture.listening);
        choose(page, "gpa6Source", m1);
        compare(editor.fields[1].value, 2);
        verify(!App.profile.dirty);
    }

    function test_buttons_action_parameters_and_press_timing() {
        let page = createTemporaryObject(buttons, suite);
        verify(page);
        waitForRendering(page);
        findChild(page, "gpa6AddAction").clicked();
        choose(page, "gpa6Activator", 2); // Long press
        choose(page, "gpa6Target", 4); // Turbo
        choose(page, "gpa6FieldChoice0", 1); // B
        const source = findChild(page, "gpa6Source");
        compare(source.model[0], "A · Long press → Turbo B");
        let interval = findChild(page, "gpa6FieldValue1");
        interval.value = 170;
        interval.valueModified();
        let timing = findChild(page, "gpa6LongPress");
        timing.value = 750;
        timing.valueModified();
        compare(App.profile.gpa6Buttons.longPress, 750);
        verify(!interval.wheelEnabled);
        verify(!timing.wheelEnabled);
        choose(page, "gpa6Target", 7); // No macros: retain the existing action.
        verify(findChild(page, "gpa6MappingError").visible);
        compare(App.profile.gpa6Buttons.target, 4);
        findChild(page, "saveButton").clicked();
        tryCompare(App.profile, "writing", false, 5000);
        compare(App.profile.dirty, false);
        let stored = Fixture.gpa6Actions(0, "a")[0];
        compare(stored.type, "timing_long");
        compare(stored.target.button_id, "b");
        compare(stored.target.turbo_interval_10ms, 17);
        findChild(page, "gpa6RemoveAction").clicked();
        compare(App.profile.gpa6Buttons.actionNames.length, 0);
        verify(App.profile.gpa6Buttons.bindingState.indexOf("Empty override") >= 0);
        compare(source.model[0], "A → No actions");
        findChild(page, "gpa6ResetButton").clicked();
        compare(source.model[0], "A");
        compare(source.description, "");
        compare(App.profile.gpa6Buttons.bindingState, "No override in this layer.");
    }
}
