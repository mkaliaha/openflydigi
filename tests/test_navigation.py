#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Routing and discard decisions require no Qt or controller."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi.domain.devices import Driver, Feature, controller_features
from gui.navigation_policy import BY_KEY, SECTIONS, Draft, Intent, Review, Selection


class NavigationTests(unittest.TestCase):
    def setUp(self):
        self.apex = Selection("pad", controller_features(Driver.APEX6, {"dualsense_relay": True}))
        self.vader = Selection("pad", controller_features(Driver.VADER5, {}))
        self.dock = Selection("dock", controller_features(Driver.DOCK, {}))
        self.draft = Draft("uid:first", 1, 42, 0, 0, "k5", False, False, False, False, False, False)

    def test_routes_use_stable_identifiers_across_editor_families(self):
        self.assertEqual(len(BY_KEY), len(SECTIONS))
        self.assertEqual(self.vader.next_section("buttons", "pad"), "buttons")
        for section in SECTIONS:
            if section.editor:
                self.assertEqual(self.vader.page(section), "Gpa6Page")
                self.assertEqual(self.apex.page(section), "Gpa6Page")
        self.assertTrue(BY_KEY["buttons"].editor)
        self.assertEqual(self.vader.next_section("dualsense", "pad"), "controller")
        self.assertEqual(self.dock.next_section("macros", "pad"), "dock")
        self.assertEqual(self.apex.next_section("dock", "dock"), "controller")
        self.assertEqual([s.key for s in SECTIONS if self.dock.visible(s)], ["devices", "dock", "setup"])
        self.assertEqual([s.key for s in SECTIONS if self.vader.visible(s)],
                         ["devices", "controller", "device", "buttons", "macros", "sticks",
                          "gyro", "vibration", "triggers", "lighting", "setup"])

    def test_frontmost_controller_capabilities_drive_navigation(self):
        def legacy(**caps):
            return Selection("pad", controller_features(Driver.LEGACY, caps))

        self.assertFalse(legacy().visible(BY_KEY["triggers"]))
        travel = legacy(trigger_travel=True)
        self.assertTrue(travel.visible(BY_KEY["triggers"]))
        self.assertFalse(travel.visible(BY_KEY["games"]))
        self.assertFalse(legacy(trigger_motors=True).visible(BY_KEY["triggers"]))
        self.assertTrue(legacy(adaptive_triggers=True).visible(BY_KEY["games"]))
        self.assertTrue(self.vader.visible(BY_KEY["triggers"]))
        self.assertTrue(self.apex.visible(BY_KEY["triggers"]))
        self.assertFalse(self.apex.visible(BY_KEY["screen"]))
        live = Selection("pad", controller_features(Driver.APEX6, {}, panel=True, playing=True))
        self.assertTrue(live.visible(BY_KEY["screen"]))
        self.assertFalse(self.apex.visible(BY_KEY["xhaptics"]))
        self.assertTrue(live.visible(BY_KEY["xhaptics"]))

    def test_restricted_reader_cannot_inherit_live_features(self):
        caps = dict(dualsense_relay=True, trigger_haptic=True, screen=True, adaptive_triggers=True)
        reused = controller_features(Driver.VADER5, caps, panel=True, playing=True)
        self.assertEqual(self.vader.features, reused)
        self.assertNotIn(Feature.BACKGROUND_STATUS, reused)
        self.assertIn(Feature.BACKGROUND_STATUS, self.apex.features)

    def test_confirmations_bind_source_generation_revision_and_original_slot(self):
        review = Review(10, self.draft, Intent.PAD, "uid:next")
        self.assertTrue(review.matches(10, self.draft))
        self.assertFalse(review.matches(11, self.draft))
        for change in (dict(selector="uid:next"), dict(generation=3), dict(revision=43),
                       dict(slot=2), dict(native_revision=1), dict(lighting_staged=True)):
            self.assertFalse(review.matches(10, replace(self.draft, **change)))

    def test_only_discarded_domains_need_confirmation(self):
        lights = replace(self.draft, lighting_dirty=True)
        self.assertTrue(lights.losses(Intent.SLOT).needs_confirmation)
        self.assertTrue(lights.losses(Intent.RESET_ALL).needs_confirmation)
        self.assertTrue(lights.losses(Intent.RELOAD).needs_confirmation)
        for code in ("f5", "k6"):
            self.assertTrue(replace(lights, code=code).losses(Intent.SLOT).needs_confirmation)
        staged = replace(self.draft, profile_staged=True)
        self.assertFalse(staged.losses(Intent.RELOAD).needs_confirmation)
        self.assertTrue(staged.losses(Intent.SLOT).staged)
        for intent in (Intent.CLOSE, Intent.TRAY, Intent.PAD):
            self.assertTrue(staged.losses(intent).needs_confirmation)
            self.assertTrue(lights.losses(intent).needs_confirmation)
            self.assertTrue(replace(self.draft, inactive_dirty=True).losses(intent).needs_confirmation)


if __name__ == "__main__":
    unittest.main()
