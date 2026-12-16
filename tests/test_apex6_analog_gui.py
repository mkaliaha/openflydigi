#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""GPA6 analog GUI edits against independent encoders and profile lifecycle."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_apex6_gui import MockBusTests, QT, until
from test_apex6_editing import captured_pad
from flydigi import mock
from flydigi.drivers import apex_profiles
from flydigi.codecs.gpa6 import actions, targets, blocks, layout as gpa6_layout, migration, profile as xmul
from flydigi.codecs import legacy as legacy_codec
from flydigi.mock.apex6 import FakeApex6
from gui.app import App
from gui.models.profile import ProfileModel
from tests.fake_pad import bind_worker
from tests.qml_harness import TestPad

FIXTURES = Path(__file__).parent / "fixtures"


class AnalogModelTests(unittest.TestCase):
    def setUp(self):
        self.model = ProfileModel()
        self.model.modelCode = "k6"
        self.model.setSlotCount(4)
        self.model.setActive(0)
        self.package = apex_profiles.read_config(FakeApex6())
        self.load()
        self.sticks, self.triggers = self.model.gpa6Sticks, self.model.gpa6Triggers

    def load(self, blob=None):
        if blob is not None:
            self.package.mapping = xmul.MappingConfig(blob)
            version = blocks.mapping_header(blob)["version"]
            self.package.source["format_versions"][1] = int(version.replace(".", ""))
        self.model.profileLoaded(0, self.package.freeze(), "Profile 1")

    def test_open_and_selection_are_lossless_and_legacy_is_inert(self):
        before = self.model._snapshot()
        for editor in (self.sticks, self.triggers):
            for side in (0, 1):
                editor.side = side
                self.assertEqual([(n["x"], n["y"]) for n in editor.nodes], [(0, 0), (255, 255)])
                for layer in range(4):
                    editor.layer = layer
                    editor.zoneNames
                    editor.fields
        self.assertEqual(self.model._snapshot(), before)
        self.assertFalse(self.model.dirty)
        self.model.clear()
        self.model.modelCode = "k5"
        legacy = legacy_codec.MappingConfig(TestPad().blobs[0])
        self.model.setActive(0)
        self.model.profileLoaded(0, legacy_codec.pack_config(legacy), "Legacy")
        before = self.model._snapshot()
        for editor in (self.sticks, self.triggers):
            editor.setCoordinate(0, 0, 50)
            editor.createLayer()
            editor.addZone()
            editor.clearZones()
            self.assertFalse(editor.responseEditable)
        self.assertEqual(self.model._snapshot(), before)

    def test_undoing_a_trigger_midpoint_restores_the_original_mapping_and_version(self):
        original = captured_pad().ram(5)
        for version, blob in ((19, original), (110, original), (110, migration.upgrade_to_110(original))):
            with self.subTest(protocol=version, mapping=blocks.mapping_header(blob)["version"]):
                self.package.source["format_versions"][1] = version
                self.package.mapping = xmul.MappingConfig(blob)
                self.load()
                self.triggers.midpointCount = 1
                self.assertTrue(self.model.dirty)
                self.triggers.midpointCount = 0
                self.assertEqual(self.model.gpa6Config.mapping.blob, blob)
                self.assertFalse(self.model.dirty)

    def test_response_edits_match_24_complete_vendor_fixtures(self):
        cases = json.loads((FIXTURES / "apex6-config.json").read_text())["responseCurves"]
        for case in cases:
            with self.subTest(control=case["control"], side=case["side"], version=case["version"]):
                self.load(bytes.fromhex(case["before"]["wrapped_hex"]))
                editor = self.sticks if case["control"] == "stick" else self.triggers
                editor.side = ("left", "right").index(case["side"])
                curve = case["input"]["curve"]
                editor.midpointCount = 0
                editor.setCoordinate(0, 0, curve["start_x"])
                editor.setCoordinate(0, 1, curve["start_y"])
                editor.setCoordinate(1, 0, curve["end_x"])
                editor.setCoordinate(1, 1, curve["end_y"])
                editor.midpointCount = len(curve["mid_points"])
                for i, point in enumerate(curve["mid_points"], 1):
                    editor.setCoordinate(i, 0, point["x"])
                    editor.setCoordinate(i, 1, point["y"])
                if editor.isStick:
                    editor.invertX, editor.invertY, editor.circular = True, True, False
                self.assertFalse(editor.error)
                self.assertEqual(self.model.gpa6Config.mapping.blob.hex(), case["after"]["wrapped_hex"])

    def test_zones_match_88_complete_vendor_fixtures(self):
        cases = json.loads((FIXTURES / "apex6-zones.json").read_text())["cases"]
        for case in cases:
            with self.subTest(case=case["name"]):
                self.load(bytes.fromhex(case["before_hex"]))
                editor = self.sticks if case["control"] == "stick" else self.triggers
                args = case["args"]
                editor.side = ("left", "right").index(args["side"])
                editor.layer = args.get("layer", 0)
                if "zones" in args:
                    zones = args["zones"]
                    if not zones:
                        editor.clearZones()
                    else:
                        while len(editor.zoneNames) < len(zones):
                            editor.addZone()
                        while len(editor.zoneNames) > len(zones):
                            editor.zone = len(editor.zoneNames) - 1
                            editor.removeZone()
                        for i, zone in enumerate(zones):
                            editor.zone = i
                            # Expand the interval before setting either bound.
                            editor.stop = 255
                            editor.start, editor.stop = zone["start"], zone["stop"]
                            if editor.isStick:
                                editor.direction = gpa6_layout.DIRECTIONS.index(zone["dir"])
                            target = actions.decode_target(actions.encode_target(zone["target"]))
                            editor.target = list(targets.CATALOG).index(target["type"])
                            for field_index, (field, _, _) in enumerate(targets.CATALOG[target["type"]].fields):
                                choices = editor._targets._choices(field)
                                value = target[field]
                                if choices:
                                    value = [v for v, _ in choices].index(value)
                                elif field == "turbo_interval_10ms":
                                    value *= 10
                                editor.setField(field_index, value)
                if "angle_mode" in args:
                    editor.angle = gpa6_layout.ANGLE_MODES.index(args["angle_mode"])
                self.assertFalse(editor.error)
                actual = blocks.unwrap_blob(self.model.gpa6Config.mapping.blob, b"XMUL").hex()
                self.assertEqual(actual, case["after_hex"])

    def test_layers_are_shared_and_response_does_not_follow_layer(self):
        seen = []
        self.model.gpa6Buttons.changed.connect(lambda: seen.append(True))
        self.sticks.layer = 3
        self.sticks.addZone()
        self.assertFalse(self.model.dirty)
        self.sticks.createLayer()
        self.assertTrue(seen)
        self.model.gpa6Buttons.layer = 3
        self.assertTrue(self.model.gpa6Buttons.layerExists)
        self.sticks.addZone()
        self.sticks.start = 80
        self.sticks.setCoordinate(0, 0, 30)
        self.sticks.layer = 0
        self.assertEqual(self.sticks.nodes[0]["x"], 30)
        self.assertEqual(self.sticks.zoneNames, [])
        self.sticks.side = 1
        self.assertEqual(self.sticks.nodes[0]["x"], 0)
        self.assertEqual(self.sticks.zoneNames, [])

    def test_invalid_edits_and_limits_preserve_bytes(self):
        for editor in (self.sticks, self.triggers):
            editor.midpointCount = 2
            before = self.model._snapshot()
            for index, axis, value in [(0, 0, 256), (1, 0, 254), (2, 1, -1)]:
                editor.setCoordinate(index, axis, value)
                self.assertTrue(editor.error)
                self.assertEqual(self.model._snapshot(), before)
            for _ in range(editor.maximumZones):
                editor.addZone()
            before = self.model._snapshot()
            editor.addZone()
            self.assertEqual(self.model._snapshot(), before)
            editor.start = 256
            self.assertTrue(editor.error)
            self.assertEqual(self.model._snapshot(), before)
            editor.stop = 0
            self.assertEqual(self.model._snapshot(), before)

    def test_steps_nonmonotonic_outputs_and_presets(self):
        self.sticks.midpointCount = 2
        self.sticks.setCoordinate(1, 0, 100)
        self.sticks.setCoordinate(2, 0, 100)
        self.sticks.setCoordinate(1, 1, 220)
        self.sticks.setCoordinate(2, 1, 20)
        self.assertFalse(self.sticks.error)
        self.assertEqual(self.sticks.preset, 3)
        self.sticks.invertX = True
        for preset in range(3):
            self.sticks.preset = preset
            self.assertEqual(self.sticks.preset, preset)
            self.assertTrue(self.sticks.invertX)
        self.triggers.midpointCount = 1
        self.triggers.setCoordinate(1, 1, 230)
        self.triggers.preset = 0
        self.assertEqual(self.triggers.midpointCount, 0)
        self.assertEqual([(n["x"], n["y"]) for n in self.triggers.nodes], [(0, 0), (255, 255)])

    def test_unsupported_response_is_preserved_while_other_side_and_zones_edit(self):
        self.package.mapping.set_stick("left", invert_x=True)
        parsed = gpa6_layout.parse(self.package.mapping.blob)
        raw, records = parsed.data, parsed.extensions
        raw = bytearray(raw)
        _, start, stop = next(r for r in records if r[0] == 1)
        raw[start + 6] = 3  # Unknown midpoint count.
        self.load(blocks.wrap_blob(raw))
        self.assertFalse(self.sticks.responseEditable)
        self.assertTrue(self.sticks.responseIssue)
        before = self.model._snapshot()
        self.sticks.preset = 0
        self.sticks.setCoordinate(0, 0, 20)
        self.assertEqual(self.model._snapshot(), before)
        self.sticks.addZone()
        self.sticks.side = 1
        self.sticks.setCoordinate(0, 0, 40)
        parsed = gpa6_layout.parse(self.model.gpa6Config.mapping.blob)
        data, updated = parsed.data, parsed.extensions
        _, a, b = next(r for r in updated if r[0] == 1)
        self.assertEqual(data[a:b], raw[start:stop])

    def test_unknown_zone_is_read_only_and_angle_only_preserves_it(self):
        self.package.mapping.set_stick_zones("left", [dict(start=64, stop=255, dir="up", target="a")])
        parsed = gpa6_layout.parse(self.package.mapping.blob)
        raw, sections = parsed.data, parsed.zones
        start, stop = sections[(0, "stick", "left")]
        raw = bytearray(raw)
        raw[start + 5:start + 10] = b"\xfe\xf0\x01\x02\x03"
        self.load(blocks.wrap_blob(raw))
        self.assertFalse(self.sticks.editable)
        self.assertIn("Unknown", self.sticks.zoneNames[0])
        before = self.model._snapshot()
        self.sticks.addZone()
        self.sticks.removeZone()
        self.sticks.start = 20
        self.assertEqual(self.model._snapshot(), before)
        self.sticks.angle = 2
        data = blocks.unwrap_blob(self.model.gpa6Config.mapping.blob, b"XMUL")
        self.assertEqual(data[start + 2:stop], raw[start + 2:stop])
        self.sticks.clearZones()
        self.assertTrue(self.sticks.editable)
        self.assertEqual(self.sticks.zoneNames, [])

    def test_targets_bind_only_existing_layers_and_macros(self):
        self.triggers.addZone()
        before = self.model._snapshot()
        self.triggers.target = list(targets.CATALOG).index("macro")
        self.assertIn("no macros", self.triggers.error)
        self.assertEqual(self.model._snapshot(), before)
        self.sticks.layer = 2
        self.sticks.createLayer()
        self.triggers.target = list(targets.CATALOG).index("layer_hold")
        self.assertEqual(self.triggers.fields[0]["choices"], ["Base", "Shift 2"])
        self.assertEqual(self.triggers.fields[0]["selected"], 1)
        config = self.model.gpa6Config.mapping.copy()
        config.set_macro(7, steps=[{"delay": 0, "event": 1, "key": "a"},
                                   {"delay": 10, "event": 0, "key": "a"}])
        self.model.setGpa6Mapping(config)
        self.triggers.target = list(targets.CATALOG).index("macro")
        self.assertEqual(self.model.gpa6Config.mapping.trigger_zones("left")[0]["target"]["macro_id"], 7)

    def test_late_write_keeps_newer_analog_edits_and_clear_resets_selection(self):
        self.sticks.setCoordinate(0, 0, 15)
        self.model.write(False)
        request = self.model.gpa6Controller.session.request
        self.triggers.addZone()
        self.assertTrue(self.model.gpa6Controller.finished(request, request.candidate))
        self.assertTrue(self.model.dirty)
        self.assertTrue(self.triggers.zoneNames)
        self.sticks.side, self.sticks.layer = 1, 3
        self.model.clear()
        self.assertEqual((self.sticks.side, self.sticks.layer), (0, 0))
        self.assertFalse(self.sticks.responseEditable)
        self.assertEqual(self.triggers.zoneNames, [])


