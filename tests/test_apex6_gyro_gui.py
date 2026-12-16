#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""GPA6 gyro GUI: independent vendor bytes and guarded profile writes."""
from collections import deque
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_apex6_gui import QT, until
from test_apex6_firmware import vector
from test_apex6_gyro import replace_record, roll_record
from flydigi.drivers import apex_profiles
from flydigi.codecs.gpa6 import blocks, layout as gpa6_layout, migration, profile as xmul
from flydigi.codecs import legacy as legacy_codec
from flydigi.domain import controls
from flydigi.mock.apex6 import FakeApex6
from gui.app import App
from gui.models.gpa6_gyro import Gpa6GyroModel, KEYS, ENABLE_TYPES
from gui.models.profile import ProfileModel
from gui.models.gpa6_layouts import VaderLayout
from tests.fake_pad import bind_worker
from tests.qml_harness import TestPad

FIXTURE = json.loads((Path(__file__).parent / "fixtures/apex6-gyro.json").read_text())


class GyroModelTests(unittest.TestCase):
    def setUp(self):
        self.profile = ProfileModel()
        self.profile.modelCode = "k6"
        self.profile.setSlotCount(4)
        self.profile.setActive(0)
        self.package = apex_profiles.read_config(FakeApex6())
        self.load()
        self.editor = self.profile.gpa6Gyro

    def load(self):
        self.profile.profileLoaded(0, self.package.freeze(), "Profile 1")

    def test_open_is_lossless_and_legacy_controls_are_inert(self):
        before = self.profile._snapshot()
        for name in ("target", "key", "secondKey", "enableType", "nodes", "invertX", "invertY",
                     "mouseRadius", "additionalKeys", "axes", "curveIssue", "hasKey"):
            getattr(self.editor, name)
        self.assertTrue(self.editor.editable)
        self.assertEqual(self.profile._snapshot(), before)
        self.assertFalse(self.profile.dirty)
        self.profile.clear()
        self.profile.modelCode = "k5"
        self.profile.setActive(0)
        self.profile.profileLoaded(0, legacy_codec.pack_config(legacy_codec.MappingConfig(TestPad().blobs[0])), "Legacy")
        before = self.profile._snapshot()
        self.assertFalse(self.editor.editable)
        self.editor.target, self.editor.key, self.editor.invertX = 2, 3, True
        self.editor.setCoordinate(0, 0, 20)
        self.assertEqual(self.profile._snapshot(), before)

    def test_all_104_complete_vendor_fixtures_through_gui_controls(self):
        for case in FIXTURE["cases"]:
            with self.subTest(case=case["name"]):
                self.package.mapping = xmul.MappingConfig(bytes.fromhex(case["before_hex"]))
                self.package.source["format_versions"][1] = 18 if case["name"].startswith("1.8") else 19
                self.load()
                args = case["args"]
                if case["operation"] == "motion":
                    if "target" in args:
                        self.editor.target = controls.MOTION_TARGET_IDS[args["target"]]
                    if "keys" in args:
                        primary, secondary = ((args["keys"], None) if isinstance(args["keys"], str)
                                              else args["keys"])
                        if primary in ("c", "z"):
                            # The codec fixture covers all wire IDs. Only Vader
                            # actually has these two physical activation keys.
                            vader = Gpa6GyroModel(self.profile, sources=VaderLayout.sources)
                            vader.key = vader.keyNames.index(primary.upper())
                        else:
                            self.editor.key = KEYS.index(primary)
                            self.editor.secondKey = KEYS.index(secondary)
                    if "enable_type" in args:
                        self.editor.enableType = ENABLE_TYPES.index(controls.MOTION_ENABLE_TYPE_IDS[args["enable_type"]])
                    for field, prop in (("invert_x", "invertX"), ("invert_y", "invertY"),
                                        ("mouse_window_radius", "mouseRadius")):
                        if field in args:
                            setattr(self.editor, prop, args[field])
                else:
                    self.editor.midpointCount = 0
                    for index, point in ((0, args["start"]), (1, args["end"])):
                        for axis, value in enumerate(point):
                            self.editor.setCoordinate(index, axis, value)
                    self.editor.midpointCount = len(args["points"])
                    for index, point in enumerate(args["points"], 1):
                        for axis, value in enumerate(point):
                            self.editor.setCoordinate(index, axis, value)
                self.assertFalse(self.editor.error)
                actual = blocks.unwrap_blob(self.profile.gpa6Config.mapping.blob, b"XMUL")
                self.assertEqual(actual.hex(), case["after_hex"])

    def test_apex_import_preserves_unavailable_keys_until_replaced(self):
        self.package = apex_profiles.read_config(FakeApex6(versions=(25, 110, 10)))
        self.package.mapping.set_motion(target="right stick", keys=("c", "z"))
        self.package.mapping.blob[:] = migration.upgrade_to_110(self.package.mapping.blob)
        self.load()
        tilt = self.profile.gpa6Tilt
        for editor in (self.editor, tilt):
            self.assertTrue({"C", "Z"}.isdisjoint(editor.keyNames))
        self.assertEqual(self.editor.storedKeys, ["C", "Z"])
        self.assertEqual((self.editor.key, self.editor.secondKey), (-1, -1))
        self.assertFalse(self.profile.dirty)
        self.editor.invertX = True
        self.assertEqual(self.profile.gpa6Config.mapping.motion()["keys"], ("c", "z"))
        self.editor.key = self.editor.keyNames.index("M1")
        self.assertEqual(self.profile.gpa6Config.mapping.motion()["keys"], ("m1", "z"))
        self.package.mapping.set_motion(target="off")
        self.package.mapping.set_motion_mapping("tilt_stick", {
            "activation_slots": [dict(button="z", activation="hold")]})
        self.load()
        self.assertEqual((tilt.keys[0]["index"], tilt.keys[0]["label"]), (-1, "Z"))
        self.assertFalse(self.profile.dirty)
        tilt.setKey(0, tilt.keyNames.index("Right trigger"), False)
        self.assertEqual(tilt.settings["activation_slots"][0]["button"], "rt")

    def test_motion_switches_restore_exact_records_and_keep_other_edits(self):
        self.package = apex_profiles.read_config(FakeApex6(versions=(25, 110, 10)))
        tilt, mouse = self.profile.gpa6Tilt, self.profile.gpa6Mouse
        for name in ("simple", "rich"):
            self.package.mapping = xmul.MappingConfig(vector(name))
            self.load()
            tilt.active = mouse.active = False
            self.assertEqual(self.profile.gpa6Config.mapping.mapping_features(), {
                "zone_suspend": {0: {"trigger_left": True}}})
            mouse.active = tilt.active = True
            self.assertEqual(self.profile.gpa6Config.mapping.blob, vector(name))
            self.assertFalse(self.profile.dirty)

        # Keep the new curve, including its now inactive second midpoint.
        mouse.setMidpointCount(1)
        expected = self.profile.gpa6Config.mapping.copy()
        mouse.active = False
        tilt.setFlag("invert_y", False)
        expected.set_motion_mapping("tilt_stick", {"invert_y": False})
        mouse.active = True
        self.assertEqual(self.profile.gpa6Config.mapping.blob, expected.blob)

    def test_motion_draft_survives_gyro_conflict_but_not_profile_replacement(self):
        self.package = apex_profiles.read_config(FakeApex6(versions=(25, 110, 10)))
        self.package.mapping = xmul.MappingConfig(vector("rich"))
        self.load()
        tilt = self.profile.gpa6Tilt
        before = tilt.settings
        tilt.active = False
        self.editor.target = controls.MOTION_RIGHT_STICK
        tilt.active = True
        self.assertFalse(tilt.active)
        self.assertIn("gyro", tilt.error)
        self.editor.target = controls.MOTION_OFF
        tilt.active = True
        self.assertEqual(tilt.settings, before)
        tilt.active = False
        self.package.mapping = xmul.MappingConfig(vector("base"))
        self.load()
        tilt.active = True
        self.assertNotIn("activation_slots", tilt.settings)
        self.assertFalse(tilt.settings["invert_x"])

    def test_reselecting_right_stick_does_not_stage_a_change_to_roll(self):
        self.package.mapping.set_motion(target="right stick")
        self.package.mapping = replace_record(self.package.mapping, roll_record())
        self.load()
        generation = self.profile.generation
        self.editor.target = controls.MOTION_RIGHT_STICK
        self.assertEqual(self.profile.generation, generation)
        self.assertFalse(self.profile.dirty)
        self.editor.target = controls.MOTION_OFF
        self.assertTrue(self.profile.dirty)
        self.editor.target = controls.MOTION_RIGHT_STICK
        self.assertEqual(self.editor.axes, "imu_z / imu_y")
        self.assertFalse(self.profile.dirty)

    def test_hidden_slots_mixed_modes_and_unrelated_bytes_survive(self):
        self.package.mapping.set_motion(target="right stick", keys=("m1", "m2"))
        raw = bytearray(self.package.mapping._motion_record()[0])
        raw[5:11] = b"\x11\x22\x33\x44\x55\x66"
        raw[11] = 0xa0
        raw[17:21] = bytes([1, 19, 0, 23])
        raw[21:23] = b"\x03\x00"
        self.package.mapping = replace_record(self.package.mapping, raw)
        self.load()
        self.assertEqual(self.editor.enableType, -1)
        self.assertEqual(self.editor.additionalKeys, "M4 (toggle), Right trigger (hold)")
        self.assertEqual(self.editor.axes, "imu_z / none")
        self.editor.key = KEYS.index("lt")
        self.editor.secondKey = KEYS.index("m5")
        self.editor.invertX = True
        after = self.profile.gpa6Config.mapping._motion_record()[0]
        self.assertEqual(after[5:11], raw[5:11])
        self.assertEqual(after[11], 0xa1)
        self.assertEqual(after[17:23], raw[17:23])
        self.assertEqual(self.editor.enableType, -1)
        self.editor.enableType = 0
        self.assertEqual(self.editor.additionalKeys, "M4 (hold), Right trigger (hold)")
        self.editor.target = 3
        self.assertEqual(self.editor.axes, "imu_x / imu_y")
        self.assertEqual(self.editor.nodes[-1]["y"], 51)

    def test_prefix_layout_and_absent_extension_are_editable_without_normalization(self):
        self.package.mapping.set_motion(target="left stick", keys="m4")
        raw = self.package.mapping._motion_record()[0]
        self.package.mapping = replace_record(self.package.mapping, raw[11:] + raw[:11])
        self.load()
        self.editor.invertY = True
        self.editor.secondKey = KEYS.index("rt")
        self.assertEqual(self.profile.gpa6Config.mapping.motion()["layout"], "prefix_first")
        self.assertEqual(self.profile.gpa6Config.mapping.motion()["keys"], ("m4", "rt"))
        missing = next(c for c in FIXTURE["cases"] if c["name"] == "1.8-missing")
        self.package.mapping = xmul.MappingConfig(bytes.fromhex(missing["before_hex"]))
        self.package.source["format_versions"][1] = 18
        self.load()
        before = self.profile._snapshot()
        self.assertFalse(self.profile.gpa6Config.mapping.motion()["present"])
        self.assertTrue(self.editor.editable)
        self.assertEqual(self.profile._snapshot(), before)
        self.editor.target = 2
        self.assertTrue(self.profile.gpa6Config.mapping.motion()["present"])

    def test_no_keys_secondary_clear_and_invalid_edits(self):
        self.package.mapping.set_motion(target="right stick", keys=("m1", "rt"))
        self.load()
        self.editor.secondKey = 0
        self.assertEqual(self.profile.gpa6Config.mapping.motion()["keys"], ("m1", None))
        for edit in (lambda: setattr(self.editor, "key", 0),
                     lambda: setattr(self.editor, "mouseRadius", 256),
                     lambda: self.editor.setCoordinate(0, 0, 255)):
            before = self.profile._snapshot()
            edit()
            self.assertTrue(self.editor.error)
            self.assertEqual(self.profile._snapshot(), before)
        self.editor.invertY = True
        self.assertFalse(self.editor.error)
        raw = bytearray(self.package.mapping._motion_record()[0])
        raw[13:21] = bytes([0, 255]) * 4
        self.package.mapping = replace_record(self.package.mapping, raw)
        self.load()
        self.assertFalse(self.editor.hasKey)
        self.assertEqual(self.editor.enableType, -1)
        self.editor.key = KEYS.index("lt")
        self.assertTrue(self.editor.hasKey)
        self.assertEqual(self.editor.enableType, 0)

    def test_target_changes_reset_curve_but_off_and_same_target_keep_it(self):
        self.editor.target = 2
        self.editor.setCoordinate(1, 0, 200)
        self.editor.midpointCount = 2
        nodes = self.editor.nodes
        self.editor.target = 2
        self.assertEqual(self.editor.nodes, nodes)
        self.editor.target = 0
        self.assertEqual(self.editor.nodes, nodes)
        self.editor.target = 3
        self.assertEqual(self.editor.midpointCount, 0)
        self.assertEqual((self.editor.nodes[-1]["x"], self.editor.nodes[-1]["y"]), (255, 51))

    def test_unknown_duplicate_and_no_imu_records_are_read_only(self):
        self.package.mapping.set_motion(target=2)
        good = self.package.mapping.copy()
        parsed = gpa6_layout.parse(good.blob)
        data, extensions = parsed.data, parsed.extensions
        _, a, b = next(item for item in extensions if item[0] == 5)
        invalid = (replace_record(good, bytes([255] * 24)),
                   replace_record(good, bytes(23)),
                   xmul.MappingConfig(data[:b] + data[a:b] + data[b:]))
        for config in invalid:
            self.package.mapping = config
            self.load()
            self.assertFalse(self.editor.editable)
            self.assertTrue(self.editor.issue)
            before = self.profile._snapshot()
            self.editor.target, self.editor.invertX, self.editor.key = 0, True, 2
            self.assertEqual(self.profile._snapshot(), before)
            self.profile.gpa6Buttons.addAction()
            self.assertTrue(self.profile.dirty)
            self.assertTrue(self.editor.issue)
        self.package.mapping = good
        self.package.source["features_raw"] &= ~1
        self.load()
        self.assertFalse(self.editor.editable)
        self.assertIn("does not report", self.editor.issue)

    def test_unordered_curve_blocks_only_curve_edits(self):
        self.package.mapping.set_motion(target=2)
        raw = bytearray(self.package.mapping._motion_record()[0])
        raw[0], raw[2] = 200, 100
        self.package.mapping = replace_record(self.package.mapping, raw)
        self.load()
        self.assertTrue(self.editor.editable)
        self.assertFalse(self.editor.curveEditable)
        self.assertTrue(self.editor.curveIssue)
        self.editor.invertX = True
        self.assertEqual(self.profile.gpa6Config.mapping._motion_record()[0][:11], raw[:11])

    def test_late_ack_keeps_new_edits_and_unrelated_mapping_edit_refreshes(self):
        self.editor.target = 2
        self.profile.write(False)
        request = self.profile.gpa6Controller.session.request
        self.editor.invertX = True
        self.assertTrue(self.profile.gpa6Controller.finished(request, request.candidate))
        self.assertTrue(self.profile.dirty)
        self.profile.gpa6Buttons.addAction()
        self.assertTrue(self.editor.invertX)
        self.assertEqual(self.editor.target, 2)
        self.profile.clear()
        self.assertFalse(self.editor.editable)
        self.assertFalse(self.profile.gpa6Controller.finished(request, request.candidate))


