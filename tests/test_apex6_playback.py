#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Playback guards for Vader 7.2.2.8 and Pro 9.0.8.6, separate from the wire codec."""
from dataclasses import replace
from functools import partial
import json
import unittest

from test_apex6_firmware import pad_for, run_cli
from flydigi.application import vader5_edit
from flydigi.drivers.vader5 import read_config
from flydigi.storage import vader5 as vader5_backup
from flydigi.codecs.gpa6 import actions as gpa6_actions, inspection, layout, migration, playback, profile, rules
from flydigi.mock.apex6 import FakeVader5


describe_vader = partial(inspection.describe, rules=rules.VADER_7228)

TURBO = dict(type="turbo_gamepad", button_id="x", turbo_interval_10ms=3)
SHIFT = dict(type="layer_hold", layer_id=1)
TOGGLE_SHIFT = dict(type="layer_toggle", layer_id=1)


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        pad = FakeVader5()
        self.current = read_config(pad, expected_uid=pad.uid)
        self.current.upgrade_mapping()
        self.current.mapping.ensure_layer(1)

    def bind(self, actions):
        return vader5_edit.edited(self.current, {"bindings": [dict(source="m1", activators=actions)]})

    def test_loader_occurrences_and_playback_review_survive_text_changes(self):
        config = self.current.mapping
        config.set_activators("m1", [dict(type="simple", target="none")] * 2)
        report = inspection.inspect_mapping(config.blob, rules=rules.VADER_7228)
        self.assertEqual(len(report.activation), 2)
        first, second = report.activation
        self.assertNotEqual(first.identity, second.identity)
        self.assertEqual(first.repair_identity, second.repair_identity)
        self.assertEqual(first.identity, replace(first, message="translated").identity)
        self.assertFalse(inspection.activation_issues(config.blob, rules=rules.APEX_PRO_9086))
        shown = inspection.describe(config.blob, rules=rules.VADER_7228)
        self.assertEqual(shown["activation_warnings"], [first.message])
        config.set_activators("m1", [dict(type="toggle", target=key) for key in ("a", "b")])
        warning = inspection.playback_issues(config.blob, rules=rules.VADER_7228)[0]
        self.assertEqual(warning.identity, replace(warning, message="translated").identity)
        config.set_activators("m1", [dict(type="toggle", target=key) for key in ("b", "a")])
        changed = inspection.playback_issues(config.blob, rules=rules.VADER_7228)[0]
        self.assertEqual(warning.message, changed.message)
        self.assertNotEqual(warning.identity, changed.identity)

    def test_synthetic_build_does_not_change_default_qualification(self):
        info = dict(device_type=130, firmware=[0x7229])
        with self.assertRaises(ValueError):
            rules.from_info(info)
        revision = replace(rules.VADER_7228, long_press_ms=350, evidence="synthetic timing")
        builds = {**rules.QUALIFIED_BUILDS, (130, 0x7229): revision}
        selected = rules.from_info(info, builds=builds)
        self.assertEqual(inspection.describe(self.current.mapping.blob, rules=selected)["effective_long_press_ms"], 350)
        with self.assertRaises(ValueError):
            rules.from_info(dict(info, firmware=[0x7230]), builds=builds)
        with self.assertRaises(ValueError):
            rules.from_info(info)
        self.assertIs(rules.from_info(dict(device_type=149, firmware=[0x9086])), rules.APEX)

    def test_pro_editions_share_rules_only_for_matching_firmware(self):
        for version, expected in ((0x9041, rules.APEX), (0x9068, rules.APEX_PRO_9068),
                                  (0x9086, rules.APEX_PRO_9086), (0x9087, rules.APEX)):
            for sku in (150, 152, 153):
                with self.subTest(sku=sku, version=version):
                    self.assertIs(rules.from_info(dict(device_type=sku, firmware=[version])), expected)

    def test_pulse_review_identifies_the_cause_and_the_referenced_definition(self):
        config = self.current.mapping
        problems = []
        for delay, key, phrase in ((50, "x", "ends before"), (0, "x", "cuts the output"),
                                   (0, "a", "cuts the output")):
            config.set_macro(1, [dict(delay=delay, key=key, event=1)], "press_hold")
            config.set_activators("m1", [dict(type="pulse_press", target=dict(type="macro", macro_id=1))])
            issue, = inspection.playback_issues(config.blob, rules=rules.VADER_7228)
            self.assertIn(phrase, issue.message)
            problems.append(issue)
        self.assertNotEqual(problems[0].code, problems[1].code)
        self.assertEqual(len({problem.identity for problem in problems}), 3)
        # An unrelated macro is outside this review.
        config.set_macro(2, [dict(delay=25, key="x", event=1)], "press_hold")
        issue, = inspection.playback_issues(config.blob, rules=rules.VADER_7228)
        self.assertEqual(issue.identity, problems[-1].identity)

    def test_multiple_step_causes_have_stable_record_positions(self):
        config = self.current.mapping
        steps = [dict(delay=0, event=event, target=dict(type="simulate_linear_left", linear_value=value))
                 for event, value in ((1, 0), (0, 100))]
        config.set_macro(1, steps)
        problems = inspection.playback_issues(config.blob, rules=rules.VADER_7228)
        self.assertEqual([problem.code for problem in problems],
                         ["zero_trigger", "trigger_release", "instant_release"])
        self.assertEqual([problem.location for problem in problems],
                         [("macro", 0, 1, index) for index in (0, 1, 1)])
        self.assertEqual([problem.message for problem in problems],
                         [f"Layer 0 macro 1. {warning}" for warning in playback.macro_playback_warnings(steps)])

    def test_review_includes_each_repeated_gesture_in_authoring_order(self):
        config = self.current.mapping
        actions = [dict(type=kind, target=key)
                   for kind in ("timing_double", "toggle") for key in ("a", "b")]
        config.set_activators("m1", actions)
        first, second = inspection.playback_issues(config.blob, rules=rules.VADER_7228)
        self.assertIn("only one Toggle", first.message)
        self.assertIn("only one Double press", second.message)
        self.assertNotEqual(first.identity, second.identity)
        self.assertEqual(describe_vader(config.blob)["playback_warnings"],
                         [first.message, second.message])
        self.assertIn("only one Toggle", playback.button_edit_error(actions, previous=[]))
        # Repairing just Toggle must preserve the remaining Double press issue.
        self.assertFalse(playback.button_edit_error(actions[:-1], previous=actions))

    def test_inspector_distinguishes_unsupported_macro_event_numbers(self):
        # Codec diagnostics only. Neither event can enter the active editor.
        config = self.current.mapping
        config.set_macro(1, [dict(delay=0, key="x", event=1)], "press_hold")
        parsed = layout.parse(config.blob)
        data = bytearray(parsed.data)
        offset = next(record.start for record in parsed.macros[0] if record.kind == 1) + 6
        problems = []
        for event in (8, 9):
            data[offset] = event
            issue, = inspection.activation_issues(data, rules=rules.VADER_7228)
            problems.append(issue)
        self.assertNotEqual(problems[0].repair_identity, problems[1].repair_identity)
        self.assertEqual(problems[0].message, problems[1].message)

    def test_existing_duplicates_can_only_be_kept_in_order_or_removed(self):
        extra = dict(type="simple", target="lb")
        for kind in ("toggle", "timing_single", "timing_long", "timing_double"):
            actions = [dict(type=kind, target=k) for k in "abx"]
            self.current.mapping.set_activators("m1", actions)
            self.current = self.bind([*actions, extra])  # unrelated action
            self.current = self.bind([actions[0], actions[2]])
            for target in (TURBO, dict(type="btn_keyboard", key_id=4), "y"):
                with self.assertRaisesRegex(ValueError, "only one"):
                    self.bind([dict(type=kind, target=target), actions[2]])
            for invalid in ([actions[2], actions[0]], [actions[0]] * 2):
                with self.assertRaisesRegex(ValueError, "only one"):
                    self.bind(invalid)
            self.current = self.bind(actions[2:])
            self.assertNotIn("playback_warnings", describe_vader(self.current.mapping.blob))

    def test_shift_requires_base_and_a_different_destination_on_measured_images(self):
        self.current.mapping.ensure_layer(2)
        for kind in ("layer_toggle", "layer_hold"):
            for origin, target in ((0, 0), (1, 0), (1, 1), (1, 2)):
                action = dict(type="simple", target=dict(type=kind, layer_id=target))
                binding = dict(source="m1", activators=[action], layer=origin)
                with self.assertRaisesRegex(ValueError, "Base"):
                    vader5_edit.edited(self.current, dict(bindings=[binding]))
                self.current.mapping.set_activators(**binding)
                copy = vader5_backup.unpack_config(vader5_backup.pack_config(self.current))
                self.assertEqual(copy.blocks(), self.current.blocks())
                self.assertIn("Base", describe_vader(copy.mapping.blob)["playback_warnings"][0])
                self.current = vader5_edit.edited(copy, dict(bindings=[dict(binding, activators=None)]))
        valid = self.bind([dict(type="simple", target=SHIFT)])
        self.assertNotIn("playback_warnings", describe_vader(valid.mapping.blob))

    def test_immediate_shift_on_a_shared_button_is_advisory_in_either_order(self):
        for target in (SHIFT, TOGGLE_SHIFT):
            for when in ("simple", "pulse_press", "toggle"):
                actions = [dict(type=when, target=target), dict(type="timing_single", target="x")]
                for order in (actions, actions[::-1]):
                    cfg = self.bind(order).mapping
                    warnings = describe_vader(cfg.blob)["playback_warnings"]
                    self.assertTrue(any("M1" in w and "Long press" in w for w in warnings))
                    self.assertNotIn("playback_warnings", inspection.describe(cfg.blob))
        shared = [dict(type="simple", target=TOGGLE_SHIFT), dict(type="toggle", target="x")]
        self.assertIn("after two presses", playback.button_playback_warnings(shared)[0])
        self.assertFalse(playback.button_playback_warnings([shared[0], dict(type="simple", target="none")]))
        cfg = self.bind([dict(type="timing_long", target=SHIFT), dict(type="timing_single", target="x")]).mapping
        cfg.set_activators("m2", [shared[0]])
        self.assertNotIn("playback_warnings", describe_vader(cfg.blob))

    def test_pro_cli_copy_preserves_stored_release_with_overrides(self):
        pad = pad_for(110)
        pad.main_firmware = 0x9086
        cfg = profile.MappingConfig(migration.mapping_for_write(pad.ram(5), 110))
        steps = [dict(event=e, delay=d, target=dict(type="simulate_joystick_left", axis_x=x, axis_y=0))
                 for e, d, x in ((1, 0, 127), (0, 20, 127), (1, 20, 0))]
        cfg.set_macro(5, steps, name="Original")
        pad.configs[0][5] = pad.stored_configs[0][5] = bytes(cfg.blob)
        args = ("--experimental", "macro", "6", "--copy-from", "5")
        copied = run_cli(pad, *args, "--name", "Copy", "--mode", "press_loop_wait", "--interval", "37", "--bind", "m2")
        self.assertEqual(copied, dict(macro_id=6, name="Copy", type="press_loop_wait", interval=37, steps=steps))
        self.assertEqual(run_cli(pad, "macro", "5"), cfg.macro(5))
        self.assertEqual(run_cli(pad, "bind", "m2")["activators"][0]["target"]["macro_id"], 6)
        with self.assertRaisesRegex(ValueError, "already exists"):
            run_cli(pad, *args)

    def test_stick_release_ignores_coordinates_and_old_macros_remain_repairable(self):
        for side in ("left", "right"):
            for axis in ("axis_x", "axis_y"):
                centre = dict(type=f"simulate_joystick_{side}", axis_x=0, axis_y=0)
                moved = dict(centre, **{axis: 127})
                first = dict(target=moved, event=1, delay=0)
                release = dict(target=moved, event=0, delay=20)
                last = dict(target=centre, event=1, delay=20)
                for bad in ([release, last], [first, release, last]):
                    with self.assertRaisesRegex(ValueError, "Release centres"):
                        vader5_edit.edited(self.current, dict(macros=[dict(macro_id=7, steps=bad)]))
                    stored = self.current.copy()
                    stored.mapping.set_macro(7, bad)
                    copy = vader5_backup.unpack_config(vader5_backup.pack_config(stored))
                    self.assertEqual(copy.mapping.macro(7)["steps"], bad)
                    self.assertIn("Release centres", describe_vader(copy.mapping.blob)["playback_warnings"][0])
                    with self.assertRaisesRegex(ValueError, "Release centres"):
                        copy.mapping.set_macro(7, bad + bad, rules=rules.VADER_7228)
                with self.assertRaisesRegex(ValueError, "Release centres"):
                    copy.mapping.set_macro(7, [dict(first, event=0), release, last], rules=rules.VADER_7228)
                for event in (0, 1):
                    repaired = dict(macro_id=7, steps=[first, dict(last, event=event)])
                    self.current = vader5_edit.edited(copy, dict(macros=[repaired]))
                    self.assertNotIn("playback_warnings", describe_vader(self.current.mapping.blob))
                warnings = playback.macro_playback_warnings([first, dict(release, delay=0)])
                self.assertTrue(any("same time" in w for w in warnings))

    def test_pulses_clip_only_interruptible_modes_and_resolve_macros_in_the_same_layer(self):
        cfg = self.current.mapping
        ref = dict(type="macro", macro_id=7)
        cfg.set_macro(7, [dict(delay=50, key="x", event=1)], "press_hold")
        cfg.set_macro(7, [], layer=1)
        for kind in ("pulse_press", "pulse_release", "timing_single", "simple"):
            cfg.set_activators("c", [dict(type=kind, target=ref)], layer=1)
            for mode in ("press_once", "press_loop_immediate", "press_loop_wait", "press_hold"):
                for delay in (18, 19, 50):
                    steps = [dict(delay=delay, key="x", event=1)]
                    if mode != "press_hold":
                        steps.append(dict(delay=25, key="x", event=0))
                    cfg.set_macro(7, steps, mode, layer=1)
                    reported = describe_vader(cfg.blob).get("playback_warnings", [])
                    draft = playback.macro_binding_warnings(cfg, cfg.macro(7, layer=1), layer=1)
                    clipped = kind != "simple" and mode in ("press_loop_immediate", "press_hold")
                    self.assertEqual(bool(reported), clipped)
                    self.assertEqual(bool(draft), clipped)
                    if clipped:
                        self.assertIn("Layer 1 C. Macro 7.", reported[0])
                        self.assertIn("19 ms", draft[0])
                        self.assertEqual("before the first" in reported[0], delay >= 19)
        cfg.set_macro(7, [dict(delay=0, key="x", event=1), dict(delay=12, key="x", event=0)],
                      "press_loop_immediate", layer=1)
        cfg.set_activators("c", [dict(type="pulse_press", target=ref)], layer=1)
        self.assertNotIn("playback_warnings", describe_vader(cfg.blob))

    def test_hold_release_and_remaining_output_under_a_pulse(self):
        steps = [dict(key="x", delay=0, event=1), dict(key="x", delay=10, event=0)]
        cfg = self.current.mapping
        cfg.set_macro(1, steps, "press_hold")
        for kind in ("pulse_press", "pulse_release", "timing_single"):
            cfg.set_activators("m1", [dict(type=kind, target=dict(type="macro", macro_id=1))])
            for delay, clipped in ((10, False), (19, False), (20, True)):
                cfg.set_macro(1, [steps[0], dict(steps[1], delay=delay)])
                self.assertEqual(bool(playback.macro_binding_warnings(cfg, cfg.macro(1), layer=0)), clipped)
            cfg.set_macro(1, [*steps, dict(key="b", delay=5, event=1)])
            self.assertIn("19 ms", describe_vader(cfg.blob)["playback_warnings"][0])
            restored = vader5_backup.unpack_config(vader5_backup.pack_config(self.current))
            self.assertEqual(restored.mapping.blob, cfg.blob)
            restored.mapping.set_macro(2, copy_of=1, rules=rules.VADER_7228)
            self.assertEqual(restored.mapping.macro(2)["steps"], cfg.macro(1)["steps"])

    def test_key_chords_across_pulses_and_macro_timestamps(self):
        for targets, label in (([dict(type="btn_keyboard", key_id=i) for i in range(4, 8)], "keyboard"),
                               ([dict(type="btn_consumer", consumer_id=i) for i in range(2)], "consumer")):
            for kind in ("pulse_press", "pulse_release"):
                pulse = [dict(type=kind, target=t) for t in targets]
                self.assertIn(label, playback.button_playback_warnings(pulse)[0])
                self.assertFalse(playback.button_playback_warnings(pulse[:-1]))
            held = [dict(type="simple", target=t) for t in targets[1:]]
            self.assertFalse(playback.button_playback_warnings([pulse[0], *held]))
            for kind in ("pulse_press", "timing_long", "timing_double", "toggle"):
                self.assertIn(label, playback.button_playback_warnings([dict(pulse[0], type=kind), *held])[0])
            single = dict(pulse[0], type="timing_single")
            self.assertFalse(playback.button_playback_warnings([single, *held]))
            self.assertIn(label, playback.button_playback_warnings([single, *pulse[1:]])[0])
            for gap in (0, 5):
                presses = [dict(target=t, event=1, delay=gap) for t in targets]
                releases = [dict(target=t, event=0, delay=30) for t in targets]
                self.assertIn(label, playback.macro_playback_warnings(presses + releases)[0])
                self.assertFalse(playback.macro_playback_warnings([s for pair in zip(presses, releases) for s in pair]))
                # The last press and first release share a timestamp.
                releases[0]["delay"] = 0
                self.assertFalse(any(label in w for w in playback.macro_playback_warnings(presses + releases)))

    def test_pro_cli_uses_measured_guards_and_macro_binding_warnings(self):
        pad = pad_for(110)
        pad.main_firmware = 0x9086
        centre = dict(type="simulate_joystick_left", axis_x=0, axis_y=0)
        with self.assertRaisesRegex(ValueError, "Release centres"):
            run_cli(pad, "--experimental", "macro", "7", "--step", "0", "release", json.dumps(dict(centre, axis_x=127)),
                    "--step", "20", "release", json.dumps(centre))
        with self.assertRaisesRegex(ValueError, "Base"):
            run_cli(pad, "--experimental", "bind", "m1", "--action", "simple", "layer-hold:0")
        self.assertFalse(any(cmd in (0xa4, 0xa7) for cmd, _ in pad.history))
        run_cli(pad, "--experimental", "macro", "7", "--step", "19", "press", "x", "--mode", "press_hold")
        result = run_cli(pad, "--experimental", "bind", "m1", "--action", "pulse_press",
                         json.dumps(dict(type="macro", macro_id=7)))
        self.assertIn("19 ms", result["playback_warnings"][0])
        self.assertIn("19 ms", run_cli(pad, "bind", "m1")["playback_warnings"][0])

    def test_refuse_new_stuck_actions_but_preserve_controls_and_allow_repairs(self):
        for target, kinds in ((TURBO, ("pulse_press", "pulse_release", "timing_single")),
                              (SHIFT, ()), (TOGGLE_SHIFT, ("pulse_release",))):
            for kind in gpa6_actions.ACTIVATORS:
                action = dict(type=kind, target=target)
                if kind in kinds:
                    with self.assertRaisesRegex(ValueError, "after release"):
                        self.bind([action])
                else:
                    edited = self.bind([action])
                    self.assertEqual(edited.mapping.activators("m1"), [action])
        stuck = dict(type="pulse_press", target=TURBO)
        custom = [stuck, stuck, dict(type="pulse_release", target=SHIFT), dict(type="simple", target="x")]
        self.current.mapping.set_activators("m1", custom)
        blob = bytes(self.current.mapping.blob)
        self.assertNotIn("playback_warnings", inspection.describe(blob))
        warnings = describe_vader(blob)["playback_warnings"]
        self.assertEqual(len(warnings), 3)
        self.assertTrue(all("Layer 0 M1" in w and "after release" in w for w in warnings))
        self.assertEqual(vader5_backup.unpack_config(vader5_backup.pack_config(self.current)).mapping.blob, blob)
        for i in range(1, 4):
            self.current = self.bind(custom[i:])
            warnings = describe_vader(self.current.mapping.blob).get("playback_warnings", [])
            self.assertEqual(len(warnings), 3 - i)
        self.assertEqual(self.current.mapping.activators("m1")[0]["target"]["id"], "x")

    def test_toggle_shift_repair_and_double_toggle_advisory(self):
        for kind in ("pulse_release", "timing_single"):
            stored = dict(type=kind, target=TOGGLE_SHIFT)
            self.current.mapping.set_activators("m1", [stored])
            copy = vader5_backup.unpack_config(vader5_backup.pack_config(self.current))
            self.assertEqual(copy.blocks(), self.current.blocks())
            warnings = describe_vader(copy.mapping.blob)["playback_warnings"]
            self.assertIn("While held with Toggle Shift", warnings[0])
            self.current = self.bind([dict(stored, type="simple")])
            self.assertNotIn("playback_warnings", describe_vader(self.current.mapping.blob))
        edited = self.bind([dict(type="toggle", target=TOGGLE_SHIFT)])
        self.assertIn("skip a press", describe_vader(edited.mapping.blob)["playback_warnings"][0])

    def test_shift_on_release_can_alternate_or_leave_on_a_long_press(self):
        pad = pad_for(110)
        pad.main_firmware = 0x9086
        run_cli(pad, "--experimental", "layer-add", "1")
        for kind in ("pulse_release", "timing_single"):
            result = run_cli(pad, "--experimental", "bind", "m1", "--action", kind, "layer-hold:1")
            self.assertIn("alternates", result["playback_warnings"][0])
        result = run_cli(pad, "--experimental", "bind", "m1",
                         "--action", "timing_single", "layer-toggle:1", "--action", "timing_long", "x")
        self.assertIn("re-enter", result["playback_warnings"][0])
        self.assertEqual(len(result["activators"]), 2)

    def test_pro_cli_blocks_before_transport_and_respects_firmware_gate(self):
        pad = pad_for(110)
        pad.main_firmware = 0x9086
        args = ("--experimental", "bind", "m1", "--action", "pulse_press", json.dumps(TURBO))
        with self.assertRaisesRegex(ValueError, "Turbo"):
            run_cli(pad, *args)
        self.assertFalse(any(cmd in (0xa4, 0xa7) for cmd, _ in pad.history))
        pad.main_firmware = 0x9068
        self.assertNotIn("playback_warnings", run_cli(pad, *args))
        pad.main_firmware = 0x9086
        self.assertIn("Turbo", run_cli(pad, "bind", "m1")["playback_warnings"][0])
        run_cli(pad, "--experimental", "bind", "m1", "--action", "simple", json.dumps(TURBO))
        self.assertNotIn("playback_warnings", run_cli(pad, "bind", "m1"))

    def test_chord_limits_are_advisory_and_apply_to_simultaneous_actions_only(self):
        keys = ("a", "b", "x", "y", "lb")
        for i, key in enumerate(keys):
            self.current.mapping.set_macro(i, [dict(key=key, event=1, delay=0), dict(key=key, event=0, delay=20)])
        for limit, targets in ((2, [dict(TURBO, button_id=k) for k in keys]),
                               (4, [dict(type="macro", macro_id=i) for i in range(5)]),
                               (3, [dict(type="btn_keyboard", key_id=i) for i in range(4, 9)]),
                               (1, [dict(type="btn_consumer", consumer_id=i) for i in range(5)]),
                               (5, [dict(type="btn_mouse", mouse_id=i) for i in range(5)]),
                               (5, keys)):
            actions = [dict(type="simple", target=t) for t in targets]
            self.assertNotIn("playback_warnings", describe_vader(self.bind(actions[:limit]).mapping.blob))
            if limit < 5:
                repeated = [actions[0], *actions[:limit]]
                self.assertNotIn("playback_warnings", describe_vader(self.bind(repeated).mapping.blob))
            for order in (actions, actions[::-1]):
                decoded = describe_vader(self.bind(order).mapping.blob)
                self.assertEqual("playback_warnings" in decoded, limit < 5)
        self.assertIn("physical hold", playback.button_playback_warnings([dict(type="toggle", target=SHIFT)])[0])

    def test_silent_target_diagnostics_include_zones_and_macros(self):
        for value in range(256):
            target = dict(type="btn_consumer", consumer_id=value)
            self.assertEqual(bool(playback.target_playback_warning(target)), not (value <= 12 or 100 <= value <= 112))
        for value in (0, 255):
            self.assertFalse(playback.target_playback_warning(dict(type="btn_keyboard", key_id=value, modifier=1)))
        config = self.current.mapping
        for silent in (dict(type="btn_consumer", consumer_id=13), dict(type="btn_keyboard", key_id=0)):
            with self.assertRaisesRegex(ValueError, "no output"):
                self.bind([dict(type="simple", target=silent)])
            config.set_activators("m1", [dict(type="simple", target=silent)])
            zone = dict(start=64, stop=255, target=silent)
            config.set_trigger_zones("left", [zone])
            config.set_stick_zones("right", [dict(zone, dir="up")])
            config.set_macro(1, [dict(target=silent, event=1, delay=0), dict(target=silent, event=0, delay=20)])
            warnings = describe_vader(config.blob)["playback_warnings"]
            self.assertEqual(len(warnings), 4)
            self.assertTrue(all("no output" in w for w in warnings))

    def test_simultaneous_turbo_and_macro_limits_across_activators(self):
        keys = ("a", "b", "x", "y", "lb")
        turbo = [dict(type=kind, target=dict(TURBO, button_id=key))
                 for kind, key in zip(("simple", "simple", "timing_long"), keys)]
        self.assertIn("2 Turbo buttons", playback.button_playback_warnings(turbo)[0])
        turbo[1]["type"] = "timing_double"  # Double and Long are alternatives.
        self.assertFalse(playback.button_playback_warnings(turbo))
        actions = [dict(type="simple", target=dict(type="macro", macro_id=i)) for i in range(5)]
        self.assertIn("4 macros", playback.button_playback_warnings(actions)[0])
        actions[0]["type"] = "timing_long"
        self.assertFalse(playback.button_playback_warnings(actions))
        for duration in (20, 299, 300, 500):
            for i, key in enumerate(keys):
                steps = [dict(key=key, event=1, delay=0), dict(key=key, event=0, delay=duration)]
                self.current.mapping.set_macro(i, steps)
            for kind in ("timing_long", "toggle", "pulse_press"):
                actions[0]["type"] = kind
                cfg = self.bind(actions).mapping
                warnings = describe_vader(cfg.blob).get("playback_warnings", [])
                slower = replace(rules.VADER_7228, long_press_ms=450)
                predicted = inspection.playback_issues(cfg.blob, rules=slower)
                self.assertEqual(bool(predicted), kind != "timing_long" or duration >= 450)
                if kind != "timing_long" or duration >= 300:
                    self.assertIn("4 macros", warnings[0])
                else:
                    self.assertFalse(warnings)

    def test_overlapping_macro_and_direct_chords_respect_timestamps(self):
        for targets, label in (([dict(type="btn_keyboard", key_id=k) for k in range(4, 8)], "keyboard"),
                               ([dict(type="btn_consumer", consumer_id=k) for k in range(2)], "consumer")):
            cfg = self.current.mapping
            for delay in (0, 19, 20):
                actions = []
                for i, target in enumerate(targets):
                    steps = [dict(target=target, event=1, delay=delay if i == 0 else 0),
                             dict(target=target, event=0, delay=20)]
                    cfg.set_macro(i, steps)
                    actions.append(dict(type="simple", target=dict(type="macro", macro_id=i)))
                cfg.set_activators("m1", actions)
                warnings = describe_vader(cfg.blob).get("playback_warnings", [])
                self.assertEqual(any(label in w for w in warnings), delay < 20)
                draft = cfg.macro(0)
                draft["steps"][0]["delay"] = 20 if delay < 20 else 0
                warnings = playback.macro_binding_warnings(cfg, draft, layer=0)
                self.assertEqual(any(label in w for w in warnings), delay == 20)
                for kind in ("simple", "pulse_press"):
                    mixed = [actions[0], *(dict(type=kind, target=t) for t in targets[1:])]
                    warnings = playback.button_playback_warnings(mixed, macros=cfg.macros())
                    self.assertEqual(any(label in w for w in warnings), kind == "simple" or delay < 19)

    def test_release_macro_advisory_depends_on_when_a_playback_slot_opens(self):
        cfg = self.current.mapping
        for i, key in enumerate(("a", "b", "x", "y", "lb")):
            cfg.set_macro(i, [dict(key=key, event=1, delay=0), dict(key=key, event=0, delay=500)])
        for onset in ("simple", "pulse_press"):
            for release in ("pulse_release", "timing_single"):
                actions = [dict(type=onset if i < 4 else release, target=dict(type="macro", macro_id=i))
                           for i in range(5)]
                edited = self.bind(actions)
                self.assertEqual(edited.mapping.activators("m1"), actions)
                warnings = describe_vader(edited.mapping.blob)["playback_warnings"]
                self.assertEqual(len(warnings), 1)
                self.assertIn("500 ms or less", warnings[0])
                self.assertIn("4 macros", warnings[0])
                draft = cfg.macro(0)
                draft["steps"][1]["delay"] = 20
                self.assertIn("20 ms or less", playback.macro_binding_warnings(edited.mapping, draft, layer=0)[0])
                self.assertFalse(playback.button_playback_warnings(actions[1:], macros=cfg.macros()))
                self.assertFalse(playback.button_playback_warnings(actions))
        actions = [dict(type="pulse_press" if i < 4 else "pulse_release", target=dict(type="macro", macro_id=i))
                   for i in range(5)]
        steps = cfg.macro(0)["steps"]
        cfg.set_macro(0, steps, "press_loop_wait")
        self.assertIn("500 ms or less", playback.button_playback_warnings(actions, macros=cfg.macros())[0])
        for mode in ("press_loop_immediate", "press_hold"):
            cfg.set_macro(0, steps[:1] if mode == "press_hold" else steps, mode)
            actions[0]["type"] = "pulse_press"
            self.assertTrue(any("18 ms or less" in warning for warning in
                                playback.button_playback_warnings(actions, macros=cfg.macros())))
            actions[0]["type"] = "simple"
            self.assertFalse(playback.button_playback_warnings(actions, macros=cfg.macros()))
        cfg.set_macro(0, [])
        self.assertFalse(playback.button_playback_warnings(actions, macros=cfg.macros()))

    def test_trigger_macro_pressure_and_release_are_advisory(self):
        for side in ("left", "right"):
            for press, release in ((0, 0), (0, 255), (127, 255), (255, 0)):
                steps = [dict(event=event, delay=delay, target=dict(type=f"simulate_linear_{side}", linear_value=v))
                         for event, delay, v in ((1, 0, press), (0, 20, release))]
                result = vader5_edit.edited(self.current, dict(macros=[dict(macro_id=1, steps=steps)]))
                copy = vader5_backup.unpack_config(vader5_backup.pack_config(result))
                self.assertEqual(copy.mapping.macro(1)["steps"], steps)
                issues = describe_vader(copy.mapping.blob).get("playback_warnings", [])
                self.assertEqual(any("zero trigger press" in w for w in issues), press == 0)
                self.assertEqual(any("Release ignores" in w for w in issues), release != 0)

    def test_pro_dead_zone_includes_every_node_at_the_first_input(self):
        zone = dict(start=64, stop=180)
        for start, points, missed in (((64, 0), [(64, 185)], True), ((64, 185), [], True),
                                      ((64, 0), [(65, 185)], False)):
            curve = dict(start=start, points=points, end=(100, 255))
            warning = playback.zone_playback_warning("trigger", zone, curve=curve, advice=False)
            self.assertEqual("skips its range" in warning, missed)

    def test_trigger_bypass_and_second_pull_advice(self):
        zone = dict(start=64, stop=180)
        for build in (rules.VADER_7228, rules.APEX_PRO_9086):
            bypass = dict(start=(125, 70), end=(125, 90), points=[(125, 40)])
            self.assertEqual(playback.trigger_zone_limits(bypass, rules=build), (6, 250, -1))
            self.assertFalse(playback.zone_playback_warning("trigger", zone, curve=bypass, rules=build))
            self.assertFalse(playback.zone_playback_warning("stick", dict(zone, dir="up"), curve=bypass))
        for build, curve, low, limit in (
                (rules.APEX_PRO_9086, dict(start=(0, 176), end=(255, 255), points=[]), 64, 181),
                (rules.VADER_7228, dict(start=(59, 0), end=(64, 255), points=[]), 22, 56)):
            for stop in (limit - 1, limit):
                interval = dict(start=low, stop=stop)
                self.assertFalse(playback.zone_playback_warning("trigger", interval, curve=curve,
                                                               rules=build, advice=False))
                warning = playback.zone_playback_warning("trigger", interval, curve=curve, rules=build)
                self.assertEqual("after a full pull" in warning, stop < limit)

    def test_jump_only_trigger_entry_warns_without_blocking_a_reachable_zone(self):
        for end, stop in ((146, 149), (146, 151), (140, 149)):
            zone = dict(start=147, stop=stop, target="a")
            curve = dict(points=[(126, 0), (128, 179)], end=(255, end))
            changed = vader5_edit.edited(self.current, dict(
                curves=[dict(control="trigger", side="left", **curve)],
                zones=[dict(control="trigger", side="left", zones=[zone])]))
            for build in (rules.VADER_7228, rules.APEX_PRO_9086):
                self.assertFalse(playback.zone_playback_warnings(
                    changed.mapping, previous=self.current.mapping, rules=build))
                reported = playback.zone_playback_warnings(changed.mapping, rules=build)
                self.assertEqual(any("gradual squeeze" in w for w in reported), (end, stop) == (146, 149))

    def test_inverted_trigger_jump_can_reenter_after_a_low_sample_above_five(self):
        config = self.current.mapping
        config.set_trigger_zones("left", [dict(start=64, stop=180, target="x")])
        for bottom in (5, 6):
            config.set_response_curve("trigger", "left", start=(0, 255), end=(255, bottom),
                                      points=[(1, 255), (254, 185)])
            self.assertEqual(bool(playback.zone_playback_warnings(config, rules=rules.VADER_7228)), bottom == 5)

    def test_trigger_entry_uses_stored_fixed_point_slopes_and_gpa6_sample_spacing(self):
        for points, start, stop, active in (([(120, 120), (132, 197)], 132, 134, True),
                                            ([(124, 121), (130, 189)], 150, 155, False),
                                            ([(124, 121), (130, 189)], 149, 155, True),
                                            ([(124, 121), (130, 189)], 150, 160, True)):
            curve = dict(control="trigger", side="left", start=(0, 0), end=(255, 255), points=points)
            zones = dict(control="trigger", side="left", zones=[dict(start=start, stop=stop, target="x")])
            candidate = self.current.copy()
            candidate.mapping.set_response_curve(**curve)
            candidate.mapping.set_trigger_zones("left", zones["zones"])
            self.assertFalse(playback.zone_playback_warnings(candidate.mapping))  # Pro has 1,024 samples.
            self.assertEqual(bool(playback.zone_playback_warnings(candidate.mapping, rules=rules.VADER_7228)), not active)
            edits = dict(curves=[curve], zones=[zones])
            if active:
                self.assertEqual(vader5_edit.edited(self.current, edits).blocks(), candidate.blocks())
            else:
                with self.assertRaisesRegex(ValueError, "never activates"):
                    vader5_edit.edited(self.current, edits)
            self.assertEqual(vader5_backup.unpack_config(vader5_backup.pack_config(candidate)).blocks(),
                             candidate.blocks())

    def test_repeated_tap_needs_an_intervening_release_frame(self):
        for key in ("x", "lt", "rt"):
            for gap in (0, 1):
                steps = [dict(key=key, event=e, delay=d) for e, d in ((1, 0), (0, 20), (1, gap), (0, 20))]
                warnings = playback.macro_playback_warnings(steps)
                self.assertEqual(any("Step 3. Release and the next press" in w for w in warnings), gap == 0)
                steps[2]["key"] = steps[3]["key"] = "y"
                self.assertFalse(playback.macro_playback_warnings(steps))

    def test_macro_taps_use_elapsed_time_per_output_and_allow_simultaneous_chords(self):
        steps = [dict(key=key, event=e, delay=0) for e in (1, 0) for key in ("x", "y")]
        for mode in ("press_once", "press_loop_immediate"):
            self.current.mapping.set_macro(1, steps, mode)
            warnings = describe_vader(self.current.mapping.blob)["playback_warnings"]
            self.assertEqual(len(warnings), 2)
            self.assertIn("macro 1. Step 3", warnings[0])
            self.assertEqual(self.current.mapping.macro(1)["steps"], steps)
        steps[2]["delay"] = 1
        self.assertFalse(playback.macro_playback_warnings(steps))


if __name__ == "__main__":
    unittest.main()
