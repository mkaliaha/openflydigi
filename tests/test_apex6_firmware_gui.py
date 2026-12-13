#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Desktop transactions on a protocol-110 controller retaining a 1.9 profile."""
import unittest

from test_apex6_gui import QT
from test_apex6_firmware import pad_for, vector
from flydigi import gpa6_backup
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

    def test_lighting_save_advances_baseline_without_overwriting_local_edits(self):
        self.model.nativeTriggers.zoneOutput = 2
        config = self.model.nativeConfig
        self.model.apex6LightingWritten(config.lighting, True, config.source["uid"], 0)
        self.assertTrue(self.model.dirty)
        self.assertEqual(self.model.nativeTriggers.zoneOutput, 2)
        self.model.write(False)
        self.assertEqual(gpa6_backup.unpack_config(self.sent[-1][2]).mapping.blob, vector("base"))


if __name__ == "__main__":
    unittest.main()
