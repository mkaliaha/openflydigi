// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
//
// SPDX-License-Identifier: GPL-3.0-or-later

// The DualSense page. Nothing here starts a relay -- that needs an
// authentication and a kernel port -- so what is asserted is the page's own
// behaviour around the switch: that it refuses to offer one that cannot work,
// that it shows the launch option, and that it says the things a person needs
// to know before turning it on.

import QtQuick
import QtTest
import OpenFlydigi

import "../../gui/qml/pages"
import "../../gui/qml/components"

TestCase {
    id: suite
    name: "DualSense"
    when: windowShown
    width: 900
    height: 700
    visible: true

    property var page: null

    Component {
        id: tuningComponent
        TriggerTuningCard { width: 760; tuning: TriggerTuningModel {} }
    }

    function test_reset_individual_trigger_setting() {
        let card = createTemporaryObject(tuningComponent, suite);
        verify(card);
        tryCompare(card.tuning, "ready", true);
        let l2Reset = findChild(card, "dsTuningReset_l2_delay_ms");
        verify(!l2Reset.enabled);
        findChild(card, "dsTuning_l2_delay_ms").moved(12);
        findChild(card, "dsTuning_r2_delay_ms").moved(34);
        verify(l2Reset.enabled);
        waitForRendering(card);
        mouseClick(l2Reset);
        compare(card.draft.l2_delay_ms, 0);
        compare(card.draft.r2_delay_ms, 34);
        verify(!l2Reset.enabled);

        let toggle = findChild(card, "dsTuningRelease");
        let releaseReset = findChild(card, "dsTuningReset_release_after_break");
        findChild(card, "dsTuning_rearm_gap").moved(9);
        toggle.moved(false);
        verify(releaseReset.enabled);
        releaseReset.clicked();
        compare(toggle.checked, true);
        compare(card.draft.rearm_gap, 9);
        verify(!releaseReset.enabled);

        let combo = findChild(card, "dsTuningEffect");
        combo.activated(combo.model.indexOf("Bow (0x22)"));
        toggle.moved(true);
        verify(releaseReset.enabled);
        releaseReset.clicked();
        compare(toggle.checked, false);

        for (let name of ["Gallop (0x23)", "Machine (0x27)", "Simple Vibration (0x06)"]) {
            combo.activated(combo.model.indexOf(name));
            verify(!releaseReset.visible);
            let strength = findChild(card, "dsTuning_strength_percent");
            let reset = findChild(card, "dsTuningReset_strength_percent");
            strength.moved(75);
            findChild(card, "dsTuning_start_offset").moved(-10);
            verify(reset.enabled);
            reset.clicked();
            compare(strength.value, name === "Simple Vibration (0x06)" ? 100 : 10);
            verify(!reset.enabled);
            compare(card.draft.start_offset, -10);
            findChild(card, "dsTuningReset_start_offset").clicked();
            compare(card.draft.start_offset, 0);
        }
        compare(card.draft.r2_delay_ms, 34);
        verify(card.tuning.dirty);
    }

    function test_tune_adjustable_effects() {
        let card = createTemporaryObject(tuningComponent, suite);
        verify(card);
        let model = card.tuning;
        tryCompare(model, "ready", true);
        let l2 = findChild(card, "dsTuning_l2_delay_ms");
        let r2 = findChild(card, "dsTuning_r2_delay_ms");
        for (let slider of [l2, r2]) {
            verify(slider.visible && slider.enabled);
            compare(slider.from, 0);
            compare(slider.to, 100);
            compare(slider.value, 0);
        }
        l2.moved(12);
        compare(model.dirty, true);
        compare(r2.value, 0);
        r2.moved(100);
        let combo = findChild(card, "dsTuningEffect");
        compare(combo.model.length, 11);
        compare(combo.model[combo.currentIndex], "Weapon (0x25)");
        let gap = findChild(card, "dsTuning_rearm_gap");
        verify(gap.visible && gap.enabled);
        compare(gap.value, 5);
        let toggle = findChild(card, "dsTuningRelease");
        toggle.moved(false);
        compare(gap.enabled, false);
        toggle.moved(true);
        gap.moved(9);
        compare(gap.value, 9);
        combo.activated(combo.model.indexOf("Vibration (0x26)"));
        compare(toggle.visible, false);
        findChild(card, "dsTuning_frequency_percent").moved(135);
        findChild(card, "dsTuningSave").clicked();
        tryCompare(model, "ready", true);
        compare(model.dirty, false);
        findChild(card, "dsTuningReset").clicked();
        compare(card.draft.frequency_percent, 100);
        compare(l2.value, 12);
        compare(r2.value, 100);
        combo.activated(combo.model.indexOf("Weapon (0x25)"));
        compare(card.draft.rearm_gap, 9);
        findChild(card, "dsTuningResetAll").clicked();
        compare(card.draft.rearm_gap, 5);
        compare(l2.value, 0);
        compare(r2.value, 0);
        findChild(card, "dsTuningReload").clicked();
        tryCompare(model, "ready", true);
        compare(card.draft.rearm_gap, 9);
        compare(l2.value, 12);
        compare(r2.value, 100);
        combo.activated(combo.model.indexOf("Vibration (0x26)"));
        compare(card.draft.frequency_percent, 135);
        model.reset(true);
        model.save();
        tryCompare(model, "ready", true);
        compare(model.error, "");
    }

    Component {
        id: pageComponent
        DualSensePage {
            anchors.fill: parent
        }
    }

    function init() {
        // The page does not arm the poll -- `Main.qml` does, from the section
        // that is open, because a page Kirigami keeps alive cannot tell when
        // nobody is looking at it any more. A test that shows the page on its
        // own therefore has to say so, exactly as the window would.
        App.dsmode.polling = true;
        page = createTemporaryObject(pageComponent, suite);
        verify(page, "the DualSense page did not load");
        waitForRendering(page);
    }

    function cleanup() {
        App.dsmode.polling = false;
    }

    function test_the_switch_reflects_what_the_system_is_doing() {
        let toggle = findChild(page, "dsModeToggle");
        verify(toggle, "no DualSense switch");
        compare(toggle.checked, App.dsmode.running,
                "the switch and the system disagree");
    }

    function test_a_kernel_without_the_module_offers_no_switch_to_press() {
        // The one state where the feature cannot work at all. A switch that
        // does nothing is worse than a sentence saying why.
        let toggle = findChild(page, "dsModeToggle");
        compare(toggle.enabled, !App.dsmode.busy && (App.dsmode.running || (App.dsmode.canStart
                && App.dsmode.available)));
        let warning = findChild(page, "dsUnavailable");
        verify(warning, "no message for a kernel without vhci-hcd");
        compare(warning.visible, !App.dsmode.available,
                "the warning and the module state disagree");
    }

    function test_the_page_warns_when_other_software_holds_the_pad() {
        // The relay reads sticks and buttons from evdev, which the third-party
        // handover switches off -- while motion keeps arriving, so the symptom
        // is a pad that tilts and does nothing else. Compare against the model
        // rather than the binding: a binding read once never updates.
        let warning = findChild(page, "dsThirdPartyConflict");
        verify(warning, "no message for the third-party conflict");
        compare(warning.visible, App.device.thirdParty,
                "the warning and the third-party flag disagree");
    }

    function test_the_module_row_says_which_of_three_states_it_is_in() {
        // Loaded, present but not loaded, or absent: they call for different
        // sentences, and "not loaded" is not a problem to fix in advance.
        let row = findChild(page, "dsModuleRow");
        verify(row, "no vhci-hcd row");
        if (App.dsmode.moduleLoaded)
            verify(row.description.indexOf("Loaded") >= 0, row.description);
        else if (App.dsmode.available)
            verify(row.description.indexOf("not loaded") >= 0, row.description);
        else
            verify(row.description.indexOf("Not in this kernel") >= 0,
                   row.description);
    }

    function test_the_launch_option_is_shown_and_copyable() {
        // The SDL fallback remains available when physical masking is off.
        let row = findChild(page, "dsLaunchOption");
        verify(row, "no launch-option row");
        // Both spellings. SDL3 renamed the hint, and a launch option carrying
        // only SDL2's name stops hiding the pad the day a title moves over --
        // silently, because the pad goes on working.
        verify(row.description.indexOf("SDL_GAMECONTROLLER_IGNORE_DEVICES") >= 0,
               row.description);
        verify(row.description.indexOf("SDL_JOYSTICK_IGNORE_DEVICES") >= 0,
               row.description);
        verify(row.description.indexOf("0x37d7/0x2501") >= 0, row.description);
        verify(row.description.indexOf("%command%") >= 0, row.description);
        verify(findChild(page, "dsCopyLaunchOption"), "no way to copy it");
    }

    function test_the_launch_option_comes_from_the_backend() {
        // One source of truth. A vendor id restated in QML is the same defect
        // as the battery scale that was restated and wrong.
        let row = findChild(page, "dsLaunchOption");
        verify(row.description.indexOf(App.dsmode.ignoreDevices) === 0,
               row.description + " vs " + App.dsmode.ignoreDevices);
    }

    function test_the_page_warns_about_switching_mid_game() {
        // Games open their stream to the controller's audio device once, at
        // launch. Turning this on while a game runs gives it a pad it will use
        // and an endpoint it will never look for again.
        let row = findChild(page, "dsRestartNote");
        verify(row, "nothing says the game has to be restarted");
        verify(row.description.indexOf("restarted") >= 0, row.description);
    }

    function test_steam_input_is_called_out() {
        let row = findChild(page, "dsSteamInputNote");
        verify(row, "nothing says Steam Input has to be off");
        verify(row.description.indexOf("Xbox") >= 0, row.description);
    }

    function test_mask_switch_and_launch_options_follow_the_selected_pad() {
        let mask = findChild(page, "dsHidePhysicalToggle");
        compare(mask.enabled, App.dsmode.canStart && !App.dsmode.running && !App.dsmode.busy);
        compare(mask.checked, App.dsmode.hidePhysical);
        compare(findChild(page, "dsLaunchOption").visible, !App.dsmode.hidePhysical);
    }

    function test_feedback_switches_follow_the_selected_relay() {
        let renderer = findChild(page, "dsAdjustableTriggersToggle");
        compare(renderer.visible, App.dsmode.supportsAdjustable);
        compare(renderer.enabled, renderer.visible && App.dsmode.canConfigure && !App.dsmode.busy);
        compare(renderer.checked, App.dsmode.adjustableTriggers);
        verify(renderer.text.includes("OpenFlydigi adjustable triggers"));
        verify(renderer.description.includes("Flydigi’s Space Station"));
        compare(findChild(page, "dsTriggerTuning").visible,
                App.dsmode.supportsAdjustable && App.dsmode.adjustableTriggers);
        let motors = findChild(page, "dsMotorsToggle");
        verify(motors, "no haptic-audio switch");
        compare(motors.enabled, App.dsmode.canConfigure && !App.dsmode.busy);
        compare(motors.checked, App.dsmode.motors);
        let fusion = findChild(page, "dsFusionTriggersToggle");
        compare(fusion.visible, App.dsmode.supportsFusion);
        compare(fusion.enabled, fusion.visible && App.dsmode.canConfigure && !App.dsmode.busy);
        compare(fusion.checked, App.dsmode.fusionTriggers);
        compare(findChild(page, "dsApply").visible, App.dsmode.running && App.dsmode.canConfigure);
    }

    function test_the_pad_row_speaks_for_the_apex_5_and_not_for_ds_mode() {
        // Two independent things since the relay learned to outlive a sleeping
        // pad: the virtual DualSense stays attached while the Apex 5 leaves
        // the USB bus. This row is the only place that difference is visible,
        // so it must follow the pad and never the relay. Compared against the
        // model rather than the binding -- a binding read once never updates.
        let row = findChild(page, "dsPadRow");
        verify(row, "no row for the physical pad");
        if (App.dsmode.padConnected)
            verify(row.text.indexOf("feeding") >= 0, row.text);
        else
            verify(row.text.indexOf("asleep") >= 0, row.text);
    }

    function test_a_relay_that_never_reported_a_pad_is_not_called_asleep() {
        // Nothing is running in this test, so the counters are empty -- which
        // is exactly the shape a relay from before `pad=` in the status line
        // produces. Guessing "asleep" from a missing number would be a lie on
        // every one of those.
        compare(App.dsmode.padConnected, true,
                "an empty status must not read as a sleeping pad");
        compare(App.dsmode.padDrops, 0);
    }

    function test_the_running_section_is_hidden_when_nothing_runs() {
        let row = findChild(page, "dsStatusRow");
        // The delegate exists either way; what matters is that its card is not
        // shown, so an idle page does not display counters from nothing.
        if (!App.dsmode.running && !App.dsmode.busy)
            verify(!row.visible || !row.parent.visible,
                   "the running section should be hidden while it is not");
    }
}