class VaderTriggerTests(MockBusTests):
    def setUp(self):
        super().setUp()
        self.bus.write_text(json.dumps({"hide_real": True, "devices": [
            {"code": "k6"}, {"code": "f5", "dialect": "gpa6"}]}))
        self.pad = mock.instance("mock:pad1")
        self.mapping = xmul.MappingConfig(migration.upgrade_to_110(self.pad.ram(5)))

    def open_triggers(self):
        self.pad.configs[0][5] = bytes(self.mapping.blob)
        self.launch()
        self.app.devices.select(1)
        editor = self.app.vader5
        editor.gpa6Controller.reload(editor.gpa6Controller.revision)
        until(lambda: not editor.busy)
        self.assertTrue(editor.editable, editor.gpa6Controller.message)
        return editor.gpa6.triggers

    def test_suggested_range_works_on_repeated_pulls_but_custom_ranges_remain_editable(self):
        pad, mapping = self.pad, self.mapping
        mapping.set_response_curve("trigger", "left", start=(0, 255), points=[(1, 66)], end=(244, 0))
        mapping.set_response_curve("trigger", "right", start=(127, 255), end=(127, 80))
        trigger = self.open_triggers()
        trigger.addZone()
        self.assertEqual((trigger.start, trigger.stop), (6, 250))
        self.assertFalse(trigger.zoneWarning)
        trigger.start = 64
        self.assertEqual(trigger.start, 64)
        self.assertIn("gradual squeeze", trigger.zoneWarning)
        trigger.side = 1
        trigger.addZone()
        self.assertEqual((trigger.start, trigger.stop, trigger.minimumStart), (64, 255, 6))
        self.assertFalse(trigger.zoneWarning)
        self.assertEqual(pad.ram(5), mapping.blob)

    def test_add_and_repair_on_both_sides_of_rest(self):
        pad, mapping = self.pad, self.mapping
        mapping.set_response_curve("trigger", "left", start=(0, 255), end=(255, 0))
        mapping.set_trigger_zones("left", [dict(start=251, stop=255, target="x")])
        mapping.set_trigger_zones("right", [dict(start=0, stop=5, target="x")])
        trigger = self.open_triggers()
        for side, stop in ((0, 250), (1, 255)):
            trigger.side = side
            self.assertEqual((trigger.repairStart, trigger.repairStop), (6, stop))
            trigger.repairRange()
            self.assertEqual((trigger.start, trigger.stop), (6, stop))
            self.assertIn("→ X", trigger.zoneNames[0])
            self.assertFalse(trigger.zoneWarning)
            trigger.addZone()
            self.assertEqual((trigger.start, trigger.stop), (64, stop))
            self.assertFalse(trigger.zoneWarning)
            self.assertEqual(trigger.repairStart, 0)
            self.assertEqual(trigger.minimumStart, 0 if side == 0 else 6)
            trigger.start = 0
            self.assertEqual(trigger.start, 0 if side == 0 else 64)
        self.assertEqual(pad.ram(5), mapping.blob)

    def test_move_one_zone_across_rest_without_changing_the_curve_or_output(self):
        self.mapping.set_response_curve("trigger", "left", start=(0, 128), points=[(128, 0)], end=(255, 255))
        trigger = self.open_triggers()
        curve = trigger.nodes
        trigger.addZone()
        trigger.addZone()
        trigger.setField(0, 2)  # X
        self.assertEqual((trigger.start, trigger.stop), (134, 255))
        self.assertEqual((trigger.repairStart, trigger.repairStop), (6, 122))
        trigger.repairRange()
        trigger.start, trigger.stop = 32, 96
        self.assertFalse(trigger.error or trigger.zoneWarning)
        self.assertEqual(trigger.zoneNames, ["1. Travel 134–255 → A", "2. Travel 32–96 → X"])
        self.assertEqual((trigger.repairStart, trigger.repairStop), (134, 255))
        trigger.repairRange()
        self.assertEqual((trigger.start, trigger.stop), (134, 255))
        self.assertIn("→ X", trigger.zoneNames[1])
        self.assertEqual(trigger.nodes, curve)
        self.assertEqual(self.pad.ram(5), self.mapping.blob)


