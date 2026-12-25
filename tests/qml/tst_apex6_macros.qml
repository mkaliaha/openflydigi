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

    function openEditor(page, button) {
        waitForRendering(page, 100);
        const control = findChild(page, button);
        verify(control.visible && control.enabled, button);
        mouseClick(control);
        const dialog = findChild(page, "gpa6MacroDialog");
        tryCompare(dialog, "opened", true);
        return dialog;
    }

    function finish(dialog, action) {
        const button = findChild(dialog, action);
        verify(button.enabled, action);
        mouseClick(button);
        tryCompare(dialog, "visible", false);
    }

    function selectStep(dialog, index) {
        const list = findChild(dialog, "gpa6MacroStep");
        const row = findChild(list, "gpa6MacroStep_" + index);
        verify(row);
        mouseClick(row);
        compare(list.currentIndex, index);
        compare(App.profile.gpa6Macros.step, index);
    }

    function deleteMacro(page, index) {
        waitForRendering(page, 100);
        mouseClick(findChild(page, "gpa6MacroDelete_" + index));
        const dialog = findChild(page, "gpa6MacroDeleteDialog");
        tryCompare(dialog, "opened", true);
        findChild(dialog, "gpa6MacroConfirmDelete").trigger();
        tryCompare(dialog, "visible", false);
    }

    function test_author_edit_bind_apply_save_delete() {
        let page = createTemporaryObject(macros, suite);
        verify(page);
        waitForRendering(page, 100);
        verify(!App.profile.dirty);
        let record = findChild(page, "recordAction");
        verify(record.visible && record.enabled);
        record.trigger();
        tryCompare(findChild(page, "recordDialog"), "opened", true);
        verify(!findChild(page, "macroKeyPicker"));
        findChild(page, "recordCancelAction").trigger();
        tryCompare(findChild(page, "recordDialog"), "visible", false);
        verify(!findChild(page, "buildAction"));
        let dialog = openEditor(page, "gpa6MacroCreate");
        let editor = App.profile.gpa6Macros;
        compare(editor.macroId, 0);
        compare(editor.stepCount, 2);
        let field = findChild(dialog, "gpa6MacroName");
        field.text = "Combo";
        field.textEdited();
        choose(dialog, "gpa6MacroMode", 2);
        number(dialog, "gpa6MacroInterval", 123);
        choose(dialog, "gpa6FieldChoice0", 1); // Press B, release A is invalid.
        verify(findChild(dialog, "gpa6MacroValidation").visible);
        verify(!findChild(page, "saveButton").enabled);
        verify(!findChild(dialog, "gpa6MacroCommit").enabled);
        verify(!findChild(page, "gpa6MacroLayer").enabled);
        selectStep(dialog, 1);
        choose(dialog, "gpa6FieldChoice0", 1);
        number(dialog, "gpa6MacroDelay", 75);
        compare(editor.validation, "");
        finish(dialog, "gpa6MacroCommit");
        verify(!editor.draftDirty);
        let binding = createTemporaryObject(buttons, suite);
        waitForRendering(binding);
        findChild(binding, "gpa6AddAction").clicked();
        choose(binding, "gpa6Target", 7);
        compare(App.profile.gpa6Buttons.fields[0].choices[0], "0 · Combo");
        findChild(binding, "saveButton").clicked();
        tryCompare(App.profile, "writing", false, 5000);
        compare(App.profile.dirty, false);
        let stored = Fixture.gpa6Macros(0)[0];
        compare(stored.name, "Combo");
        compare(stored.type, "press_loop_wait");
        compare(stored.interval, 123);
        compare(stored.steps[0].key, "b");
        compare(stored.steps[1].delay, 75);
        compare(Fixture.gpa6Actions(0, "a")[0].target.macro_id, 0);
        findChild(binding, "forceWriteCheckBox").click();
        findChild(binding, "saveButton").clicked();
        tryVerify(() => Fixture.gpa6SaveCount() === 1, 5000);
        tryCompare(App.profile, "writing", false, 5000);
        binding.destroy();
        wait(0);
        waitForRendering(page, 100);
        mouseClick(findChild(page, "gpa6MacroDelete_0"));
        const confirmation = findChild(page, "gpa6MacroDeleteDialog");
        tryCompare(confirmation, "opened", true);
        compare(confirmation.selectedName, "Combo");
        keyClick(Qt.Key_Escape);
        tryCompare(confirmation, "visible", false);
        compare(App.profile.gpa6Buttons.actionNames.length, 1);
        deleteMacro(page, 0);
        compare(editor.macroId, -1);
        compare(App.profile.gpa6Buttons.actionNames.length, 0);
        findChild(page, "saveButton").clicked();
        tryCompare(App.profile, "writing", false, 5000);
        compare(Fixture.gpa6Macros(0).length, 0);
        compare(Fixture.gpa6Actions(0, "a").length, 0);
    }

    function test_capture_and_choose_keyboard_steps() {
        const page = createTemporaryObject(macros, suite);
        const dialog = openEditor(page, "gpa6MacroCreate");
        const editor = App.profile.gpa6Macros;
        choose(dialog, "gpa6MacroTarget", 1);
        waitForRendering(page, 100);
        const capture = findChild(dialog, "gpa6CaptureKey");
        const key = findChild(dialog, "gpa6ChooseKey");
        const shift = findChild(dialog.contentItem, "gpa6Modifier1");
        verify(!findChild(dialog, "gpa6FieldValue0").visible);
        mouseClick(capture);
        verify(capture.listening && capture.activeFocus);
        keyClick(Qt.Key_A, Qt.ShiftModifier);
        verify(!capture.listening);
        compare(key.text, "A");
        verify(shift.checked);
        compare(editor.stepRows[0].target, "Keyboard · Left Shift + A");
        compare(editor.fields[0].value, 4);
        compare(editor.fields[1].value, 2);
        mouseClick(capture);
        keyClick(Qt.Key_Escape);
        verify(!capture.listening && dialog.visible);
        compare(editor.stepRows[0].target, "Keyboard · Left Shift + A");

        selectStep(dialog, 1);
        choose(dialog, "gpa6MacroTarget", 1);
        waitForRendering(page, 100);
        verify(!shift.checked);
        mouseClick(key);
        const picker = findChild(dialog, "gpa6KeyPicker");
        const results = findChild(picker.contentItem, "gpa6KeyResults");
        keyClick(Qt.Key_P);
        keyClick(Qt.Key_A);
        keyClick(Qt.Key_G);
        tryCompare(picker, "opened", true);
        compare(results.count, 2);
        keyClick(Qt.Key_Down);
        keyClick(Qt.Key_Return);
        tryCompare(picker, "visible", false);
        compare(key.text, "Page Down");
        compare(editor.fields[0].value, 78);
        mouseClick(findChild(dialog.contentItem, "gpa6Modifier5"));
        compare(editor.fields[1].value, 32);
        mouseClick(key);
        tryCompare(picker, "opened", true);
        keyClick(Qt.Key_A);
        tryVerify(() => results.currentItem && results.currentItem.text === "A");
        mouseClick(results.currentItem);
        tryCompare(picker, "visible", false);
        compare(editor.stepRows[1].target, "Keyboard · Right Shift + A");
        mouseClick(shift);
        compare(editor.fields[1].value, 34);
        mouseClick(findChild(dialog.contentItem, "gpa6Modifier5"));
        compare(editor.stepRows[1].target, editor.stepRows[0].target);
        compare(editor.validation, "");
        finish(dialog, "gpa6MacroCommit");
        findChild(page, "saveButton").clicked();
        tryCompare(App.profile, "writing", false, 5000);
        const steps = Fixture.gpa6Macros(0)[0].steps;
        for (const step of steps) {
            compare(step.target.key_id, 4);
            compare(step.target.modifier, 2);
        }
    }

    function test_keyboard_capture_rejects_ambiguous_shortcuts() {
        const page = createTemporaryObject(macros, suite);
        const dialog = openEditor(page, "gpa6MacroCreate");
        const editor = App.profile.gpa6Macros;
        choose(dialog, "gpa6MacroTarget", 1);
        waitForRendering(page, 100);
        const capture = findChild(dialog, "gpa6CaptureKey");
        const message = findChild(dialog, "gpa6CaptureMessage");
        mouseClick(capture);
        keyClick(Qt.Key_B, Qt.ShiftModifier);
        compare(editor.stepRows[0].target, "Keyboard · Left Shift + B");

        mouseClick(capture);
        keyPress(Qt.Key_A);
        keyClick(Qt.Key_C);
        keyRelease(Qt.Key_A);
        verify(!capture.listening && message.visible && message.text.includes("one key"));
        compare(editor.stepRows[0].target, "Keyboard · Left Shift + B");

        mouseClick(capture);
        keyPress(Qt.Key_A);
        keyClick(Qt.Key_VolumeUp);
        keyRelease(Qt.Key_A);
        verify(!capture.listening && message.visible && message.text.includes("not recognized"));
        compare(editor.stepRows[0].target, "Keyboard · Left Shift + B");

        mouseClick(capture);
        keyPress(Qt.Key_A);
        keyPress(Qt.Key_Control);
        keyPress(Qt.Key_Shift);
        keyRelease(Qt.Key_A);
        keyRelease(Qt.Key_Shift);
        keyRelease(Qt.Key_Control);
        verify(!capture.listening && !message.visible);
        compare(editor.stepRows[0].target, "Keyboard · Left Ctrl + Left Shift + A");

        mouseClick(capture);
        keyPress(Qt.Key_Control);
        keyPress(Qt.Key_Shift);
        keyPress(Qt.Key_Alt);
        keyRelease(Qt.Key_Shift);
        keyRelease(Qt.Key_Control);
        keyRelease(Qt.Key_Alt);
        compare(editor.stepRows[0].target, "Keyboard · Left Ctrl + Left Shift + Left Alt");
        finish(dialog, "gpa6MacroDiscard");
    }

    function test_step_controls_layers_copy_and_discard() {
        let page = createTemporaryObject(macros, suite);
        verify(page);
        waitForRendering(page, 100);
        choose(page, "gpa6MacroLayer", 2);
        findChild(page, "gpa6MacroCreateLayer").clicked();
        number(page, "gpa6MacroNewId", 7);
        let dialog = openEditor(page, "gpa6MacroCreate");
        let editor = App.profile.gpa6Macros;
        compare(editor.macroId, 7);
        choose(dialog, "gpa6MacroTarget", 1); // Keyboard
        findChild(dialog, "gpa6KeyboardNumbers").click();
        verify(findChild(dialog, "gpa6FieldValue0").visible);
        number(dialog, "gpa6FieldValue0", 4);
        number(dialog, "gpa6FieldValue1", 2);
        selectStep(dialog, 1);
        choose(dialog, "gpa6MacroTarget", 1);
        number(dialog, "gpa6FieldValue0", 4);
        number(dialog, "gpa6FieldValue1", 2);
        finish(dialog, "gpa6MacroCommit");
        number(page, "gpa6MacroNewId", 19);
        waitForRendering(page, 100);
        mouseClick(findChild(page, "gpa6MacroCopy_0"));
        compare(editor.macroId, 19);
        compare(findChild(page, "gpa6MacroEdit_1").entry.macroId, 19);
        dialog = openEditor(page, "gpa6MacroEdit_1");
        compare(editor.target, 1);
        findChild(dialog, "gpa6MacroAddStep").clicked();
        compare(editor.stepCount, 3);
        choose(dialog, "gpa6MacroEvent", 1);
        findChild(dialog, "gpa6MacroMoveUp").clicked();
        compare(editor.step, 1);
        compare(findChild(dialog, "gpa6MacroStep").currentIndex, 1);
        findChild(dialog, "gpa6MacroMoveDown").clicked();
        compare(editor.step, 2);
        compare(findChild(dialog, "gpa6MacroStep").currentIndex, 2);
        verify(editor.validation !== "");
        findChild(dialog, "gpa6MacroRemoveStep").clicked();
        compare(editor.stepCount, 2);
        compare(editor.draftDirty, false);
        number(dialog, "gpa6MacroDelay", 99);
        finish(dialog, "gpa6MacroDiscard");
        compare(findChild(dialog, "gpa6MacroDelay").value, 50);
        choose(page, "gpa6MacroLayer", 0);
        compare(editor.macroNames.length, 0);
        choose(page, "gpa6MacroLayer", 2);
        compare(editor.macroNames.length, 2);
        compare(editor.macroId, 7);
    }

    function test_free_id_follows_creations_copy_delete_and_layer() {
        const page = createTemporaryObject(macros, suite);
        waitForRendering(page, 100);
        const picker = findChild(page, "gpa6MacroNewId");
        const editor = App.profile.gpa6Macros;
        let dialog = openEditor(page, "gpa6MacroCreate");
        finish(dialog, "gpa6MacroCommit");
        compare(picker.value, 1);
        editor.create(1); // The next free ID can be consumed outside the picker.
        compare(picker.value, 2);
        number(page, "gpa6MacroNewId", 19);
        editor.current = 0;
        compare(picker.value, 19);
        waitForRendering(page, 100);
        mouseClick(findChild(page, "gpa6MacroCopy_0"));
        compare(editor.macroId, 19);
        compare(picker.value, 2);
        editor.current = 0;
        deleteMacro(page, 0);
        compare(picker.value, 0);
        number(page, "gpa6MacroNewId", 42);
        choose(page, "gpa6MacroLayer", 1);
        compare(picker.value, 0);
    }

    function test_keyboard_wheel_and_bindings_survive_selection() {
        let page = createTemporaryObject(macros, suite);
        verify(page);
        waitForRendering(page, 100);
        App.profile.gpa6Macros.create(0);
        const dialog = openEditor(page, "gpa6MacroEdit_0");
        selectStep(dialog, 1);
        let spin = findChild(dialog, "gpa6MacroDelay");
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
        mouseWheel(spin, spin.width / 2, spin.height / 2, 0, 120);
        compare(App.profile.gpa6Macros.delay, 87);
        finish(dialog, "gpa6MacroDiscard");
        compare(spin.value, 50);
    }

    function test_long_sequence_scroll_and_selection() {
        const page = createTemporaryObject(macros, suite);
        waitForRendering(page, 100);
        const dialog = openEditor(page, "gpa6MacroCreate");
        const editor = App.profile.gpa6Macros;
        const list = findChild(dialog, "gpa6MacroStep");
        for (let i = 0; i < 15; ++i) {
            editor.addStep();
            editor.addStep();
            editor.stepEvent = 1;
        }
        tryCompare(list, "currentIndex", 31);
        tryVerify(() => list.contentY > 0);
        verify(!findChild(dialog, "gpa6MacroAddStep").enabled);
        const before = list.contentY;
        mouseWheel(list, list.width / 2, list.height / 2, 0, 120);
        tryVerify(() => list.contentY < before);
        compare(editor.step, 31);
        list.forceActiveFocus();
        keyClick(Qt.Key_Up);
        compare(editor.step, 30);
        finish(dialog, "gpa6MacroDiscard");
        verify(findChild(page, "gpa6MacrosEmpty").visible);
        verify(!App.profile.dirty);
    }

    function test_delete_review_expires_on_selection_change() {
        const page = createTemporaryObject(macros, suite);
        waitForRendering(page, 100);
        const editor = App.profile.gpa6Macros;
        editor.create(5);
        editor.create(8);
        waitForRendering(page, 100);
        mouseClick(findChild(page, "gpa6MacroDelete_0"));
        const dialog = findChild(page, "gpa6MacroDeleteDialog");
        tryCompare(dialog, "opened", true);
        compare(editor.macroId, 5);
        const confirm = findChild(dialog, "gpa6MacroConfirmDelete");
        verify(confirm.enabled);
        editor.current = 1;
        verify(!confirm.enabled);
        confirm.trigger();
        compare(editor.macroNames.length, 2);
        dialog.close();
    }

    function test_name_keyboard_edit_and_discard_preserve_binding() {
        let page = createTemporaryObject(macros, suite);
        verify(page);
        waitForRendering(page, 100);
        const dialog = openEditor(page, "gpa6MacroCreate");
        let nameField = findChild(dialog, "gpa6MacroName");
        mouseClick(nameField);
        verify(nameField.activeFocus);
        keyClick(Qt.Key_C);
        keyClick(Qt.Key_A);
        keyClick(Qt.Key_T);
        compare(App.profile.gpa6Macros.name.toLowerCase(), "cat");
        finish(dialog, "gpa6MacroDiscard");
        compare(nameField.text, "");
    }

    function test_page_navigation_preserves_draft_and_controller_switch_clears_it() {
        let page = createTemporaryObject(macros, suite);
        verify(page);
        waitForRendering(page, 100);
        let dialog = openEditor(page, "gpa6MacroCreate");
        App.profile.gpa6Macros.interval = 123;
        finish(dialog, "gpa6MacroClose");
        verify(!findChild(page, "gpa6MacroLayer").enabled);
        verify(!findChild(page, "saveButton").enabled);
        page.destroy();
        wait(0);
        page = createTemporaryObject(macros, suite);
        waitForRendering(page, 100);
        dialog = openEditor(page, "gpa6MacroEdit_0");
        compare(findChild(dialog, "gpa6MacroInterval").value, 123);
        verify(!findChild(page, "saveButton").enabled);
        Fixture.useLegacy();
        tryCompare(App.profile, "loaded", true, 5000);
        verify(!App.profile.gpa6Macros.draftDirty);
        verify(!page.controller.active);
        page.destroy();
        page = createTemporaryObject(legacyMacros, suite);
        waitForRendering(page, 100);
        verify(findChild(page, "recordAction").visible);
        verify(findChild(page, "buildAction").visible);
        page.destroy();
        Fixture.useApex6();
        tryCompare(App.profile, "loaded", true, 5000);
        page = createTemporaryObject(macros, suite);
        waitForRendering(page, 100);
        verify(findChild(page, "gpa6MacroCreate").visible);
        compare(App.profile.gpa6Macros.macroId, -1);
        verify(!App.profile.dirty);
    }
}
