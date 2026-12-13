#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Desktop transactions on a protocol-110 controller retaining a 1.9 profile."""
import unittest
from unittest.mock import Mock

from test_apex6_gui import QT
from test_apex6_firmware import pad_for, vector
from flydigi import gpa6_backup, gpa6_config, gpa6_profile
from gui.apex6 import Backend
from gui.models.profile import ProfileModel


class FirmwareProfileTests(unittest.TestCase):
    def setUp(self):
        self.pad = pad_for(110)
        self.model = ProfileModel()
        self.model.modelCode = "k6"
        self.model.setSlotCount(4)
        self.model.setActive(0)
        config = gpa6_backup.read_config(self.pad)
        self.model.profileLoaded(0, gpa6_backup.pack_config(config), "Profile 1")
        self.sent = []
        self.model.apex6WriteRequested.connect(lambda *args: self.sent.append(args))

    def test_press_controls_follow_the_loaded_firmware(self):
        buttons = self.model.nativeButtons
        for sku, firmware, fixed in ((150, 0x9086, 300), (149, 0x9086, 0), (150, 0x9068, 0)):
            self.pad.device_type, self.pad.main_firmware = sku, firmware
            config = gpa6_backup.read_config(self.pad)
            self.model.profileLoaded(0, gpa6_backup.pack_config(config), "Profile 1")
            self.assertEqual(buttons.fixedLongPress, fixed)
            buttons.longPress = 725
            self.assertEqual(self.model.dirty, not fixed)

    def test_new_zone_then_curve_on_retained_layout_uses_writable_coordinates(self):
        self.pad.main_firmware = 0x9086
        config = gpa6_backup.read_config(self.pad)
        self.model.profileLoaded(0, gpa6_backup.pack_config(config), "Profile 1")
        self.assertTrue(self.model.nativePlaybackLimits)
        triggers = self.model.nativeTriggers
        triggers.addZone()
        triggers.setCoordinate(0, 0, 10)
        triggers.setCoordinate(0, 1, 64)  # Pro releases at physical zero.
        self.assertFalse(triggers.error)
        self.assertEqual(triggers.nodes[0]["y"], 64)
        triggers.setCoordinate(1, 1, 68)
        self.assertIn("never activates", triggers.error)
        self.assertEqual(triggers.nodes[1]["y"], 255)
        self.model.write(False)
        _, request, before, _, _ = self.sent.pop()
        self.assertEqual(gpa6_backup.unpack_config(before).mapping.blob, vector("legacy"))
        current = gpa6_backup.unpack_config(request).mapping
        self.assertEqual(current.response_curve("trigger", "left")["start"], (10, 64))
        self.assertEqual(current.trigger_zones("left")[-1]["start"], 64)

    def test_pro_trigger_sampling_can_hit_a_one_unit_ramp_but_not_a_jump(self):
        self.pad.main_firmware = 0x9086
        config = gpa6_backup.read_config(self.pad)
        config.mapping.set_response_curve("trigger", "left", points=[(64, 0), (65, 255)])
        self.model.profileLoaded(0, gpa6_backup.pack_config(config), "Profile 1")
        triggers = self.model.nativeTriggers
        triggers.addZone()
        triggers.stop = 180
        self.assertFalse(triggers.error)
        self.assertEqual(triggers.stop, 180)
        triggers.setCoordinate(2, 0, 64)
        self.assertIn("skips its range", triggers.error)
        self.assertEqual(triggers.nodes[2]["x"], 65)

    def test_failed_migration_leaves_working_profile_and_retry_baseline_exact(self):
        self.model.write(True)
        slot, request, before, saved, uid = self.sent.pop()
        self.assertEqual(bytes(gpa6_backup.unpack_config(request).mapping.blob), vector("base"))
        self.assertEqual(bytes(gpa6_backup.unpack_config(before).mapping.blob), vector("legacy"))
        self.model.apex6WriteFailed(slot, request)
        self.assertEqual(self.model.nativeConfig.mapping.blob, vector("legacy"))
        self.assertFalse(self.model.dirty)
        self.model.write(True)
        self.assertEqual(self.sent.pop(), (slot, request, before, saved, uid))
        self.assertTrue(self.model.apex6Written(slot, request, saved))
        self.assertEqual(self.model.nativeConfig.mapping.blob, vector("base"))
        self.model.nativeMouse.active = True
        self.model.write(False)
        self.assertEqual(self.sent[-1][2], request)

    def test_ack_keeps_edits_made_while_saving(self):
        self.model.write(True)
        slot, request, _, saved, _ = self.sent.pop()
        self.model.nativeTilt.active = True
        self.assertTrue(self.model.apex6Written(slot, request, saved))
        self.assertTrue(self.model.nativeTilt.active)
        self.assertTrue(self.model.dirty)
        self.model.write(False)
        self.assertEqual(self.sent[-1][2], request)
        self.assertIn("tilt_stick", gpa6_backup.unpack_config(self.sent[-1][1]).mapping.mapping_features())

    def save_lighting(self):
        worker = Mock()
        config = self.model.nativeConfig
        light = gpa6_config.encode_lighting({"base": {"mode": 4, "config": {"brightness": 65, "speed": 50}}})
        Backend(worker, self.pad).write_lighting(light, config.lighting, True, self.pad.uid, 0)
        self.model.apex6LightingWritten(*worker.apex6_lighting_written.emit.call_args.args)
        self.assertEqual(self.pad.ram(4), light)

    def test_lighting_save_advances_baseline_without_overwriting_local_edits(self):
        self.model.nativeTriggers.zoneOutput = 2
        self.save_lighting()
        self.assertTrue(self.model.dirty)
        self.assertEqual(self.model.nativeTriggers.zoneOutput, 2)
        self.model.write(False)
        self.assertEqual(gpa6_backup.unpack_config(self.sent[-1][2]).mapping.blob, vector("base"))

    def test_lighting_save_uses_pad_remap_and_the_next_profile_edit_keeps_it(self):
        self.pad.main_firmware = 0x9086
        self.pad.configs[0][5] = gpa6_profile.remap(vector("legacy"), "m1", "m1")
        config = gpa6_backup.read_config(self.pad)
        self.model.profileLoaded(0, gpa6_backup.pack_config(config), "Profile 1")
        self.model.nativeHaptics.left.enabled = True
        self.model.write(True)
        self.assertEqual(gpa6_backup.unpack_config(self.sent[-1][1]).mapping.blob, config.mapping.blob)
        self.model.apex6WriteFailed(0, self.sent.pop()[1])
        remap = gpa6_profile.remap(self.pad.ram(5), "m1", "a")
        self.pad.configs[0][5] = remap
        self.save_lighting()
        self.assertEqual(self.model.nativeConfig.mapping.blob, remap)
        self.assertTrue(self.model.dirty and self.model.nativeHaptics.left.enabled)
        self.model.write(False)
        Backend(Mock(), self.pad).write_profile(*self.sent.pop())
        self.assertEqual(self.pad.ram(5), remap)
        self.assertEqual(self.pad.ram(6)[1], 2)

    def test_lighting_save_conflicting_mapping_keeps_draft_for_review(self):
        self.model.nativeTriggers.zoneOutput = 2
        changed = gpa6_profile.remap(self.pad.ram(5), "m1", "a")
        self.pad.configs[0][5] = changed
        self.save_lighting()
        self.assertTrue(self.model.reloadRequired and self.model.dirty)
        self.assertEqual(self.model.nativeTriggers.zoneOutput, 2)
        self.model.write(False)
        self.assertFalse(self.sent)
        self.assertEqual(self.pad.ram(5), gpa6_profile.upgrade_to_110(changed))


if __name__ == "__main__":
    unittest.main()