class GyroWorkerTests(unittest.TestCase):
    def setUp(self):
        self.pad = FakeApex6()
        self.app = App()
        self.app.start(False)
        self.worker = self.app.thread.worker
        bind_worker(self.worker, self.pad)
        self.errors = []
        self.worker.failed.connect(self.errors.append)
        self.app.reload()
        until(lambda: self.app.profile.loaded and self.app.lighting.loaded)
        self.profile = self.app.profile
        self.editor = self.profile.gpa6Gyro

    def tearDown(self):
        self.app.shutdown()
        QT.processEvents()

    def apply(self, save=False):
        self.profile.write(save)
        until(lambda: not self.profile.writing)

    def test_apply_save_reload_and_other_domains_unchanged(self):
        before = {ram: self.pad.ram(ram) for ram in (1, 4, 6)}
        self.editor.target = 2
        self.editor.key = KEYS.index("m4")
        self.editor.secondKey = KEYS.index("lt")
        self.editor.enableType = 1
        self.editor.invertY = True
        self.editor.midpointCount = 2
        wanted = bytes(self.profile.gpa6Config.mapping.blob)
        self.apply()
        self.assertFalse(self.errors)
        self.assertFalse(self.profile.dirty)
        self.assertEqual(self.pad.ram(5), wanted)
        self.assertEqual({ram: self.pad.ram(ram) for ram in before}, before)
        self.apply(True)
        self.pad.power_cycle()
        self.assertEqual(self.pad.ram(5), wanted)
        self.app.reload()
        until(lambda: self.profile.loaded and self.editor.target == 2)
        self.assertEqual(self.editor.key, KEYS.index("m4"))
        self.assertTrue(self.editor.invertY)
        self.assertEqual(self.editor.midpointCount, 2)

    def _refuse_stale_edit(self):
        self.pad.history.clear()
        self.errors.clear()
        self.apply()
        self.assertTrue(self.errors)
        self.assertTrue(self.profile.dirty)
        self.assertEqual(self.editor.target, 2)
        self.assertFalse(self.profile.canApply or self.app.lighting.canWrite)
        self.assertFalse(any(cmd in (0xa0, 0xa2, 0xa4, 0xa7, 0x53) for cmd, _ in self.pad.history))

    def test_stale_mapping_never_writes(self):
        self.editor.target = 2
        self.pad.configs[0][5] = xmul.timing(self.pad.ram(5), long_ms=4321)
        self._refuse_stale_edit()

    def test_stale_slot_never_writes(self):
        self.editor.target = 2
        self.pad.change_profile(1)
        self._refuse_stale_edit()

    def test_lost_commit_retains_the_draft_until_reload(self):
        self.editor.target = 2
        self.editor.key = KEYS.index("rt")
        wanted = bytes(self.profile.gpa6Config.mapping.blob)
        chunks = (len(wanted) + 15) // 16
        self.pad.faults[0xa4] = deque([None] * (1 + chunks) + ["drop"])
        self.apply()
        self.assertTrue(self.errors)
        self.assertTrue(self.profile.dirty)
        self.assertEqual(self.pad.ram(5), wanted)
        self.assertTrue(self.profile.reloadRequired)
        self.assertFalse(self.profile.canApply)
        self.app.reload()
        until(lambda: self.profile.loaded and not self.profile.reloadRequired)
        self.assertFalse(self.profile.dirty)
        self.assertEqual(self.profile.gpa6Config.mapping.blob, wanted)
        self.assertEqual(sum(cmd == 0xa4 and data[0] == 2 for cmd, data in self.pad.history), 1)

    def test_reconnect_keeps_gyro_edits_and_reload_follows_active_slot(self):
        self.editor.target = 2
        before = self.profile._snapshot()
        self.pad.change_profile(3)
        self.app.editing.read_the_rest(keep_edits=True)
        until(lambda: self.profile.gpa6Controller.active_slot == 3)
        self.assertEqual(self.profile._snapshot(), before)
        self.assertFalse(self.profile.canSaveToFlash)
        self.profile.write(False)
        self.assertFalse(self.profile.writing)
        self.app.reload()
        until(lambda: self.profile.loaded and self.profile.cfgId == 3)
        self.assertFalse(self.profile.dirty)
        self.assertEqual(self.editor.target, self.profile.gpa6Config.mapping.motion()["target"])


if __name__ == "__main__":
    unittest.main()
