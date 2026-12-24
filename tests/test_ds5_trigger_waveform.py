#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Render USB game effect blocks without a controller."""
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flydigi import ds5, gpa6
from flydigi.ds5_trigger_waveform import ACTIVE_TYPES, QUIET_TYPES, SUPPORTED_TYPES, TriggerWaveforms, preset


def command(block, side=0):
    data = bytes.fromhex(block).ljust(11, b"\0")
    return ds5.TriggerEffect(("left", "right")[side], data[0], data[1:])


def left(renderer, block, travel, now):
    return renderer.render({0: command(block)}, (travel, 0), now)[0]


class TriggerWaveformTests(unittest.TestCase):
    def assertTone(self, samples, hz, level, elapsed=0):
        self.assertEqual(len(samples), 8)
        level += .4 * level * (1 - level)
        for i, sample in enumerate(samples):
            self.assertAlmostEqual(sample, level * math.sin(math.tau * hz * (elapsed + i / 1000)))

    def test_sdl_testcontroller_blocks_on_both_sides(self):
        # Literal effects from SDL/test/testcontroller.c. The last sample
        # places Hz first and the raw gate last.
        for side in (0, 1):
            r = TriggerWaveforms()
            travel = [0, 0]
            travel[side] = 127
            samples, selector = r.render({side: command("01 00 6e", side)}, travel, 10)
            self.assertEqual(selector, side)
            self.assertTone(samples, 85, 110 / 255)
            cmd = {side: command("06 0f 3f 80", side)}
            self.assertEqual(r.render(cmd, travel, 11), ((), 0))
            travel[side] = 128
            samples, selector = r.render(cmd, travel, 12)
            self.assertEqual(selector, side)
            self.assertTone(samples, 15, 1)
            self.assertEqual(r.render({side: command("05", side)}, travel, 13), ((), 0))

    def test_mode4_presets_cover_all_decoded_types_on_either_side(self):
        cases = {
            # SDL testcontroller's two active example packets.
            "01 00 6e": (0, 110, 85, 32),
            "06 0f 3f 80": (0, 192, 15, 128),
            "02 34 4d ff": (1, 96, 1, 77),
            "11 2a 05": (0, 128, 85, 42),
            "12 10 40 05": (1, 48, 1, 64),
            "21 04 00 00 00 00 00": (0, 32, 85, 52),
            "22 22 00 39": (1, 96, 1, 128),
            "23 02 01 0d 0a": (0, 192, 10, 32),
            "25 0c 00 00": (1, 12, 1, 77),
            "26 ff 03 24 49 92 24 00 00 17": (0, 120, 23, 32),
            "27 02 02 07 7d 02": (0, 192, 125, 32),
        }
        self.assertEqual({command(block).type for block in cases}, ACTIVE_TYPES)
        for side in (0, 1):
            for block, expected in cases.items():
                self.assertEqual(preset(command(block, side)), bytes(expected), block)
            for block in ("05", "00", "06 00 3f 00", "21 00 00", "25 0e 00 07", "27 02 02 07 7d 00"):
                self.assertIsNone(preset(command(block, side)), block)

    def test_progressive_and_discontinuous_zones(self):
        # Include zones 8/9 whose 3-bit levels live in the fourth strength byte.
        levels = (0, 8, 3, 0, 2, 4, 1, 7, 5, 6)
        mask = sum(1 << i for i, n in enumerate(levels) if n)
        packed = sum((n - 1) << (3 * i) for i, n in enumerate(levels) if n)
        for kind, hz in ((0x21, 85), (0x26, 23)):
            raw = bytes([kind]) + mask.to_bytes(2, "little") + packed.to_bytes(4, "little")
            block = (raw + bytes((0xaa, 0x55, 23, 0xf0))).hex()
            for zone, level in enumerate(levels):
                for travel in (max(1, (zone * 256 + 9) // 10), ((zone + 1) * 256 - 1) // 10):
                    samples = left(TriggerWaveforms(), block, travel, 10)
                    if level:
                        self.assertTone(samples, hz, level / 8)
                    else:
                        self.assertEqual(samples, ())

    def test_level_zero_disabled_mask_and_zero_rate(self):
        self.assertTrue(left(TriggerWaveforms(), "01 00 00", 1, 0))
        for block in ("11 00 00", "06 0f 00 00", "06 00 3f 00",
                      "21 00 00 ff ff ff ff", "26 ff 03 ff ff ff 3f 00 00 00",
                      "23 01 02 06 00", "27 01 02 3f 00 01"):
            self.assertEqual(left(TriggerWaveforms(), block, 255, 0), (), block)
        self.assertEqual(left(TriggerWaveforms(), "06 7d 3f 00", 0, 0), ())

    def test_limited_feedback_and_raw_vibration_saturation(self):
        r = TriggerWaveforms()
        self.assertEqual(left(r, "11 2a 05", 41, 5), ())
        self.assertTone(left(r, "11 2a 05", 42, 6), 85, 0.5)
        self.assertTone(left(r, "06 7d ff 01", 42, 7), 125, 1)

    def test_repeated_reports_keep_phase_and_late_ticks_skip_missed_samples(self):
        r = TriggerWaveforms()
        block = "26 ff 03 ff ff ff 3f 00 00 17 00"
        self.assertTone(left(r, block, 30, 200), 23, 1)
        self.assertTone(left(r, block, 255, 200.008), 23, 1, .008)
        # A changed padding byte and an unrecognized type leave phase intact.
        self.assertTone(left(r, block[:-2] + "ff", 120, 200.031), 23, 1, .031)
        self.assertTone(left(r, "24", 120, 200.333), 23, 1, .333)

    def test_weapon_break_release_and_rearm(self):
        # 0x0c selects zones 2 and 3. Their first 8-bit positions are 52 and 77.
        for block in ("25 0c 00 07", "02 34 4d ff", "12 34 4d 0a"):
            r = TriggerWaveforms()
            self.assertEqual(left(r, block, 0, 0), ())
            self.assertEqual(left(r, block, 76, .008), ())
            first = left(r, block, 77, .016)
            self.assertEqual(len(first), 8)
            self.assertGreater(max(first), .8)
            self.assertNotEqual(left(r, block, 255, .024), first)
            self.assertEqual(left(r, block, 255, .060), ())
            self.assertEqual(left(r, block, 60, .070), ())
            self.assertEqual(left(r, block, 255, .080), ())
            self.assertEqual(left(r, block, 51, .090), ())
            self.assertEqual(left(r, block, 255, .100), first)
            self.assertEqual(left(r, "05", 255, .101), ())
            self.assertEqual(left(r, block, 255, .102), ())
            self.assertEqual(left(r, block, 60, .103), ())
            self.assertEqual(left(r, block, 255, .104), ())
            self.assertEqual(left(r, "05", 51, .105), ())
            self.assertEqual(left(r, block, 255, .106), first)
            self.assertEqual(left(r, block, 0, .110), ())
            self.assertEqual(left(r, block, 255, .120), first)

    def test_reversed_simple_weapon_uses_pull_speed(self):
        def cross(time, force):
            r = TriggerWaveforms()
            block = "02 90 40 " + force
            self.assertEqual(left(r, block, 63, 0), ())
            return left(r, block, 84, time)
        self.assertEqual(cross(.010, "00"), cross(.010, "ff"))
        self.assertGreater(max(cross(.010, "00")), max(cross(.100, "00")))

    def test_rewasd_presets(self):
        r = TriggerWaveforms()
        self.assertEqual(left(r, "02 00 00 00", 0, 0), ())
        self.assertGreater(max(left(r, "02 00 00 00", 1, .01)), .1)
        self.assertEqual(left(r, "02 00 00 00", 255, .1), ())
        # Choppy sets spare high bits. Zones 1, 8 and 9 are active.
        choppy = "21 02 27 18 00 00 26 00 00 00 00"
        for travel, level in ((26, 4), (205, 7), (255, 5)):
            self.assertTone(left(TriggerWaveforms(), choppy, travel, 0), 85, level / 8)
        self.assertEqual(left(TriggerWaveforms(), choppy, 110, 0), ())

    def test_bow_draw_force_and_snap_force_are_independent(self):
        r = TriggerWaveforms()
        # Zone 1..5, draw strength 2 of 8, snap strength 8 of 8.
        block = "22 22 00 39"
        self.assertEqual(left(r, block, 0, 0), ())
        draw = left(r, block, 77, .01)
        self.assertAlmostEqual(max(abs(v) for v in draw),
                               max(abs(math.sin(math.tau * 85 * (.01 + i / 1000)))
                                   for i in range(8)) * .16875)
        self.assertGreater(max(left(r, block, 128, .02)), .8)
        self.assertEqual(left(r, block, 100, .1), ())

    def test_gallop_has_two_distinct_foot_intervals(self):
        r = TriggerWaveforms()
        # Zones 1..8, two footfalls at offsets 1 and 5 of eight, ten cycles/s.
        block = "23 02 01 0d 0a"
        self.assertEqual(left(r, block, 10, 0), ())
        self.assertEqual(left(r, block, 26, 1), ())
        self.assertTrue(left(r, block, 50, 1.014))
        self.assertEqual(left(r, block, 190, 1.033), ())
        self.assertTrue(left(r, block, 230, 1.064))
        self.assertEqual(left(r, block, 231, 1.114), ())
        self.assertEqual(left(r, block, 200, 1.314), ())

    def test_machine_cycles_between_requested_levels_and_gates_on_travel(self):
        r = TriggerWaveforms()
        # Zones 1..9, initial 0, peak 7, 125 Hz, 200 ms period.
        block = "27 02 02 07 7d 02"
        self.assertEqual(left(r, block, 5, 0), ())
        self.assertEqual(left(r, block, 26, 3), ())
        self.assertGreater(max(left(r, block, 255, 3.1)), .9)
        self.assertEqual(left(r, block, 255, 3.2), ())
        self.assertTone(left(r, "27 02 02 38 7d 00", 255, 4), 125, 1)

    def test_type_sets_unknown_and_factory_commands(self):
        self.assertEqual(ACTIVE_TYPES, {1, 2, 6, 0x11, 0x12, 0x21, 0x22, 0x23,
                                        0x25, 0x26, 0x27})
        self.assertEqual(QUIET_TYPES, {0, 5, 0xfc, 0xfd, 0xfe})
        self.assertEqual(SUPPORTED_TYPES, ACTIVE_TYPES | QUIET_TYPES)
        for kind in QUIET_TYPES:
            r = TriggerWaveforms()
            self.assertTrue(left(r, "01 00 ff", 255, 0))
            self.assertTrue(left(r, "ff", 255, .008))
            self.assertEqual(left(r, bytes([kind]).hex(), 255, .016), ())
            self.assertEqual(left(r, "ff", 255, .024), ())

    def test_malformed_known_effects_are_quiet(self):
        for block in ("11 00 0b", "12 0f 20 09", "12 10 80 09", "12 10 11 0b",
                      "25 0e 00 07", "25 02 01 07", "22 01 02 3f",
                      "23 02 01 3f ff", "27 01 00 3f 7d 01"):
            r = TriggerWaveforms()
            self.assertEqual(left(r, block, 0, 0), ())
            self.assertEqual(left(r, block, 128, .01), (), block)
        for kind in ACTIVE_TYPES:
            cmd = ds5.TriggerEffect("left", kind, b"")
            self.assertEqual(TriggerWaveforms().render({0: cmd}, (255, 255), 0), ((), 0))

    def test_shared_mix_is_symmetric_bounded_and_preserves_noise_floor(self):
        def render(left_cmd, right_cmd):
            effects = {0: command(left_cmd), 1: command(right_cmd, 1)}
            return TriggerWaveforms().render(effects, (220, 220), 0)
        full = "06 7d 3f 00"
        single, _ = render(full, "05")
        self.assertEqual(render(full, full), (single, 2))
        for other in ("06 fa 0f 00", "06 fa 3f 00"):
            block, side = render(full, other)
            self.assertEqual((block, side), render(other, full))
            self.assertEqual(side, 2)
            self.assertNotEqual(block, single)
            self.assertNotEqual(block, render(other, "05")[0])
            self.assertLessEqual(max(map(abs, block)), 1)
        # A 10 Hz wave at the boosted minimum level peaks one unit from neutral.
        level = 1 / 63 + .4 * (1 / 63) * (62 / 63)
        weak = tuple(level * math.sin(math.tau * 10 * i / 1000) for i in range(8))
        self.assertEqual(max(abs(gpa6.quantize(v) - 128) for v in weak), 1)
        self.assertEqual(render("06 0a 01 00", "05"), ((), 0))


if __name__ == "__main__":
    unittest.main()
