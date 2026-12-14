#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise both legacy editors together over the real Qt queue and a private mock bus."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.test_apex6_gui import MockBusTests, mock, until
from flydigi import lighting
from flydigi.codecs import legacy
from flydigi.mock.pad import blank_blob


class SharedSaveTests(MockBusTests):
    def start(self, code):
        self.configure([code], [True])
        self.launch()
        self.app.selection.info_timer.stop()
        self.app.selection.devices_timer.stop()
        self.profile, self.lights = self.app.profile, self.app.lighting
        until(lambda: self.profile.canApply and self.lights.canWrite)
        self.pad = mock.instance("mock:pad0")
        self.assertEqual(self.profile.modelCode, code)

    def check_external_changes(self, code):
        self.start(code)
        self.profile.title = "Visible"
        self.lights.brightness = 11
        self.pad._stage(0)
        baseline = self.pad.led_blob[lighting.OFF_BRIGHTNESS]
        self.pad.led_blob[lighting.OFF_BRIGHTNESS] = 7
        self.profile.write(True)
        until(lambda: not self.profile.writing)
        self.assertNotIn(0, self.pad.saved)
        self.assertTrue(self.profile.dirty and self.lights.dirty)
        self.assertIn("Lighting changed", self.app.device.error)

        # Restore the original lighting on the mock and change only mapping.
        self.pad.led_blob[lighting.OFF_BRIGHTNESS] = baseline
        external = legacy.MappingConfig(self.pad.blobs[0])
        external.title = "Unseen"
        self.pad.blobs[0][:] = external.blob
        self.lights.write(True)
        until(lambda: not self.lights.writing)
        self.assertNotIn(0, self.pad.saved)
        self.assertTrue(self.profile.dirty and self.lights.dirty)
        self.assertIn("Profile changed", self.app.device.error)

    def test_apex_rejects_changes_to_either_domain(self):
        self.check_external_changes("k5")

    def test_vader_rejects_changes_to_either_domain(self):
        self.check_external_changes("f5")

    def check_staged(self, code):
        self.start(code)
        self.assertEqual(self.profile.separateRecordingWarning, "")
        for mapping_first in (True, False):
            with self.subTest(mapping_first=mapping_first):
                first, second = ((self.profile, self.lights) if mapping_first else
                                 (self.lights, self.profile))
                self.profile.title = "First" if mapping_first else "Second"
                self.lights.brightness = 11 if mapping_first else 13
                self.assertIn("Apply and save", self.profile.hint)
                self.assertNotIn("takes effect now", self.profile.hint)
                first.write(False)
                until(lambda: not first.writing)
                self.assertTrue(first.saveNeeded)
                second.write(True)
                self.profile.title = "Later"
                self.lights.brightness = 22
                until(lambda: not second.writing)
                self.assertFalse(first.saveNeeded or second.saveNeeded)
                self.assertTrue(first.dirty and second.dirty)
                self.assertEqual((self.profile.title, self.lights.brightness), ("Later", 22))
                self.pad.active = 1
                self.pad.active = 0
                self.assertEqual(legacy.MappingConfig(self.pad.saved[0]).title, "First" if mapping_first else "Second")
                self.assertEqual(self.pad.led_blob[lighting.OFF_BRIGHTNESS], 11 if mapping_first else 13)

    def test_apex_combined_commit_keeps_newer_drafts(self):
        self.check_staged("k5")

    def test_vader_combined_commit_keeps_newer_drafts(self):
        self.check_staged("f5")

    def test_vader_inline_slot_warns_without_marking_valid_bytes_corrupt(self):
        self.start("f5")
        self.pad.blobs[1][:] = blank_blob("Old", 0x0301)
        self.profile.select(1)
        until(lambda: self.profile.canApply and self.profile.cfgId == 1)
        self.assertIn("v3.1", self.profile.separateRecordingWarning)
        self.assertEqual(self.profile.macroWarning, "")
        self.profile.select(0)
        until(lambda: self.profile.canApply and self.profile.cfgId == 0)
        self.assertEqual(self.profile.separateRecordingWarning, "")

    def test_postcommit_drift_locks_both_editors(self):
        self.start("f5")
        save = self.pad._save

        def changed(payload):
            result = save(payload)
            self.pad.macro_blobs[0][56] ^= 1
            return result

        with patch.object(self.pad, "_save", changed):
            self.lights.brightness = 7
            self.lights.write(True)
            until(lambda: not self.lights.writing)
        self.assertIn(0, self.pad.saved)
        self.assertTrue(self.profile.reloadRequired and self.lights.dirty)
        self.assertFalse(self.profile.canApply or self.lights.canWrite)


if __name__ == "__main__":
    unittest.main()
