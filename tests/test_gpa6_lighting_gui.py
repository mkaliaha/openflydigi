#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise the same lighting controls against every GPA6 profile owner."""
from collections import deque
import json
import struct
import unittest

from test_apex6_gui import App, MockBusTests, blocks, mock, until
from test_gpa6_family import VARIANTS


class Gpa6LightingTests(MockBusTests):
    def test_base(self):
        self.exercise(VARIANTS[0])

    def test_pro(self):
        self.exercise(VARIANTS[1])

    def test_vader(self):
        self.exercise(VARIANTS[2])

    def test_vader_retains_an_enabled_vibration_flag(self):
        self.exercise(VARIANTS[2], sync=True)

    def test_phantom(self):
        self.exercise(VARIANTS[3])

    def exercise(self, spec, *, sync=False):
        self.bus.write_text(json.dumps({"hide_real": True, "devices": [spec]}))
        pad = mock.instance("mock:pad0")
        # A legal captured LGHT can omit the trailing vibration byte. Undo
        # must restore those bytes exactly, even after changing brightness.
        payload = bytes((5, 65, 75)) + (b"\x01" if sync else b"")
        header = b"LGHT" + struct.pack("<HI", 2, len(payload))
        original = blocks.wrap_blob(header + struct.pack("<H", sum(header))
                                    + payload + struct.pack("<H", sum(payload)))
        pad.configs[0][4] = original
        vader = spec["code"] == "f5"
        app = App()
        self.addCleanup(app.shutdown)
        app.navigation.activate()
        app.start()
        until(lambda: app.vader5.editable if vader else app.profile.canApply and app.lighting.canWrite)
        app.selection.info_timer.stop()
        app.selection.devices_timer.stop()
        pad.history = deque()
        owner = app.navigation.currentGpa6
        lights = owner.featureProperties("lighting")["lights"]
        self.assertIs(lights, owner.profile.lights)
        self.assertTrue(lights.canWrite)

        def dirty():
            self.assertEqual(lights.dirty, owner.lightingDirty)
            return lights.dirty

        self.assertEqual(lights.effect, 5)
        lights.brightness = 32
        self.assertTrue(dirty())
        lights.brightness = 65
        self.assertFalse(dirty())
        lights.effect = 3
        lights.speed = 90
        for i in range(8):
            lights.setColour(lights.paletteRevision, i, f"#1234{i:02x}")
        self.assertFalse(lights.colours.canAdd)
        palette = [(18, 52, i) for i in range(8)]
        self.assertEqual(lights.colours.colours(), palette)
        stale = lights.paletteRevision
        lights.effect = 1
        self.assertEqual(lights.colours.count, 1)
        lights.setColour(lights.paletteRevision, 0, "#abcdef")
        lights.gripSync = not sync
        self.assertEqual(lights.hasGripSync, not vader)
        self.assertEqual(lights.gripSync, sync if vader else not sync)
        lights.effect = 3
        lights.setColour(stale, 0, "#ffffff")
        self.assertEqual(lights.colours.colours(), palette)
        self.assertEqual(lights.speed, 90)
        self.assertEqual(pad.ram(4), original)
        self.assertFalse(pad.history)

        review = app.navigation.requestGpa6Write(app.navigation.currentGpa6, True, False)
        self.assertTrue(review)
        app.navigation.proceed(review)
        self.assertTrue(lights.writing and not lights.canWrite)
        until(lambda: not lights.writing)
        self.assertTrue(lights.canWrite)
        self.assertFalse(dirty())
        decoded = blocks.lighting_config(pad.ram(4))
        self.assertEqual(decoded["vibration"], sync if vader else not sync)
        self.assertEqual(decoded["base"], dict(mode=3, config=dict(
            brightness=65, speed=90, colors=[dict(zip("rgb", rgb)) for rgb in palette])))
        self.assertNotIn(0xa7, [command for command, _ in pad.history])

        # A verified Apply retires hidden palettes. Reopening Solid copies
        # the applied gradient's first colour, not the previous Solid draft.
        lights.effect = 1
        self.assertEqual(lights.colours.colours(), palette[:1])

        # A mode without colours cannot carry an inactive palette across
        # Apply. The next edit starts with the verified block's defaults.
        lights.effect = 4
        review = app.navigation.requestGpa6Write(app.navigation.currentGpa6, True, False)
        self.assertTrue(review)
        app.navigation.proceed(review)
        self.assertTrue(lights.writing and not lights.canWrite)
        until(lambda: not lights.writing)
        self.assertTrue(lights.canWrite)
        self.assertFalse(dirty())
        lights.effect = 3
        self.assertEqual(lights.colours.colours(), [(255, 255, 255)])


if __name__ == "__main__":
    unittest.main()