class AnalogWorkerTests(unittest.TestCase):
    def setUp(self):
        self.pad = FakeApex6()
        self.app = App()
        self.app.start(False)
        bind_worker(self.app.thread.worker, self.pad)
        self.errors = []
        self.app.thread.worker.failed.connect(self.errors.append)
        self.app.reload()
        until(lambda: self.app.profile.loaded and self.app.lighting.loaded)

    def tearDown(self):
        self.app.shutdown()
        QT.processEvents()

    def test_combined_buttons_response_and_zones_apply_save_without_other_domains(self):
        before = {ram: self.pad.ram(ram) for ram in (1, 4, 6)}
        profile = self.app.profile
        profile.gpa6Buttons.addAction()
        profile.gpa6Sticks.setCoordinate(0, 0, 25)
        profile.gpa6Sticks.addZone()
        profile.gpa6Sticks.direction = 5
        profile.gpa6Triggers.side = 1
        profile.gpa6Triggers.midpointCount = 1
        profile.gpa6Triggers.setCoordinate(1, 1, 200)
        profile.gpa6Triggers.addZone()
        profile.write(False)
        until(lambda: not profile.writing)
        self.assertFalse(self.errors)
        self.assertFalse(profile.dirty)
        actual = xmul.MappingConfig(self.pad.ram(5))
        self.assertTrue(actual.activators("a"))
        self.assertEqual(actual.response_curve("stick", "left")["start"], (25, 0))
        self.assertEqual(actual.stick_zones("left")["zones"][0]["dir"], "up_right")
        self.assertEqual(actual.response_curve("trigger", "right")["points"], [(128, 200)])
        self.assertTrue(actual.trigger_zones("right"))
        self.assertEqual({ram: self.pad.ram(ram) for ram in before}, before)
        profile.write(True)
        until(lambda: not profile.writing)
        self.assertFalse(self.errors)
        self.pad.power_cycle()
        self.assertEqual(self.pad.ram(5), actual.blob)

    def test_analog_reconnect_keeps_edits_and_reload_reads_active_slot(self):
        profile = self.app.profile
        profile.gpa6Sticks.setCoordinate(0, 0, 25)
        profile.gpa6Triggers.addZone()
        edited = profile._snapshot()
        self.pad.change_profile(3)
        self.app.editing.read_the_rest(keep_edits=True)
        until(lambda: profile.gpa6Controller.active_slot == 3)
        self.assertEqual(profile._snapshot(), edited)
        self.assertFalse(profile.canSaveToFlash)
        self.app.reload()
        until(lambda: profile.cfgId == 3 and profile.loaded)
        self.assertFalse(profile.dirty)
        self.assertEqual(profile.gpa6Sticks.nodes[0]["x"], 0)
        self.assertEqual(profile.gpa6Triggers.zoneNames, [])


if __name__ == "__main__":
    unittest.main()
