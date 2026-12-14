// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtTest
import OpenFlydigi
import "../../gui/qml/pages"

TestCase {
    id: suite
    name: "Apex6Macros"
    when: windowShown
    width: 950
    height: 850
    visible: true

    Component { id: macros; Gpa6Page { anchors.fill: parent; controller: App.profile.gpa6Controller; sectionId: "macros"; label: "Macros" } }
    Component { id: buttons; Gpa6Page { anchors.fill: parent; controller: App.profile.gpa6Controller; sectionId: "buttons"; label: "Buttons" } }

    Component { id: legacyMacros; MacrosPage { anchors.fill: parent } }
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

    function number(page, name, value) {
        let control = findChild(page, name);
        verify(control, name);
        control.value = value;
        control.valueModified();
        verify(!control.wheelEnabled);
    }

    function test_author_edit_bind_apply_save_delete() {
        let page = createTemporaryObject(macros, suite);
        verify(page);
        waitForRendering(page);
        verify(!App.profile.dirty);
        let record = findChild(page, "recordAction");
        verify(record.visible && record.enabled);
        record.trigger();
        tryCompare(findChild(page, "recordDialog"), "opened", true);
        verify(!findChild(page, "macroKeyPicker"));
        findChild(page, "recordCancelAction").trigger();
        verify(!findChild(page, "buildAction"));
        findChild(page, "gpa6MacroCreate").clicked();
        let editor = App.profile.gpa6Macros;
        compare(editor.macroId, 0);
        compare(editor.stepCount, 2);
        let field = findChild(page, "gpa6MacroName");
        field.text = "Combo";
        field.textEdited();
        choose(page, "gpa6MacroMode", 2);
        number(page, "gpa6MacroInterval", 123);
        choose(page, "gpa6FieldChoice0", 1); // Press B, release A is invalid.
        verify(findChild(page, "gpa6MacroValidation").visible);
        verify(!findChild(page, "applyButton").enabled);
        verify(!findChild(page, "saveButton").enabled);
        verify(!findChild(page, "gpa6MacroCommit").enabled);
        verify(!findChild(page, "gpa6MacroLayer").enabled);
        choose(page, "gpa6MacroStep", 1);
        choose(page, "gpa6FieldChoice0", 1);
        number(page, "gpa6MacroDelay", 75);
        compare(editor.validation, "");
        findChild(page, "gpa6MacroCommit").clicked();
        verify(!editor.draftDirty);
        let binding = createTemporaryObject(buttons, suite);
        waitForRendering(binding);
        findChild(binding, "gpa6AddAction").clicked();
        choose(binding, "gpa6Target", 7);
        compare(App.profile.gpa6Buttons.fields[0].choices[0], "0 · Combo");
        findChild(binding, "applyButton").clicked();
        findChild(binding, "gpa6WriteDialog").customFooterActions[0].trigger();
        tryCompare(App.profile, "writing", false, 5000);
        compare(App.profile.dirty, false);
        let stored = Fixture.gpa6Macros(0)[0];
        compare(stored.name, "Combo");
        compare(stored.type, "press_loop_wait");
        compare(stored.interval, 123);
        compare(stored.steps[0].key, "b");
        compare(stored.steps[1].delay, 75);
        compare(Fixture.gpa6Actions(0, "a")[0].target.macro_id, 0);
        findChild(binding, "saveButton").clicked();
        findChild(binding, "gpa6WriteDialog").customFooterActions[0].trigger();
        tryVerify(() => Fixture.gpa6SaveCount() === 1, 5000);
        tryCompare(App.profile, "writing", false, 5000);
        binding.destroy();
        findChild(page, "gpa6MacroDelete").clicked();
        compare(editor.macroId, -1);
        compare(App.profile.gpa6Buttons.actionNames.length, 0);
        findChild(page, "applyButton").clicked();
        findChild(page, "gpa6WriteDialog").customFooterActions[0].trigger();
        tryCompare(App.profile, "writing", false, 5000);
        compare(Fixture.gpa6Macros(0).length, 0);
        compare(Fixture.gpa6Actions(0, "a").length, 0);
    }

    function test_step_controls_layers_copy_and_discard() {
        let page = createTemporaryObject(macros, suite);
        verify(page);
        waitForRendering(page);
        choose(page, "gpa6MacroLayer", 2);
        findChild(page, "gpa6MacroCreateLayer").clicked();
        number(page, "gpa6MacroNewId", 7);
        findChild(page, "gpa6MacroCreate").clicked();
        let editor = App.profile.gpa6Macros;
        compare(editor.macroId, 7);
        choose(page, "gpa6MacroTarget", 1); // Keyboard
        number(page, "gpa6FieldValue0", 4);
        number(page, "gpa6FieldValue1", 2);
        choose(page, "gpa6MacroStep", 1);
        choose(page, "gpa6MacroTarget", 1);
        number(page, "gpa6FieldValue0", 4);
        number(page, "gpa6FieldValue1", 2);
        findChild(page, "gpa6MacroCommit").clicked();
        number(page, "gpa6MacroNewId", 19);
        findChild(page, "gpa6MacroCopy").clicked();
        compare(editor.macroId, 19);
        compare(findChild(page, "gpa6MacroPicker").currentText, editor.macroNames[1]);
        compare(editor.target, 1);
        findChild(page, "gpa6MacroAddStep").clicked();
        compare(editor.stepCount, 3);
        choose(page, "gpa6MacroEvent", 1);
        findChild(page, "gpa6MacroMoveUp").clicked();
        compare(editor.step, 1);
        compare(findChild(page, "gpa6MacroStep").currentText, editor.stepNames[1]);
        findChild(page, "gpa6MacroMoveDown").clicked();
        compare(editor.step, 2);
        compare(findChild(page, "gpa6MacroStep").currentText, editor.stepNames[2]);
        verify(editor.validation !== "");
        findChild(page, "gpa6MacroRemoveStep").clicked();
        compare(editor.stepCount, 2);
        compare(editor.draftDirty, false);
        number(page, "gpa6MacroDelay", 99);
        findChild(page, "gpa6MacroDiscard").clicked();
        compare(findChild(page, "gpa6MacroDelay").value, 50);
        choose(page, "gpa6MacroLayer", 0);
        compare(editor.macroNames.length, 0);
        choose(page, "gpa6MacroLayer", 2);
        compare(editor.macroNames.length, 2);
        compare(editor.macroId, 7);
    }

    function test_free_id_follows_creations_copy_delete_and_layer() {
        const page = createTemporaryObject(macros, suite);
        waitForRendering(page);
        const picker = findChild(page, "gpa6MacroNewId");
        const editor = App.profile.gpa6Macros;
        findChild(page, "gpa6MacroCreate").clicked();
        compare(picker.value, 1);
        editor.create(1); // The next free ID can be consumed outside the picker.
        compare(picker.value, 2);
        number(page, "gpa6MacroNewId", 19);
        editor.current = 0;
        compare(picker.value, 19);
        findChild(page, "gpa6MacroCopy").clicked();
        compare(editor.macroId, 19);
        compare(picker.value, 2);
        editor.current = 0;
        findChild(page, "gpa6MacroDelete").clicked();
        compare(picker.value, 0);
        number(page, "gpa6MacroNewId", 42);
        choose(page, "gpa6MacroLayer", 1);
        compare(picker.value, 0);
    }

    function test_keyboard_wheel_and_bindings_survive_selection() {
        let page = createTemporaryObject(macros, suite);
        verify(page);
        waitForRendering(page);
        findChild(page, "gpa6MacroCreate").clicked();
        choose(page, "gpa6MacroStep", 1);
        waitForRendering(page);
        wait(50); // The new definition expands the page before measuring it.
        let spin = findChild(page, "gpa6MacroDelay");
        let flickable = page.flickable;
        let offset = spin.mapToItem(flickable.contentItem, 0, 0).y;
        flickable.contentY = Math.max(0, offset - flickable.height / 2);
        wait(50);
        mouseClick(spin.contentItem);
        keyClick(Qt.Key_A, Qt.ControlModifier);
        keyClick(Qt.Key_8);
        keyClick(Qt.Key_7);
        keyClick(Qt.Key_Return);
        compare(App.profile.gpa6Macros.delay, 87);
        App.profile.gpa6Macros.step = 0;
        compare(spin.value, 0);
        App.profile.gpa6Macros.step = 1;
        compare(spin.value, 87);
        const before = flickable.contentY;
        const where = spin.mapToItem(flickable, spin.width / 2, spin.height / 2);
        verify(where.y > 0 && where.y < flickable.height);
        mouseWheel(flickable, where.x, where.y, 0, 120);
        compare(App.profile.gpa6Macros.delay, 87);
        tryVerify(() => flickable.contentY < before, 2000);
        App.profile.gpa6Macros.discard();
        compare(spin.value, 50);
    }

    function test_name_keyboard_edit_and_discard_preserve_binding() {
        let page = createTemporaryObject(macros, suite);
        verify(page);
        waitForRendering(page);
        findChild(page, "gpa6MacroCreate").clicked();
        waitForRendering(page);
        wait(50);
        let nameField = findChild(page, "gpa6MacroName");
        mouseClick(nameField);
        verify(nameField.activeFocus);
        keyClick(Qt.Key_C);
        keyClick(Qt.Key_A);
        keyClick(Qt.Key_T);
        compare(App.profile.gpa6Macros.name.toLowerCase(), "cat");
        App.profile.gpa6Macros.discard();
        compare(nameField.text, "");
    }

    function test_page_navigation_preserves_draft_and_controller_switch_clears_it() {
        let page = createTemporaryObject(macros, suite);
        verify(page);
        waitForRendering(page);
        findChild(page, "gpa6MacroCreate").clicked();
        App.profile.gpa6Macros.interval = 123;
        page.destroy();
        wait(0);
        page = createTemporaryObject(macros, suite);
        waitForRendering(page);
        compare(findChild(page, "gpa6MacroInterval").value, 123);
        verify(!findChild(page, "applyButton").enabled);
        Fixture.useLegacy();
        tryCompare(App.profile, "loaded", true, 5000);
        verify(!App.profile.gpa6Macros.draftDirty);
        verify(!page.controller.active);
        page.destroy();
        page = createTemporaryObject(legacyMacros, suite);
        waitForRendering(page);
        verify(findChild(page, "recordAction").visible);
        verify(findChild(page, "buildAction").visible);
        page.destroy();
        Fixture.useApex6();
        tryCompare(App.profile, "loaded", true, 5000);
        page = createTemporaryObject(macros, suite);
        waitForRendering(page);
        verify(findChild(page, "gpa6MacroCreate").visible);
        compare(App.profile.gpa6Macros.macroId, -1);
        verify(!App.profile.dirty);
    }
}
