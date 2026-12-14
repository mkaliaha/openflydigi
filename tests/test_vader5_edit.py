#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""GPA6 edit files and command-line recovery on an isolated bus."""
from collections import deque
from functools import partial
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from flydigi import gpa6, mock, registry
from flydigi.application import vader5_edit
from flydigi.codecs.gpa6 import blocks
from flydigi.domain import vader5 as drafts
from flydigi.drivers import vader5
from flydigi.storage import vader5 as backup
from flydigi.application.settings import SettingChange, set_setting, set_settings
from flydigi.drivers.settings import ProfileSettings
from flydigi.mock.apex6 import FakeVader5


def binding(source, target, layer=0):
    return {"layer": layer, "source": source, "activators": [{"type": "simple", "target": target}]}


def macro(key):
    return {"macro_id": 1, "name": "Tap " + key, "macro_type": "press_once",
            "steps": [{"key": key, "event": 1, "delay": 0}, {"key": key, "event": 0, "delay": 17}]}


class EditTests(unittest.TestCase):
    def setUp(self):
        self.pad = FakeVader5()
        self.current = vader5.read_config(self.pad, expected_uid=self.pad.uid)
        self.original = self.current.blocks()
        self.pad.history.clear()

    def tearDown(self):
        self.assertEqual(self.original, self.current.blocks())
        self.assertFalse(self.pad.history)

    def test_scoped_macro_edits_and_shift_preserve_unrelated_names_and_bindings(self):
        target = {"type": "macro", "macro_id": 1}
        first = vader5_edit.edited(self.current, {
            "add_layer": 3, "macros": [macro("x"), {**macro("b"), "layer": 3}],
            "bindings": [binding("c", target), binding("z", target, 3),
                         binding("m6", {"type": "layer_hold", "layer_id": 3})],
        })
        self.assertEqual(first.mapping.layer_ids(), [0, 1, 2, 3])
        self.assertEqual(first.mapping.macro(1)["steps"], macro("x")["steps"])
        self.assertEqual(first.mapping.activators("c")[0]["target"], target)
        second = vader5_edit.edited(first, {"macros": [{"macro_id": 1, "delete": True}]})
        self.assertIsNone(second.mapping.activators("c"))
        self.assertEqual(second.mapping.macro(1, layer=3)["name"], "Tap b")
        self.assertEqual(second.mapping.activators("z", layer=3)[0]["target"], target)
        self.assertEqual(second.mapping.activators("m6"), first.mapping.activators("m6"))
        for ram in (1, 4, 6):
            self.assertEqual(second.blocks()[ram], self.original[ram])

    def test_only_real_mapping_changes_upgrade_xmul(self):
        self.current.lighting = blocks.encode_lighting({"base": {"mode": 0}, "vibration": True})
        self.original = self.current.blocks()
        candidate = vader5_edit.edited(self.current, {
            "bindings": [{"source": "m2", "activators": None}],
            "settings": {"sleep_time": 14, "local_mapping": True},
            "lighting": {"mode": 5, "config": {"brightness": 30, "speed": 42}},
            "vibration": {"left": {"enabled": False}, "grips": {"enabled": True}},
        })
        self.assertEqual(candidate.blocks()[5], self.original[5])
        self.assertTrue(candidate.settings()["local_mapping"])
        self.assertEqual(candidate.settings()["sleep_time"], 14)
        self.assertTrue(blocks.lighting_config(candidate.lighting)["vibration"])
        self.assertFalse(candidate.vibration("left")["enabled"])
        self.assertEqual(candidate.blocks()[6][12:], self.original[6][12:])

    def test_undoing_factory_curve_midpoints_leaves_only_the_motor_edit(self):
        for control in ("stick", "trigger"):
            draft = self.current.copy()
            draft.upgrade_mapping()
            draft.mapping.set_response_curve(control, "left", points=[(128, 128)])
            vader5_edit.keep_original_layout(draft, self.current)
            self.assertNotEqual(draft.mapping.blob, self.original[5])
            draft.mapping.set_response_curve(control, "left", points=[])
            draft.set_vibration("left", enabled=False)
            vader5_edit.keep_original_layout(draft, self.current)
            self.assertEqual(draft.mapping.blob, self.original[5])
            self.assertEqual([step.ram for step in drafts.plan(self.current, draft).steps], [6])

    def test_undo_restores_nonzero_slots_after_unrelated_edits_move_sections(self):
        first = dict(start=64, stop=180, dir="up", target="x")
        second = dict(start=80, stop=230, dir="left", target="y")
        before = self.current.copy()
        before.upgrade_mapping()
        before.mapping.ensure_layer(1)
        # A previous edit left nonzero bytes in the inactive second slots.
        before.mapping.set_stick_zones("left", [first, second], layer=1)
        before.mapping.set_stick_zones("left", [first], layer=1)
        before.mapping.set_response_curve("stick", "right", points=[(64, 80), (150, 100)])
        before.mapping.set_response_curve("stick", "right", points=[(64, 80)])
        expected = vader5_edit.edited(before, {
            "bindings": [binding("m1", "x")],
            "curves": [dict(control="trigger", side="left", points=[[120, 80]])],
        })
        draft = expected.copy()
        draft.mapping.set_stick_zones("left", [first, dict(second, target="a")], layer=1)
        draft.mapping.set_stick_zones("left", [first], layer=1)
        draft.mapping.set_response_curve("stick", "right", points=[(64, 80), (200, 190)])
        draft.mapping.set_response_curve("stick", "right", points=[(64, 80)])
        self.assertNotEqual(draft.mapping.blob, expected.mapping.blob)
        vader5_edit.keep_original_layout(draft, before)
        self.assertEqual(draft.blocks(), expected.blocks())

    def test_undo_motion_midpoints_keeps_other_motion_edits(self):
        before = vader5_edit.edited(self.current, {"tilt_stick": {"invert_y": True},
                                                   "stick_mouse": {"source": "left_stick"}})
        expected = vader5_edit.edited(before, {"tilt_stick": {"invert_x": True}})
        draft = expected.copy()
        for feature in ("tilt_stick", "stick_mouse"):
            draft.mapping.set_motion_mapping(feature, {"curve": {"points": [(70, 90)]}})
            draft.mapping.set_motion_mapping(feature, {"curve": {"points": []}})
        vader5_edit.keep_original_layout(draft, before)
        self.assertEqual(draft.blocks(), expected.blocks())
        before = vader5_edit.edited(self.current, {"gyro": {"target": "right stick"}})
        draft = before.copy()
        draft.mapping.set_motion_curve(points=[(64, 120)])
        draft.mapping.set_motion_curve(points=[])
        vader5_edit.keep_original_layout(draft, before)
        self.assertEqual(draft.blocks(), before.blocks())

    def test_clear_explicit_conflicting_zones_before_upgrade(self):
        old = self.current.mapping.copy()
        old.ensure_layer(1)
        clears = []
        for side, layer in (("left", 0), ("left", 1), ("right", 0)):
            old.set_response_curve("trigger", side, start=(10, 0), end=(235, 255))
            old.set_trigger_zones(side, [dict(start=30, stop=192, target="x")], layer=layer)
            clears.append(dict(control="trigger", side=side, layer=layer, zones=[]))
        before = drafts.Config({**self.original, 5: bytes(old.blob)}, self.current.source)
        drafts.validate(before)
        for partial in (clears[:-1], clears[1:], [clears[0], clears[2]]):
            with self.assertRaisesRegex(ValueError, "cannot migrate"):
                vader5_edit.edited(before, {"zones": partial})
        repaired = vader5_edit.edited(before, {"zones": clears, "bindings": [binding("m1", "x")]})
        self.assertEqual(before.mapping.blob, old.blob)
        self.assertEqual(blocks.mapping_header(repaired.mapping.blob)["version"], "1.10")
        self.assertEqual(repaired.mapping.activators("m1")[0]["target"]["id"], "x")
        for side in ("left", "right"):
            self.assertEqual(repaired.mapping.response_curve("trigger", side), old.response_curve("trigger", side))
            for layer in (0, 1):
                self.assertEqual(repaired.mapping.trigger_zones(side, layer=layer), [])

    def test_reset_legacy_trigger_curve_keeps_base_and_shift_zones(self):
        old = self.current.mapping.copy()
        old.ensure_layer(1)
        old.set_response_curve("trigger", "left", start=(10, 0), end=(235, 255), points=[(120, 80)])
        for layer in (0, 1):
            old.set_trigger_zones("left", [dict(start=30, stop=192, target="x")], layer=layer)
        before = drafts.Config({**self.original, 5: bytes(old.blob)}, self.current.source)
        reset = dict(control="trigger", side="left", start=[0, 0], end=[255, 255], points=[])
        for partial in (dict(reset, side="right"), dict(reset, points=[[120, 80]])):
            with self.assertRaisesRegex(ValueError, "cannot migrate"):
                vader5_edit.edited(before, {"curves": [partial]})
        repaired = vader5_edit.edited(before, {"curves": [reset]})
        self.assertEqual(before.mapping.blob, old.blob)
        self.assertEqual(blocks.mapping_header(repaired.mapping.blob)["version"], "1.10")
        self.assertEqual(repaired.mapping.response_curve("trigger", "left"),
                         dict(start=(0, 0), end=(255, 255), points=[]))
        for layer in (0, 1):
            self.assertEqual(repaired.mapping.trigger_zones("left", layer=layer),
                             old.trigger_zones("left", layer=layer))

    def test_motion_switch_and_native_output_override(self):
        tilt = vader5_edit.edited(self.current, {
            "tilt_stick": {"axis_x": "acc_z", "activation_slots": [{"activation": "toggle", "button": "z"}]},
            "stick_mouse": {"source": "left_stick"},
            "zones": [{"control": "stick", "side": "left", "suspend_native_output": True}],
        })
        features = tilt.mapping.mapping_features()
        self.assertEqual(features["tilt_stick"]["axis_x"], "acc_z")
        self.assertEqual(features["stick_mouse"]["source"], "left_stick")
        self.assertEqual(features["zone_suspend"], {0: {"stick_left": True}})
        with self.assertRaises(ValueError):
            vader5_edit.edited(tilt, {"gyro": {"target": "mouse"}})
        gyro = vader5_edit.edited(tilt, {
            "tilt_stick": None, "stick_mouse": None, "gyro": {"target": "mouse"},
            "zones": [{"control": "stick", "side": "left", "suspend_native_output": None}],
        })
        self.assertEqual(gyro.mapping.mapping_features(), {})
        self.assertEqual(gyro.mapping.motion()["target"], 3)

    def test_explicit_clears_repair_legacy_zone_records_even_on_linear_curves(self):
        source = self.current.copy()
        source.mapping.ensure_layer(1)
        source.mapping.set_trigger_zones("left", [dict(start=0, stop=0, target="a")])
        source.mapping.set_trigger_zones("right", [dict(start=1, stop=200,
            target={"type": "layer_hold", "layer_id": 1})])
        source.mapping.set_stick_zones("left", [dict(start=20, stop=20, dir="up", target="x")], layer=1)
        before = drafts.Config(source.blocks(), source.source)
        drafts.validate(before)
        clears = [dict(control="trigger", side="left", zones=[]),
                  dict(control="trigger", side="right", zones=[]),
                  dict(control="stick", side="left", layer=1, zones=[])]
        for missing in clears:
            with self.assertRaisesRegex(ValueError, "zone"):
                vader5_edit.edited(before, {"zones": [item for item in clears if item != missing]})
        repaired = vader5_edit.edited(before, {"zones": clears})
        self.assertEqual(blocks.mapping_header(repaired.mapping.blob)["version"], "1.10")
        for side in ("left", "right"):
            self.assertEqual(repaired.mapping.trigger_zones(side), [])
        self.assertIsNone(repaired.mapping.stick_zones("left", layer=1))
        self.assertEqual(before.blocks(), source.blocks())

    def test_zone_playback_limits_apply_to_edits_and_preserve_existing_records(self):
        def change(control, start, **options):
            entry = dict(start=start, stop=255, target="x")
            if control == "stick":
                entry["dir"] = options.pop("dir", "up")
            return {"zones": [dict(control=control, side="left", zones=[entry], **options)]}

        for control in ("trigger", "stick"):
            for start in range(251, 255):
                with self.assertRaisesRegex(ValueError, "never activates"):
                    vader5_edit.edited(self.current, change(control, start))
            for start in (6 if control == "trigger" else 0, 250):
                edited = vader5_edit.edited(self.current, change(control, start))
                self.assertNotIn("playback_warnings", edited.describe_mapping())
        for start in range(6):
            with self.assertRaisesRegex(ValueError, "held after release"):
                vader5_edit.edited(self.current, change("trigger", start))
        for mode in ("4way", "4way_overlap"):
            with self.assertRaisesRegex(ValueError, "8 directions"):
                vader5_edit.edited(self.current, change("stick", 20, dir="up_left", angle_mode=mode))
        saved = self.current.copy()
        saved.upgrade_mapping()
        bad = dict(start=0, stop=255, target="x")
        saved.mapping.set_trigger_zones("left", [bad, bad])
        saved = backup.unpack_config(backup.pack_config(saved))
        self.assertEqual(len(saved.describe_mapping()["playback_warnings"]), 2)
        first = vader5_edit.edited(saved, change("trigger", 0))
        self.assertEqual(len(first.mapping.trigger_zones("left")), 1)
        with self.assertRaisesRegex(ValueError, "held after release"):
            vader5_edit.edited(first, change("trigger", 1))
        with self.assertRaisesRegex(ValueError, "held after release"):
            vader5_edit.edited(first, {"zones": [dict(control="trigger", side="left", zones=[bad, bad])]})

    def test_response_only_edits_recheck_existing_trigger_zones_on_every_layer(self):
        zone = dict(control="trigger", side="right", layer=2, zones=[dict(start=64, stop=255, target="x")])
        before = vader5_edit.edited(self.current, {"add_layer": 2, "zones": [zone]})

        def change(**values):
            return vader5_edit.edited(before, {"curves": [dict(control="trigger", side="right", **values)]})

        for values in (dict(start=[0, 59]), dict(start=[20, 64]), dict(points=[[0, 64]])):
            with self.assertRaisesRegex(ValueError, "Layer 2 right trigger.*held after release"):
                change(**values)
        with self.assertRaisesRegex(ValueError, "never activates"):
            change(end=[255, 68])
        for values in (dict(start=[0, 58]), dict(end=[255, 69]), dict(end=[255, 0], points=[[128, 255]]),
                       dict(start=[0, 100], points=[[0, 0]])):
            result = change(**values)
            self.assertNotIn("playback_warnings", result.describe_mapping())
        before.mapping.set_response_curve("trigger", "right", start=(0, 64))
        snapshot = backup.unpack_config(backup.pack_config(before))
        self.assertIn("held after release", snapshot.describe_mapping()["playback_warnings"][0])
        self.assertEqual(change(start=[0, 0]).mapping.trigger_zones("right", layer=2),
                         before.mapping.trigger_zones("right", layer=2))

    def test_collapsed_response_uses_gpa6_travel_without_rewriting_coordinates(self):
        def edit(start, end, zone, last=127):
            return vader5_edit.edited(self.current, {
                "curves": [dict(control="trigger", side="left", start=[127, start], end=[last, end])],
                "zones": [dict(control="trigger", side="left", zones=[dict(zone, target="x")])]})

        low = dict(start=0, stop=180)
        with self.assertRaisesRegex(ValueError, "held after release"):
            edit(255, 80, low)
        edit(255, 80, low, last=128)
        mid = dict(start=64, stop=180)
        result = edit(0, 255, mid)
        curve = result.mapping.response_curve("trigger", "left")
        self.assertEqual((curve["start"], curve["end"]), ((127, 0), (127, 255)))
        with self.assertRaisesRegex(ValueError, "skips its range"):
            edit(0, 255, mid, last=128)

    def test_inverted_trigger_advice_checks_the_inactive_zone_floor_and_initial_entry(self):
        # A neighboring active zone or a different input history can change
        # the result. Single-zone sweep advice must not prevent the edit.
        for end, start, stop, missed in ((255, 0, 11, True), (255, 6, 11, True), (255, 6, 12, False),
                                         (135, 249, 250, True), (135, 248, 250, False)):
            changed = vader5_edit.edited(self.current, {
                "curves": [dict(control="trigger", side="left", start=[0, 255], end=[end, 0])],
                "zones": [dict(control="trigger", side="left", zones=[dict(start=start, stop=stop, target="x")])]})
            warnings = changed.describe_mapping().get("playback_warnings", [])
            self.assertEqual(any("gradual squeeze" in w for w in warnings), missed)

    def test_inverted_trigger_zone_releases_above_its_upper_edge(self):
        def change(rest, stop, end=0, start=64, **extra):
            return vader5_edit.edited(self.current, {
                "curves": [dict(control="trigger", side="left", start=[0, rest], end=[255, end], **extra)],
                "zones": [dict(control="trigger", side="left", zones=[dict(start=start, stop=stop, target="x")])]})

        for rest, stop in ((255, 180), (186, 180), (255, 250)):
            result = change(rest, stop)
            self.assertNotIn("playback_warnings", result.describe_mapping())
        for rest, stop in ((185, 180), (255, 251)):
            with self.assertRaisesRegex(ValueError, "held after release"):
                change(rest, stop)
        change(255, 180, start=0)
        with self.assertRaisesRegex(ValueError, "held after release"):
            change(185, 180, start=0)
        change(255, 180, end=175)
        with self.assertRaisesRegex(ValueError, "skips its range"):
            change(255, 180, end=176)
        with self.assertRaisesRegex(ValueError, "skips its range"):
            change(255, 180, points=[[126, 255], [126, 0]])

    def test_trigger_step_must_reach_a_zone_on_press_or_release(self):
        zone = dict(control="trigger", side="left", zones=[dict(start=64, stop=180, target="x")])
        before = vader5_edit.edited(self.current, {"zones": [zone]})

        def curve(x, y):
            return dict(control="trigger", side="left", points=[[64, 0], [x, y]])

        for x, y in ((64, 255), (64, 186), (65, 255)):
            with self.assertRaisesRegex(ValueError, "skips its range"):
                vader5_edit.edited(before, {"curves": [curve(x, y)]})
        for x, y in ((64, 175), (64, 180), (64, 185), (66, 255)):
            changed = vader5_edit.edited(before, {"curves": [curve(x, y)]})
            warnings = changed.describe_mapping().get("playback_warnings", [])
            self.assertEqual(any("after a full pull" in w for w in warnings), y in (180, 185))
        # A narrow zone entered only on the way down still works.
        zone["zones"][0]["stop"] = 65
        vader5_edit.edited(before, {"curves": [curve(66, 120)], "zones": [zone]})
        with self.assertRaisesRegex(ValueError, "skips its range"):
            vader5_edit.edited(before, {"curves": [curve(66, 121)], "zones": [zone]})
        # Full travel expands to 1023 on the internal 10-bit curve. At
        # input 240 the descending sweep reaches 163 (40.75) and re-enters.
        zone["zones"][0].update(start=39, stop=46)
        ramp = dict(control="trigger", side="left", points=[[237, 33], [237, 0]])
        vader5_edit.edited(before, {"curves": [ramp], "zones": [zone]})
        zone["zones"][0].update(start=7, stop=9)
        ramp["points"] = [[251, 2], [252, 255]]
        with self.assertRaisesRegex(ValueError, "skips its range"):
            vader5_edit.edited(before, {"curves": [ramp], "zones": [zone]})
        before.mapping.set_response_curve(**curve(64, 255))
        restored = backup.unpack_config(backup.pack_config(before))
        self.assertIn("skips its range", restored.describe_mapping()["playback_warnings"][0])
        zone["zones"][0].update(start=64, stop=255)
        repaired = vader5_edit.edited(restored, {"zones": [zone]})
        self.assertNotIn("playback_warnings", repaired.describe_mapping())

    def test_tilt_empty_activation_warns_and_preserves_wire_distinction(self):
        for slots in (None, [], [{"button": "m1", "activation": "hold"}]):
            changed = vader5_edit.edited(self.current, {"tilt_stick": {"activation_slots": slots}})
            decoded = backup.unpack_config(backup.pack_config(changed)).describe_mapping()
            self.assertEqual(decoded["tilt_stick"].get("activation_slots"), slots)
            self.assertEqual("playback_warnings" in decoded, slots == [])

    def test_curves_zones_and_gyro(self):
        candidate = vader5_edit.edited(self.current, {
            "timing": {"double_ms": 700},
            "gyro": {"target": "right stick", "keys": "z", "enable_type": "hold", "invert_y": True,
                     "curve": {"points": [[89, 192]]}},
            "curves": [{"control": "stick", "side": "right", "start": [8, 0]}],
            "zones": [{"control": "trigger", "side": "left", "zones": [{"start": 80, "stop": 255, "target": "a"}]},
                      {"control": "stick", "side": "right", "angle_mode": "8way",
                       "zones": [{"dir": "up_right", "start": 170, "stop": 255, "target": "x"}]}],
        })
        profile = candidate.mapping
        header = blocks.mapping_header(profile.blob)
        self.assertEqual((header["version"], header["double_press_ms"]), ("1.10", 700))
        self.assertEqual(profile.motion()["keys"], ("z", None))
        self.assertTrue(profile.motion()["invert_y"])
        self.assertEqual(profile.motion_curve()["points"], [(89, 192)])
        self.assertEqual(profile.response_curve("stick", "right")["start"], (8, 0))
        self.assertEqual(profile.trigger_zones("left")[0]["target"]["id"], "a")
        self.assertEqual(profile.stick_zones("right")["angle_mode"], "8way")

    def test_invalid_or_unloadable_edits_fail_as_a_whole(self):
        for changes in (
            {}, [], {"slot": 3}, {"settings": {"sleep_time": True}}, {"settings": {"display_name": "Test"}},
            {"bindings": [binding("c", "none")]}, {"bindings": [binding("c", "m1")]},
            {"bindings": [{"source": "c", "activators": []}]},
            {"bindings": [binding("m1", {"type": "btn_keyboard", "key_id": 255})]},
            {"bindings": [binding("m6", "b"), binding("m6", "x")]},
            {"bindings": [binding("z", {"type": "turbo_gamepad", "button_id": "c", "turbo_interval_10ms": 5})]},
            {"macros": [macro("m2")]}, {"macros": [{**macro("b"), "delete": True}]},
            {"zones": [{"control": "trigger", "side": "left", "zones": [{"start": 2, "stop": 2, "target": "x"}]}]},
            {"lighting": {"mode": 0, "vibration": True}}, {"lighting": {"mode": 1, "config": {}}},
            {"vibration": {"right": {"scene": "custom"}}}, {"vibration": {"left": {"level": None}}},
            {"settings": {"sleep_time": 8}, "macros": [macro("x")], "timing": {"long_ms": 0}},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                vader5_edit.edited(self.current, changes)


class ApexCliTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        bus = root / "bus.json"
        bus.write_text(json.dumps({"hide_real": True, "devices": [
            {"code": "k6", "device_type": 150, "firmware": "9.0.8.6"},
            {"code": "k6"}, {"code": "f5", "dialect": "gpa6"}]}))
        env = patch.dict(os.environ, {"FLYDIGI_MOCK_BUS": str(bus), "XDG_DATA_HOME": directory.name})
        env.start()
        self.addCleanup(env.stop)
        mock.reset()
        self.addCleanup(mock.reset)
        self.pad = registry.open_pad("mock:pad0")
        self.addCleanup(self.pad.close)
        self.pad.history = deque()
        self.file = root / "edits.json"
        self.recovery = root / "recovery.json"
        self.file.write_text(json.dumps({
            "settings": {"sleep_time": 19, "quick_switch": False},
            "lighting": {"mode": 5, "config": {"brightness": 30, "speed": 42}},
            "vibration": {"left": {"enabled": False}, "grips": {"level": 2}},
            "macros": [macro("x")], "bindings": [binding("m2", {"type": "macro", "macro_id": 1})],
        }))

    def cli(self, *args, device="mock:pad0", write=False, error=False):
        from flydigi.cli.apex6 import main
        from flydigi.cli.common import Context
        out, err = StringIO(), StringIO()
        options = ["--experimental"] if write else []
        status = main(["--device", device, *options, "apply", str(self.file), *map(str, args)], Context(out, err))
        self.assertEqual(bool(status), error, err.getvalue())
        return err.getvalue() if error else out.getvalue()

    def mutations(self):
        return [cmd for cmd, _ in self.pad.history if cmd in (0xa0, 0xa2, 0xa4, 0xa7, 0x53)]

    def paired(self):
        from flydigi.cli import apex6, vader5
        from flydigi.cli.common import Context

        for cli, address in ((apex6, "mock:pad0"), (vader5, "mock:pad2")):
            pad = registry.open_pad(address)
            self.addCleanup(pad.close)
            pad.history = deque()

            def invoke(*args, error=False, select=True):
                selector = ["--device", address] if select else []
                out, err = StringIO(), StringIO()
                status = cli.main([*selector, *map(str, args)], Context(out, err))
                self.assertEqual(bool(status), error, (args, err.getvalue()))
                return err.getvalue() if error else out.getvalue()

            yield pad, invoke

    def test_paired_reads_and_both_preview_spellings_never_write(self):
        for pad, invoke in self.paired():
            with self.subTest(pad=pad.uid):
                current = json.loads(invoke("show"))
                self.assertEqual((current["uid"], current["slot"], current["preview"]), (pad.uid, 1, False))
                preview = json.loads(invoke("show", "--preview", self.file, "--from-slot", 1))
                self.assertEqual(preview, json.loads(invoke("apply", self.file, "--preview")))
                self.assertTrue(preview["preview"])
                self.assertEqual(preview["settings"]["sleep_time"], 19)
                invoke("show", "--preview", self.file, "--from-slot", 2, error=True)
                invoke("apply", self.file, "--preview", "--from-slot", 2, error=True)
                invoke("apply", self.file, "--preview", "--save", "--yes", "--from-slot", 1, error=True)
                self.assertFalse(any(c in (0xa0, 0xa2, 0xa4, 0xa7, 0x53) for c, _ in pad.history))

    def test_conflicting_or_unused_guards_never_open_a_controller(self):
        from flydigi.cli import apex6, vader5
        from flydigi.cli.common import Context

        def rejected(cli, *args):
            context = Context(StringIO(), StringIO())
            command = ["--device", "mock:pad0", *map(str, args)]
            self.assertEqual(cli.main(command, context), 2, args)

        with patch.object(registry, "open_apex6", side_effect=AssertionError("unexpected Apex probe")), \
                patch.object(registry, "resolve_vader5", side_effect=AssertionError("unexpected Vader probe")):
            for cli in (apex6, vader5):
                for short in ("--y", "--exper"):
                    rejected(cli, short, "apply", self.file, "--from-slot", 1)
                    rejected(cli, "save", short, "--from-slot", 1)
                    rejected(cli, "apply", self.file, "--from-slot", 1, short)
                    rejected(cli, "library", "restore", "abc", "--from-slot", 1, short)
                repeated = ["--from-slot", 2, "--from-slot", 1]
                rejected(cli, "show", *repeated)
                rejected(cli, "slot", 3, *repeated, "--yes")
                rejected(cli, "apply", self.file, *repeated, "--yes")
                rejected(cli, "apply", self.file, "--preview", "--recovery", self.recovery)
                rejected(cli, "apply", self.file, "--yes", "--from-slot", 1,
                         "--recovery", self.file, "--recovery", self.recovery)
                repeated_alias = ["--slot", 2, "--slot", 1]
                mixed = ["--slot", 2, "--from-slot", 1]
                for flags in (repeated_alias, mixed, mixed[2:] + mixed[:2]):
                    rejected(cli, "restore", self.file, *flags, "--yes")
                    rejected(cli, "library", "restore", "abc", *flags, "--yes")
            for command in (["bind", "a"], ["gyro"], ["light"], ["vibration"], ["trigger-scene", "left"]):
                rejected(apex6, *command, "--from-slot", 1)
                rejected(apex6, *command, "--recovery", self.recovery)

    def test_paired_catalog_backup_and_restore_preserve_destination_globals(self):
        from flydigi.storage import apex6
        for pad, invoke in self.paired():
            with self.subTest(pad=pad.uid):
                directory = self.file.parent / pad.uid
                library = ["library", "--directory", directory]
                recovery = self.file.parent / f"{pad.uid}.json"
                original = {ram: pad.ram(ram) for ram in (4, 5, 6)}
                entry = json.loads(invoke(*library, "backup", "--name", "Before edits"))
                self.assertEqual(entry["name"], "Before edits")
                restore = [*library, "restore", entry["id"]]
                matched = json.loads(invoke(*restore, "--from-slot", 1, "--yes"))
                self.assertEqual(matched["name"], "Before edits")
                for options in (["--from-slot", 1], ["--from-slot", 2, "--yes"],
                                ["--from-slot", 1, "--yes", "--full"]):
                    invoke(*restore, *options, error=True)
                if pad is not self.pad:
                    invoke(*restore, "--yes", error=True)
                    invoke(*restore, "--from-slot", 1, "--yes", select=False, error=True)
                    invoke(*library, "backup", select=False, error=True)
                    invoke("apply", self.file, "--yes", error=True)
                    invoke("apply", self.file, "--from-slot", 1, error=True)
                self.assertFalse(any(c in (0xa0, 0xa2, 0xa4, 0xa7, 0x53) for c, _ in pad.history))
                invoke("apply", self.file, "--from-slot", 1, "--yes")
                edited = {ram: pad.ram(ram) for ram in (1, 4, 5, 6)}
                self.assertNotEqual(edited[5], original[5])
                pad.history.clear()
                result = json.loads(invoke(*restore, "--from-slot", 1, "--yes", "--recovery", recovery, "--save"))
                self.assertTrue(result["saved"])
                self.assertEqual(result["name"], "Before edits")
                self.assertEqual([cmd for cmd, _ in pad.history if cmd in (0xa0, 0xa2, 0xa7)], [0xa7])
                self.assertEqual(pad.ram(1), edited[1])
                self.assertEqual({ram: pad.ram(ram) for ram in original}, original)
                recovered = apex6.load_backup(recovery) if pad is self.pad else backup.load_config(recovery)
                self.assertEqual(recovered.freeze().blocks(), edited)

    def test_preview_and_write_share_all_four_domains_and_one_verified_recovery(self):
        from flydigi.storage import apex6
        before = {ram: self.pad.ram(ram) for ram in (1, 4, 5, 6)}
        preview = json.loads(self.cli("--from-slot", 1, "--preview"))
        self.assertTrue(preview["preview"])
        self.assertEqual((preview["uid"], preview["slot"]), (self.pad.uid, 1))
        self.assertEqual(preview["settings"]["sleep_time"], 19)
        self.assertFalse(preview["settings"]["quick_switch"])
        self.assertEqual(preview["lighting"]["base"]["mode"], 5)
        self.assertFalse(preview["vibration"]["left"]["enabled"])
        self.assertEqual(preview["vibration"]["grips"]["level"], 2)
        self.assertEqual(preview["mapping"]["version"], "1.10")
        self.assertEqual(self.mutations(), [])
        self.cli("--from-slot", 1, "--save", "--recovery", self.recovery, "--yes", write=True)
        self.assertEqual(apex6.load_backup(self.recovery).freeze().blocks(), before)
        for ram, original in before.items():
            self.assertNotEqual(self.pad.ram(ram), original)
        self.assertEqual(self.mutations().count(0xa0), 2)
        self.assertEqual(self.mutations().count(0xa7), 1)
        self.assertNotIn(0xa2, self.mutations())
        self.pad.history.clear()
        self.cli("--recovery", self.recovery, "--yes", write=True)
        self.assertEqual(self.mutations(), [])

    def test_document_guards_before_discovery_or_mutation(self):
        with patch.object(registry, "open_apex6", side_effect=AssertionError("unexpected probe")):
            self.cli(error=True)
            self.cli("--preview", "--save", error=True, write=True)
            self.cli("--preview", "--from-slot", 0, error=True)
            self.file.write_text('{"settings":{"sleep_time":8,"sleep_time":3}}')
            self.assertIn("duplicate", self.cli("--preview", error=True))
            self.assertIn("duplicate", self.cli("--yes", write=True, error=True))
        self.file.write_text('{"settings":{"sleep_time":19}}')
        self.cli("--from-slot", 2, "--yes", write=True, error=True)
        self.cli("--from-slot", 2, "--preview", error=True)
        self.cli("--preview", device="mock:pad2", error=True)
        self.recovery.write_text("untouched")
        self.cli("--recovery", self.recovery, "--yes", write=True, error=True)
        self.assertEqual(self.recovery.read_text(), "untouched")
        self.assertEqual(self.mutations(), [])

    def test_external_change_between_draft_and_write_retires_entire_document(self):
        from flydigi.drivers import apex_profiles
        write = apex_profiles.write_config

        def stale(*args, **kwargs):
            self.pad.global_data[5] = 45
            return write(*args, **kwargs)

        with patch.object(apex_profiles, "write_config", stale):
            self.assertIn("changed", self.cli("--recovery", self.recovery, "--save", "--yes", write=True, error=True))
        self.assertEqual(self.mutations(), [])
        self.assertFalse(self.recovery.exists())
        self.assertEqual(self.pad.global_data[5], 45)

    def test_same_document_has_matching_intent_on_independent_builds(self):
        from flydigi.application.gpa6_edit import apex_feedback, edited_apex
        from flydigi.drivers.apex_profiles import Apex6
        from flydigi.storage.gpa6_packages import load_changes
        other = registry.open_pad("mock:pad2")
        self.addCleanup(other.close)
        first = Apex6(self.pad, self.pad.uid).read(verify_global=True)
        second = vader5.read_config(other, expected_uid=other.uid)
        before = first.freeze(), second.freeze()
        changes = load_changes(self.file)
        apex = edited_apex(first, changes)
        vader = vader5_edit.edited(second, changes)
        self.assertEqual(before, (first.freeze(), second.freeze()))
        self.assertEqual(apex.mapping.activators("m2"), vader.mapping.activators("m2"))
        self.assertEqual(apex.mapping.macro(1), vader.mapping.macro(1))
        self.assertEqual(apex.lighting, vader.lighting)
        self.assertEqual(blocks.global_config(apex.observed_global, 25)["sleep_time"], vader.settings()["sleep_time"])
        self.assertEqual(apex_feedback(apex).vibration("grips")["level"], vader.vibration("grips")["level"])
        self.assertNotEqual(apex.mapping.vibration_curve("grip", "left"), vader.mapping.vibration_curve("grip", "left"))
        self.assertEqual(self.mutations(), [])

    def test_reject_entire_document_on_last_invalid_field_or_fixed_firmware_timing(self):
        for fields, reason in (({"timing": {"long_ms": 400}}, "300 ms"),
                               ({"vibration": {"right": {"enabled": 1}}}, "boolean"),
                               ({"settings": {"quick_switch": 0}}, "quick_switch"),
                               ({"bindings": [binding("m2", "x"), binding("m2", "b")]}, "duplicate")):
            with self.subTest(fields=fields):
                self.file.write_text(json.dumps({"lighting": {"mode": 0}, **fields}))
                self.assertIn(reason, self.cli("--preview", error=True))
                self.assertIn(reason, self.cli("--yes", "--save", "--recovery", self.recovery,
                                               write=True, error=True))
                self.assertEqual(self.mutations(), [])
                self.assertFalse(self.recovery.exists())

    def test_mapping_features_follow_connected_protocol_and_retain_older_profile(self):
        self.file.write_text('{"stick_mouse":null}')
        self.assertIn("110", self.cli("--preview", device="mock:pad1", error=True))
        self.file.write_text('{"timing":{"long_ms":400}}')
        older = json.loads(self.cli("--preview", device="mock:pad1"))
        self.assertEqual(older["mapping"]["version"], "1.9")
        self.file.write_text('{"settings":{"sleep_time":19}}')
        self.cli("--recovery", self.recovery, "--yes", write=True)
        self.assertEqual(self.mutations(), [0xa0])
        self.assertEqual(blocks.mapping_header(self.pad.ram(5))["version"], "1.9")


class CliTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        bus = self.root / "bus.json"
        bus.write_text(json.dumps({"hide_real": True, "devices": [
            {"code": "k5"}, {"code": "f5"}, {"code": "k6"}, {"code": "f5", "dialect": "gpa6"},
            {"code": "f5", "dialect": "gpa6", "firmware": "7.2.2.9"}]}))
        env = patch.dict(os.environ, {"FLYDIGI_MOCK_BUS": str(bus), "XDG_DATA_HOME": directory.name})
        env.start()
        self.addCleanup(env.stop)
        mock.reset()
        self.addCleanup(mock.reset)
        self.pad = registry.open_pad("mock:pad3")
        self.addCleanup(self.pad.close)
        self.selector = ["--device", "uid:" + self.pad.uid]
        self.file = self.root / "edits.json"
        self.file.write_text(json.dumps({"bindings": [binding("m6", "x")], "settings": {"sleep_time": 31}}))
        self.recovery = self.root / "recovery.json"

    def cli(self, *args, error=False):
        from flydigi.cli.common import Context
        from flydigi.cli.vader5 import main
        out, err = StringIO(), StringIO()
        status = main(list(map(str, args)), Context(out, err))
        if status:
            self.assertTrue(error, err.getvalue())
            return err.getvalue()
        self.assertFalse(error, args)
        self.stderr = err.getvalue()
        return out.getvalue()

    def test_playback_guards_before_apply_and_warnings_on_restore(self):
        actions = [{"type": "toggle", "target": key} for key in "ab"]
        write = [*self.selector, "apply", self.file, "--slot", 1, "--yes", "--save"]
        for edit, reason in (({"timing": {"long_ms": 725}}, "300 ms"),
                             ({"bindings": [{"source": "c", "activators": actions}]}, "leave an output held")):
            self.file.write_text(json.dumps(edit))
            self.assertIn(reason, self.cli(*write, error=True))
        self.assertNotIn(0xa4, [cmd for cmd, _ in self.pad.history])
        self.assertNotIn(0xa7, [cmd for cmd, _ in self.pad.history])
        original = vader5.read_config(self.pad, expected_uid=self.pad.uid)
        original.upgrade_mapping()
        original.mapping.set_activators("c", actions)
        backup.export_config(self.recovery, original)
        self.cli(*self.selector, "restore", self.recovery, "--slot", 1, "--yes")
        self.assertIn("leave an output held", self.stderr)
        loaded = json.loads(self.cli(*self.selector, "show"))["mapping"]
        self.assertIn("leave an output held", loaded["playback_warnings"][0])
        self.assertEqual(loaded["effective_long_press_ms"], 300)

    def test_global_edits_share_one_recovery_and_one_save(self):
        before = vader5.read_config(self.pad, expected_uid=self.pad.uid)
        self.pad.history = deque()
        changes = {"sleep_time": 19, "quick_switch": not before.settings()["quick_switch"]}
        self.file.write_text(json.dumps({"settings": changes}))
        output = self.cli(*self.selector, "apply", self.file, "--slot", 1, "--yes",
                          "--save", "--recovery", self.recovery)
        self.assertIn("Save acknowledged", output)
        written = [cmd for cmd, _ in self.pad.history if cmd in (0xa0, 0xa4, 0xa7)]
        self.assertEqual(written, [0xa0, 0xa0, 0xa7])
        self.assertEqual(backup.load_config(self.recovery).blocks(), before.blocks())
        expected = vader5_edit.edited(before, {"settings": changes})
        self.assertEqual(vader5.read_config(self.pad, expected_uid=self.pad.uid).blocks(),
                         expected.blocks())

    def test_setting_operation_rejects_bad_batch_and_stale_review(self):
        before = vader5.read_config(self.pad, expected_uid=self.pad.uid)
        port = ProfileSettings(vader5.Gpa6Vader5(self.pad, self.pad.uid), baseline=before.freeze(),
                               publish_recovery=partial(backup.publish_recovery, self.recovery), save=True)
        request = SettingChange(self.pad.uid, "sleep_time", 19)
        self.pad.history = deque()
        for invalid in (request, SettingChange(self.pad.uid, "quick_switch", 0),
                        SettingChange("ff" * 13 + "000000", "quick_switch", False)):
            with self.assertRaises(ValueError):
                set_settings((request, invalid), port)
        self.assertFalse(self.pad.history)
        self.pad.global_data[5] = 45
        with self.assertRaises(gpa6.ReloadRequired):
            set_setting(request, port)
        self.assertFalse(self.recovery.exists())
        self.assertFalse(any(cmd in (0xa0, 0xa4, 0xa7) for cmd, _ in self.pad.history))

    def test_mixed_bus_selection_slot_confirmation_and_json_guards(self):
        write = ["apply", self.file, "--slot", "1", "--yes"]
        for selector in (" ", "uid:0000", "mock:pad0", "mock:pad1", "mock:pad2", "mock:pad4"):
            with self.subTest(selector=selector):
                self.cli("--device", selector, *write, error=True)
        for args in (write, [*self.selector, *write[:-1]], [*self.selector, "save", "--yes"],
                     [*self.selector, "apply", self.file, "--slot", "2", "--yes"]):
            self.cli(*args, error=True)
        self.file.write_text('{"settings":{"sleep_time":8,"sleep_time":3}}')
        self.assertIn("duplicate", self.cli(*self.selector, *write, error=True))
        self.file.write_text(" " * 65537)
        self.assertIn("too large", self.cli(*self.selector, *write, error=True))
        self.assertFalse(any(cmd in (0xa0, 0xa2, 0xa4, 0xa7, 0x53) for cmd, _ in self.pad.history))

    def test_malformed_edit_documents_do_not_open_a_controller_for_preview_or_apply(self):
        for raw in ("null", "[]", "{}", '{"lighting":{}, "lighting":{}}', " " * 65537):
            with self.subTest(raw=raw[:12]):
                self.file.write_text(raw)
                with patch.object(registry, "resolve_vader5", side_effect=AssertionError("unexpected probe")):
                    self.cli(*self.selector, "show", "--preview", self.file, error=True)
                    self.cli(*self.selector, "apply", self.file, "--slot", 1, "--yes", error=True)

    def test_explicit_switch_and_portable_profile_keep_destination_globals(self):
        self.pad.history = deque()
        portable, full = self.root / "profile.json", self.root / "full.json"
        for args in (["slot", 3, "--from-slot", 1], ["slot", 3, "--from-slot", 2, "--yes"],
                     ["slot", 3, "--yes"], ["slot", 0, "--from-slot", 1, "--yes"]):
            self.cli(*self.selector, *args, error=True)
        self.assertNotIn(0xa2, [cmd for cmd, _ in self.pad.history])
        self.cli(*self.selector, "apply", self.file, "--slot", 1, "--yes")
        self.cli(*self.selector, "backup", portable, "--profile-only")
        self.cli(*self.selector, "backup", full)
        self.cli(*self.selector, "slot", 3, "--from-slot", 1, "--yes", "--recovery", self.recovery)
        self.assertEqual(self.pad.slot, 2)
        self.assertEqual(backup.load_config(self.recovery).blocks(), backup.load_config(full).blocks())
        guard = ["--slot", 3, "--yes"]
        self.file.write_text('{"settings":{"sleep_time":19}}')
        self.cli(*self.selector, "apply", self.file, *guard)
        for path in (full, portable):
            self.cli(*self.selector, "restore", path, *guard, error=True)
        self.cli(*self.selector, "restore", portable, "--profile-only", *guard)
        info = json.loads(self.cli(*self.selector, "show"))
        self.assertEqual(info["mapping"]["layers"][0]["overrides"], {"m6": "x"})
        self.assertEqual(info["settings"]["sleep_time"], 19)
        self.assertEqual([cmd for cmd, _ in self.pad.history if cmd in (0xa2, 0xa7)], [0xa2])

    def test_preview_backup_apply_save_and_restore(self):
        original = self.root / "base.json"
        self.cli(*self.selector, "backup", original)
        self.cli(*self.selector, "backup", original, error=True)
        preview = json.loads(self.cli(*self.selector, "show", "--preview", self.file))
        self.assertEqual(preview["mapping"]["layers"][0]["overrides"], {"m6": "x"})
        self.assertTrue(preview["preview"])
        self.assertNotEqual(json.loads(self.cli(*self.selector, "show"))["settings"]["sleep_time"], 31)
        guard = ["--slot", "1", "--yes"]
        self.cli(*self.selector, "apply", self.file, *guard, "--recovery", original, error=True)
        self.cli(*self.selector, "apply", self.file, *guard, "--recovery", self.recovery)
        self.assertEqual(backup.load_config(original).blocks(), backup.load_config(self.recovery).blocks())
        self.assertEqual(self.pad.ram(1)[5], 31)
        self.assertNotIn(0xa7, [cmd for cmd, _ in self.pad.history])
        self.cli(*self.selector, "apply", self.file, *guard)
        self.assertFalse((self.root / "openflydigi").exists())
        self.cli(*self.selector, "save", *guard)
        files = list((self.root / "openflydigi/vader5/recovery").glob("*.json"))
        self.assertEqual(len(files), 1)
        self.assertEqual(backup.load_config(files[0]).settings()["sleep_time"], 31)
        self.assertIn(0xa7, [cmd for cmd, _ in self.pad.history])
        self.pad.history.clear()
        self.cli(*self.selector, "restore", original, *guard, "--save")
        self.assertIn(0xa7, [cmd for cmd, _ in self.pad.history])
        self.assertEqual(backup.load_config(original).blocks(), {ram: self.pad.ram(ram) for ram in (1, 4, 5, 6)})


if __name__ == "__main__":
    unittest.main()
