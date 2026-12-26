#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Synthetic USB, translator and scheduler tests for both Apex 5 renderers."""
import os
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import ds5, ds5_session, ds5_trigger_apex5 as adjustable, ds5_usbip, dsmode, relay
from flydigi.domain import trigger_tuning as tuning
from flydigi.runtime.adjustable_triggers import AdjustableInbox, adjustable as adjustable_writer
from flydigi.runtime.legacy_feedback import Inbox, LegacyFeedback, Trigger
from flydigi.runtime.legacy_relay import LegacyInput
from flydigi.storage import trigger_tuning as store
from tests.apex5_trigger_cases import ACTIVE, report


def effect(block, side="right"):
    b = bytes.fromhex(block).ljust(11, b"\0")
    return ds5.TriggerEffect(side, b[0], b[1:])


def profile(*, l2_delay_ms=0, r2_delay_ms=0, **effects):
    return tuning.parse({"version": 1, "effects": effects,
                         "l2_delay_ms": l2_delay_ms, "r2_delay_ms": r2_delay_ms})


class Presets(unittest.TestCase):
    def test_symmetric_fields(self):
        for side, index in (("left", 1), ("right", 2)):
            for block, (mode, *values) in ACTIVE.items():
                with self.subTest(block=block, side=side):
                    self.assertEqual(adjustable.translate(effect(block, side)),
                                     (index, mode, bytes(values).ljust(5, b"\0")))

    def test_all_masks_and_strengths(self):
        for mask in range(1024):
            zones = [i for i in range(10) if mask & (1 << i)]
            valid = len(zones) == 2 and 2 <= min(zones) and max(zones) <= 8
            strengths = []
            for level in range(8):
                mode, params = adjustable.preset(0x25, struct.pack("<HB7x", mask, level))
                self.assertEqual(mode, 3 if valid else 0)
                self.assertEqual(params[3:], bytes(2))
                strengths.append(params[2])
            if valid:
                if zones[1] == zones[0] + 1:
                    self.assertEqual(strengths, [1, 1, 1, 77, 80, 83, 85, 91])
                else:
                    self.assertEqual(strengths, [1, 77, 92, 108, 123, 138, 154, 169])

    def test_high_zones_holes_disabled_bits_and_packing(self):
        resistance = (48, 96, 122, 149, 176, 202, 228, 255)
        amplitude = (1, 12, 24, 70, 116, 163, 209, 255)
        for zone in range(10):
            for level in range(1, 9):
                mask = 1024 - (1 << zone)
                values = sum((level - 1) << (3 * i) for i in range(zone, 10))
                raw = struct.pack("<HI4x", mask, values | ((1 << (3 * zone)) - 1))
                self.assertEqual(adjustable.preset(0x21, raw),
                                 (1, bytes([round(255 * zone / 10), resistance[level - 1], 0, 0, 0])))
                for rate in (1, 15, 23, 80, 125, 255):
                    self.assertEqual(adjustable.preset(0x26, raw[:8] + bytes((rate, 0))),
                                     (2, bytes([round(255 * zone / 10), 1, amplitude[level - 1], rate, 0])))
        # Zones 7 and 9 at level 3, with a disabled zone 8 in between.
        p = struct.pack("<HI4x", 0x280, (2 << 21) | (7 << 24) | (2 << 27))
        self.assertEqual(adjustable.preset(0x21, p), (1, bytes([178, 96, 0, 0, 0])))

    def test_quiet_invalid_and_unknown(self):
        for block in ("00", "05", "fc", "fd", "fe", "02 00 00 00", "02 50 30 ff",
                      "06 00 3f 80", "06 0a 00 00", "11 00 0b", "11 10 00",
                      "12 0f 20 03", "12 10 75 05", "12 20 30 0b", "21 00 00 ff",
                      "21 04 04", "22 01 02", "23 0c 00 11 14", "25 0e 00",
                      "25 06 00", "25 04 02", "26 ff 03 ff", "27 02 02 07 7d 00"):
            self.assertEqual(adjustable.translate(effect(block)), (2, 0, bytes(5)), block)
        self.assertEqual(adjustable.translate(effect("01 00 00"))[2][1], 32)
        self.assertIsNone(adjustable.translate(effect("99")))
        for kind in range(256):
            for n in (0, 1, 9, 11):
                self.assertIsNone(adjustable.preset(kind, bytes(n)))

    def test_width_clipping_and_calibration(self):
        for span in (3000, 6000, 8000, 10000):
            for start in range(256):
                for end in (start, (255 + start) // 2, 255):
                    raw = bytes([start, end, 150]) + bytes(7)
                    _, (stroke, width, _, _, _) = adjustable.preset(2, raw, span=span)
                    base = max(0, (stroke * span + 254) // 255 - 300)
                    threshold = base + 500 + (span * width // 255) * 4 // 10
                    self.assertLess(threshold, span)
                    self.assertAlmostEqual(threshold / span, max(500 / span, end / 255), delta=.006)
        with self.assertRaises(ValueError):
            adjustable.preset(0x25, bytes(10), span=500)

    def test_adjacent_weapon_zones_lower_native_reset_without_moving_break(self):
        for start in range(2, 8):
            raw = struct.pack("<HB7x", 3 << start, 2)
            _, (stroke, width, _, _, match) = adjustable.preset(0x25, raw)
            reset = (stroke * 10000 + 254) // 255 + 200
            self.assertAlmostEqual(reset, 1000 * start - 200, delta=20)
            self.assertAlmostEqual(reset + (10000 * width // 255) * 4 // 10, (start + 1) * 1000, delta=9)
            self.assertFalse(match)

    def test_adjacent_compensation_is_specific_to_packed_weapon(self):
        for level in range(8):
            # Bow has the same two zones but keeps the original draw curve.
            raw = struct.pack("<HB7x", 12, level)
            self.assertEqual(adjustable.preset(0x22, raw)[1][:2], bytes([56, 38]))
            self.assertEqual(adjustable.preset(0x25, raw)[1][:2], bytes([41, 76]))
        # The estimate for releasing a deferred strength is independent
        # of the reset position encoded into the K5 hardware preset.
        self.assertEqual(adjustable.weapon_limits(effect("25 0c 00 02")), (53, 102))


class Selection(unittest.TestCase):
    def test_route_validation(self):
        self.assertNotIn("--adjustable-triggers", dsmode.relay_argv())
        self.assertIn("--adjustable-triggers", dsmode.relay_argv(adjustable_triggers=True))
        native = "uid:" + "ab" * 16
        with self.assertRaises(ValueError):
            dsmode.relay_argv(device=native, route=ds5_session.APEX6, adjustable_triggers=True)
        with self.assertRaises(ValueError), ds5_session.controller(native, route=ds5_session.APEX6,
                                                                  motors=False, adjustable_triggers=True):
            self.fail("Apex 6 accepted the Apex 5 renderer")


class Tuning(unittest.TestCase):
    def test_only_gallop_and_machine_start_at_ten_percent(self):
        for kind, setting in tuning.DEFAULTS.items():
            self.assertEqual(setting.strength_percent, 10 if kind in (0x23, 0x27) else 100)
        self.assertEqual(tuning.DEFAULTS[0x06].start_offset, 0)
        for block in ("23 02 01 0b 02", "27 04 01 31 14 06"):
            with self.subTest(block=block):
                for options, expected in (({}, 13), ({"pressure": 2}, 13),
                                          ({"strength_percent": 10}, 13), ({"strength_percent": 100}, 128)):
                    settings = profile(**{block[:2]: options})
                    self.assertEqual(adjustable.translate(effect(block), tuning=settings)[2][2], expected)

    def test_all_controls_per_effect(self):
        self.assertEqual(set(tuning.EFFECTS), {effect(block).type for block in ACTIVE})
        for block, (mode, *values) in ACTIVE.items():
            e = effect(block)
            code = block[:2]
            with self.subTest(block=block):
                def tuned(**options):
                    return adjustable.translate(e, tuning=profile(**{code: options}))
                self.assertEqual(tuned(), adjustable.translate(e))
                self.assertEqual(tuned(strength_percent=0), (2, 0, bytes(5)))
                if mode == 3:
                    self.assertGreater(tuned(strength_percent=200)[2][2], values[2])
                    self.assertNotEqual(tuned(end_offset=20)[2][:2], bytes(values[:2]))
                    for offset in (-255, 255):
                        self.assertEqual(tuned(start_offset=offset, end_offset=-offset)[1], 3)
                else:
                    self.assertEqual(tuned(start_offset=8)[2][0], values[0] + 8)
                    self.assertEqual(tuned(start_offset=-255)[2][0], 0)
                    full = tuned(strength_percent=100)[2][mode]
                    self.assertEqual(tuned(strength_percent=50)[2][mode], max(1, round(full / 2)))
                if mode == 2:
                    result = tuned(frequency_percent=400, pressure=38)[2]
                    self.assertEqual((result[1], result[3]), (38, min(255, 4 * values[3])))
        self.assertEqual(adjustable.translate(effect("25 0c 00 02"), tuning=profile(**{
            "25": {"start_offset": 8}}))[2][:2], bytes([49, 56]))

    def test_invalid_quiet_and_unknown_stay_so(self):
        config = profile(**{code: {"strength_percent": 200} for code in tuning.document(tuning.DEFAULTS)["effects"]})
        for block in ("00", "05", "fc", "06 00 3f 80", "11 0a 00", "12 10 40 ff",
                      "02 30 20 ff", "25 0e 00", "26 ff 03", "27 02 02 07 14 00", "ff"):
            self.assertEqual(adjustable.translate(effect(block), tuning=config), adjustable.translate(effect(block)))

    def test_release_thresholds_remain_ordered_at_the_endpoints(self):
        weapon = effect("25 0c 00 02")
        for offset, expected in ((-255, (0, 25)), (0, (77, 102)), (255, (254, 255))):
            config = profile(**{"25": {"end_offset": offset, "rearm_gap": 0}})
            self.assertEqual(adjustable.release_limits(weapon, config), expected)

    def test_reject_bad_config(self):
        for entry in ({"25": {"strength_percent": 201}}, {"25": {"rearm_gap": -1}},
                      {"02": {"release_after_break": 1}}, {"11": {"start_offset": True}},
                      {"21": {"pressure": 0}}, {"06": {"frequency_percent": 1.5}},
                      {"27": {"pressure": 256}}, {"05": {}}, {"25": None}):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                profile(**entry)
        for data in (None, {}, {"version": True, "effects": {}}, {"version": 2, "effects": {}},
                     {"version": 1, "effects": {}, "extra": False}):
            with self.assertRaises(ValueError):
                tuning.parse(data)

    def test_delays_are_optional_and_independent_of_effects(self):
        old = {"version": 1, "effects": {"25": {"rearm_gap": 8}}}
        loaded = tuning.parse(old)
        self.assertEqual((loaded.l2_delay_ms, loaded.r2_delay_ms), (0, 0))
        self.assertEqual(set(tuning.document(loaded)), {"version", "effects"})
        for key in ("l2_delay_ms", "r2_delay_ms"):
            edited = tuning.parse({**old, key: 100})
            self.assertNotEqual(edited, loaded)
            self.assertEqual(edited[0x25].rearm_gap, 8)
            self.assertEqual(tuning.parse(tuning.document(edited)), edited)
            for value in (True, -1, 101, 2.5, "12", None):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    tuning.parse({**old, key: value})
            with self.assertRaises(ValueError):
                profile(**{"25": {key: 1}})

    def test_roundtrip_and_file_limits(self):
        with TemporaryDirectory() as home, patch.dict(os.environ, XDG_CONFIG_HOME=home):
            self.assertEqual(store.load(), tuning.DEFAULTS)
            effects = {"26": {"pressure": 3}, "25": {"rearm_gap": 10}}
            changes = profile(l2_delay_ms=7, r2_delay_ms=100, **effects)
            store.save(changes, expected=tuning.DEFAULTS)
            with self.assertRaisesRegex(ValueError, "changed on disk"):
                store.save(profile(**{"25": {"release_margin": 12}}), expected=tuning.DEFAULTS)
            self.assertEqual(store.load(), changes)
            with self.assertRaisesRegex(ValueError, "changed on disk"):
                store.save(tuning.DEFAULTS, expected=profile(**effects))
            self.assertEqual(changes[0x25].release_after_break, True)
            self.assertEqual(changes[0x21], tuning.DEFAULTS[0x21])
            for raw in ('{"version":1,"effects":{},"effects":{}}', '{"version":NaN,"effects":{}}',
                        " " * (store.LIMIT + 1)):
                store.path().write_text(raw)
                with self.assertRaises(ValueError):
                    store.load()

    def test_only_new_clients_pick_up_saved_tuning(self):
        args = SimpleNamespace(quiet=True, motors=False)
        log = []
        def start():
            return adjustable_writer(relay.PadLink(), args, log.append).inbox

        with TemporaryDirectory() as home, patch.dict(os.environ, XDG_CONFIG_HOME=home):
            original = start()
            store.save(profile(r2_delay_ms=40, **{"21": {"strength_percent": 50}}), expected=tuning.DEFAULTS)
            replacement = start()
            store.path().write_text("{")
            fallback = start()
            self.assertIn("invalid Apex 5 tuning", log[-1])
            for inbox, strength in ((original, 96), (replacement, 48), (fallback, 96)):
                inbox.clock = lambda: 1.
                self.assertEqual(inbox.take_due(True), [])
                inbox.on_output(report("21 ff 03 49 92 24 09", "01 00 6e"))
                due = inbox.take_due(False)
                self.assertEqual(due[0].params[1], strength)
                if inbox is replacement:
                    self.assertEqual(len(due), 1)
                    self.assertAlmostEqual(inbox.timeout(None, 0), .040)
                else:
                    self.assertEqual(len(due), 2)
                inbox.disconnect()
                self.assertEqual([x.params[1] for x in inbox.take_due(True)], [strength, 110])
                self.assertIsNone(inbox.timeout(None, 0))


class VibrationCutoff(unittest.TestCase):
    gallop = "23 02 01 0b 02"
    machine = "27 04 01 31 14 06"

    def setUp(self):
        self.now = 0.
        self.q = AdjustableInbox(clock=lambda: self.now)

    def drain(self, replay=False):
        return [(c.side, c.mode) for c in self.q.take_due(replay)]

    def test_inclusive_final_zone_and_independent_return(self):
        self.q.on_output(report(self.gallop, self.machine))
        self.assertEqual(self.drain(), [(1, 2), (2, 2)])
        self.q.positions(230, 230)
        self.assertEqual(self.drain(), [])
        self.q.positions(231, 230)
        self.assertTrue(self.q.changed.is_set())
        self.assertEqual(self.drain(), [(1, 0)])
        self.q.positions(255, 255)
        self.assertEqual(self.drain(), [(2, 0)])
        for axis in (255, 230, 227, 231, 229):
            self.q.positions(axis, axis)
            self.q.on_output(report(self.gallop, self.machine))
            self.assertEqual(self.drain(), [])
        self.q.positions(227, 226)
        self.assertEqual(self.drain(), [(2, 2)])
        self.q.positions(226, 0)
        self.assertEqual(self.drain(), [(1, 2)])

    def test_every_end_zone_including_full_range(self):
        for kind in (0x23, 0x27):
            for end in range(1, 10):
                with self.subTest(kind=kind, end=end):
                    mask = 1 | (1 << end)
                    block = struct.pack("<BHBBB", kind, mask, 0x0b, 10, 6).hex()
                    q = AdjustableInbox(clock=lambda: 0.)
                    q.on_output(report(right=block, flags=4))
                    self.assertEqual([c.mode for c in q.take_due(False)], [2])
                    changes = []
                    for axis in range(256):
                        q.positions(0, axis)
                        changes.extend((axis, c.mode) for c in q.take_due(False))
                    outside = [i for i in range(256) if i * 10 // 256 > end]
                    self.assertEqual(changes, [(outside[0], 0)] if outside else [])

    def test_identical_preset_updates_end_without_restarting_motor(self):
        # All three blocks translate to the same mode, start, strength and rate.
        short = "23 82 00 0b 02"  # ends in zone 7
        full = "27 02 02 31 04 06"
        self.q.on_output(report(right=self.gallop, flags=4))
        self.assertEqual(self.drain(), [(2, 2)])
        self.q.on_output(report(right=short, flags=4))
        self.assertEqual(self.drain(), [])
        self.q.positions(0, 205)
        self.assertEqual(self.drain(), [(2, 0)])
        self.q.on_output(report(right=self.gallop, flags=4))
        self.assertEqual(self.drain(), [(2, 2)])
        self.q.positions(0, 255)
        self.assertEqual(self.drain(), [(2, 0)])
        self.q.on_output(report(right=full, flags=4))
        self.assertEqual(self.drain(), [(2, 2)])
        self.q.on_output(report(right=short, flags=4))
        self.assertEqual(self.drain(), [(2, 0)])

    def test_rate_change_keeps_crossing_and_restores_latest_preset(self):
        self.q.on_output(report(right=self.machine, flags=4))
        self.assertEqual(self.drain(), [(2, 2)])
        self.q.positions(0, 231)
        self.q.positions(0, 229)
        self.q.on_output(report(right="27 04 01 31 32 06", flags=4))
        self.assertEqual(self.drain(), [(2, 0)])
        self.q.positions(0, 226)
        self.assertEqual([(c.mode, c.params[3]) for c in self.q.take_due(False)], [(2, 50)])

    def test_arrival_at_full_travel_replay_and_cancellation(self):
        self.q = AdjustableInbox(clock=lambda: self.now, tuning=profile(r2_delay_ms=60))
        self.q.on_output(report(self.gallop, self.machine))
        self.assertEqual(self.drain(), [(1, 2)])
        self.q.positions(255, 255)
        self.assertEqual(self.drain(), [(1, 0)])
        self.now = .060
        self.assertEqual(self.drain(), [(2, 0)])
        self.q.disconnect()
        self.q.positions(255, 255)
        self.assertEqual(self.drain(replay=True), [(1, 0), (2, 0)])
        self.q.on_output(report("05", "06 0f 3f 80"))
        self.q.positions(0, 0)
        self.assertEqual(self.drain(), [])
        self.now = .120
        self.assertEqual(self.drain(), [(2, 2)])
        for axis in (255, 0):
            self.q.positions(axis, axis)
            self.assertEqual(self.drain(), [])


class TunedInbox(unittest.TestCase):
    aim = "21 ff 03 49 92 24 09"
    weapon = "25 0c 00 02"
    strong = "25 0c 00 06"

    def setUp(self):
        self.now = 0.
        self.q = AdjustableInbox(clock=lambda: self.now)

    def drain(self):
        return [(c.side, c.mode, *c.params[:3]) for c in self.q.take_due(False)]

    def start(self):
        self.q.on_output(report(self.aim, self.weapon))
        self.assertEqual(self.drain(), [(1, 1, 0, 96, 0), (2, 3, 41, 76, 1)])
        self.now = .2

    def test_withdraw_once_partial_repull_and_restore_latest(self):
        self.start()
        self.q.positions(250, 101)
        self.assertEqual(self.drain(), [])
        self.q.positions(250, 102)
        self.assertEqual(self.drain(), [(2, 0, 0, 0, 0)])
        self.q.on_output(report("05", "05"))
        self.now += .0002
        self.q.on_output(report(self.aim, self.strong))
        for axis in (255, 250, 246, 78, 73, 255, 104, 73):
            self.now += .2
            self.q.positions(250, axis)
            self.assertEqual(self.drain(), [])
        self.q.positions(250, 72)
        self.assertEqual(self.drain(), [(2, 3, 41, 76, 85)])
        self.q.positions(250, 53)
        self.assertEqual(self.drain(), [])
        self.assertIsNone(self.q.timeout(None, 0))

    def test_off_and_replaced_program_do_not_rearm(self):
        self.start()
        self.q.positions(0, 120)
        self.drain()
        self.q.on_output(report("11 00 0a", "05"))
        self.assertEqual(self.drain(), [(1, 1, 0, 255, 0)])
        self.now += .2
        self.assertEqual(self.drain(), [])
        self.q.positions(0, 50)
        self.assertEqual(self.drain(), [])
        self.q.on_output(report(right=self.weapon, flags=4))
        self.now += .2
        self.drain()
        self.q.positions(0, 150)
        self.drain()
        self.q.on_output(report(right="01 00 6e", flags=4))
        self.q.positions(0, 40)
        self.assertEqual(self.drain(), [(2, 1, 0, 110, 0)])
        self.assertIsNone(self.q.timeout(None, 0))

    def test_weapon_arriving_past_the_break_waits_for_return(self):
        self.q.on_output(report(right="05", flags=4))
        self.assertEqual(self.drain(), [(2, 0, 0, 0, 0)])
        self.q.positions(0, 102)
        self.q.on_output(report(right=self.weapon, flags=4))
        self.assertEqual(self.drain(), [])  # Already Normal, don't pulse it again.
        self.q.on_output(report(right=self.strong, flags=4))
        for axis in (255, 250, 246, 73, 255, 73):
            self.q.positions(0, axis)
            self.now += .12
            self.assertEqual(self.drain(), [])
        self.q.positions(0, 72)
        self.assertEqual(self.drain(), [(2, 3, 41, 76, 85)])

    def test_late_weapon_clears_previous_effect_and_honors_opt_out(self):
        for enabled in (True, False):
            config = profile(**{"25": {"release_after_break": enabled}})
            self.q = AdjustableInbox(clock=lambda: self.now, tuning=config)
            self.q.on_output(report(left=self.aim, flags=8))
            self.assertEqual(self.drain(), [(1, 1, 0, 96, 0)])
            self.q.positions(255, 0)
            self.q.on_output(report(left=self.weapon, flags=8))
            self.assertEqual(self.drain(), [(1, 0, 0, 0, 0)] if enabled else [(1, 3, 41, 76, 1)])
            self.q.positions(72, 0)
            self.assertEqual(self.drain(), [(1, 3, 41, 76, 1)] if enabled else [])

    def test_equivalent_bow_replaces_withdrawn_weapon_immediately(self):
        self.q.on_output(report(right="25 24 00 01", flags=4))
        self.assertEqual(self.drain(), [(2, 3, 56, 166, 77)])
        self.q.positions(0, 255)
        self.assertEqual(self.drain(), [(2, 0, 0, 0, 0)])
        self.q.on_output(report(right="22 24 00 01", flags=4))
        self.assertEqual(self.drain(), [(2, 3, 56, 166, 77)])
        self.q.positions(0, 0)
        self.assertEqual(self.drain(), [])

    def test_second_pull_uses_strength_received_before_the_break(self):
        self.start()
        self.q.positions(0, 30)
        self.q.on_output(report(right=self.strong, flags=4))
        for self.now, position, mode in ((.22, 255, 0), (.26, 0, 3), (.29, 255, 0)):
            self.q.positions(0, position)
            self.assertEqual(self.drain(), [(2, mode, 41, 76, 85)] if mode else [(2, 0, 0, 0, 0)])
        self.now = .31
        self.assertEqual(self.drain(), [])
        self.q.positions(0, 0)
        self.assertEqual(self.drain(), [(2, 3, 41, 76, 85)])

    def test_completed_repull_before_writer_wakes_does_not_play_a_late_kick(self):
        self.start()
        self.q.positions(0, 255)
        self.assertEqual(self.drain(), [(2, 0, 0, 0, 0)])
        self.q.on_output(report(right=self.strong, flags=4))
        self.q.positions(0, 0)
        self.q.positions(0, 128)
        self.assertEqual(self.drain(), [])
        self.q.positions(0, 72)
        self.assertEqual(self.drain(), [(2, 3, 41, 76, 85)])

    def test_due_strength_cannot_replay_a_break_crossed_in_the_same_read(self):
        self.start()
        self.q.on_output(report(right=self.strong, flags=4))
        self.now = .301
        self.q.positions(0, 104)
        self.q.positions(0, 96)
        self.assertEqual(self.drain(), [(2, 0, 0, 0, 0)])
        self.q.positions(0, 72)
        self.assertEqual(self.drain(), [(2, 3, 41, 76, 85)])

    def test_strength_churn_inside_band_after_early_restore(self):
        self.start()
        self.q.positions(0, 150)
        self.assertEqual(self.drain(), [(2, 0, 0, 0, 0)])
        self.q.positions(0, 69)
        self.assertEqual(self.drain(), [(2, 3, 41, 76, 1)])
        for position, block in ((60, self.strong), (74, self.weapon)):
            self.q.positions(0, position)
            self.q.on_output(report(right="05", flags=4))
            self.now += .0003
            self.q.on_output(report(right=block, flags=4))
            self.now += .2
            self.assertEqual(self.drain(), [])
        self.q.positions(0, 0)
        self.assertEqual(self.drain(), [])

    def test_return_rearms_with_latest_strength_immediately(self):
        for position in (71, 0):
            with self.subTest(position=position):
                self.setUp()
                self.start()
                self.q.positions(0, 30)
                self.q.on_output(report(right="25 0c 00 04", flags=4))
                self.now = .21
                self.q.positions(0, 130)
                self.assertEqual(self.drain(), [(2, 0, 0, 0, 0)])
                self.now = .22
                self.q.on_output(report(right=self.strong, flags=4))
                self.now = .25
                self.q.positions(0, position)
                self.assertEqual(self.drain(), [(2, 3, 41, 76, 85)])
                self.assertIsNone(self.q.timeout(None, 0))
                self.q.positions(0, 0)
                self.assertEqual(self.drain(), [])

    def test_return_before_writer_wakes_replaces_queued_strength(self):
        self.start()
        self.q.on_output(report(right="25 0c 00 04", flags=4))
        self.q.positions(0, 130)
        self.q.on_output(report(right=self.strong, flags=4))
        self.q.positions(0, 0)
        self.assertEqual(self.drain(), [(2, 3, 41, 76, 85)])
        self.assertIsNone(self.q.timeout(None, 0))

    def test_in_flight_stop_supersedes_a_rearm_before_the_writer_wakes(self):
        for stop in ("00", "05"):
            with self.subTest(stop=stop):
                self.setUp()
                self.start()
                self.q.positions(0, 130)
                self.assertEqual(self.drain(), [(2, 0, 0, 0, 0)])
                self.q.on_output(report(right=self.strong, flags=4))
                self.now = .210
                self.q.positions(0, 0)
                # The proxy already received Stop when the axis returned.
                self.q.on_output(report(right=stop, flags=4), .2099)
                self.now = .211
                self.assertEqual(self.drain(), [])  # Still in Normal.
                self.assertIsNone(self.q.timeout(None, 0))

    def test_in_flight_stop_after_partial_return_cancels_only_local_strength(self):
        for stop in ("00", "05"):
            with self.subTest(stop=stop):
                self.setUp()
                self.q.on_output(report(self.weapon, self.weapon))
                self.drain()
                self.q.positions(130, 130)
                self.drain()
                # Both motors have already rearmed, but the game can still
                # change the strength before the filter resets at 53.
                self.q.positions(70, 70)
                self.assertEqual(self.drain(), [(1, 3, 41, 76, 1), (2, 3, 41, 76, 1)])
                self.now = .200
                self.q.on_output(report(self.strong, self.strong))
                self.assertEqual(self.drain(), [])
                self.now = .210
                self.q.positions(53, 53)
                self.q.on_output(report(right=stop, flags=4), .2099)
                self.now = .211
                self.assertCountEqual(self.drain(), [(1, 3, 41, 76, 85), (2, 0, 0, 0, 0)])
                self.assertIsNone(self.q.timeout(None, 0))

    def test_delayed_weapon_uses_current_travel_and_rearms_immediately(self):
        self.q = AdjustableInbox(clock=lambda: self.now, tuning=profile(l2_delay_ms=60, r2_delay_ms=100))
        self.q.on_output(report(self.weapon, self.weapon))
        self.now = .060
        self.assertEqual(self.drain(), [(1, 3, 41, 76, 1)])
        self.now = .075
        self.q.positions(130, 130)
        self.assertEqual(self.drain(), [(1, 0, 0, 0, 0)])
        self.now = .100
        self.assertEqual(self.drain(), [(2, 0, 0, 0, 0)])
        self.q.positions(72, 72)
        self.assertEqual(self.drain(), [(1, 3, 41, 76, 1), (2, 3, 41, 76, 1)])
        self.assertIsNone(self.q.timeout(None, 0))

    def test_return_cannot_overtake_a_delayed_strength_change(self):
        self.q = AdjustableInbox(clock=lambda: self.now, tuning=profile(r2_delay_ms=100))
        self.q.on_output(report(right=self.weapon, flags=4))
        self.now = .200
        self.assertEqual(self.drain(), [(2, 3, 41, 76, 1)])
        self.q.on_output(report(right="25 0c 00 04", flags=4))
        self.now = .210
        self.q.positions(0, 130)
        self.assertEqual(self.drain(), [(2, 0, 0, 0, 0)])
        self.now = .220
        self.q.on_output(report(right=self.strong, flags=4))
        self.now = .250
        self.q.positions(0, 71)
        self.assertEqual(self.drain(), [(2, 3, 41, 76, 1)])
        self.assertAlmostEqual(self.q.timeout(None, 0), .050)
        self.now = .301
        self.assertEqual(self.drain(), [(2, 3, 41, 76, 85)])
        self.assertIsNone(self.q.timeout(None, 0))

    def test_return_past_reset_during_refresh_of_deferred_strength(self):
        self.start()
        self.q.positions(0, 130)
        self.assertEqual(self.drain(), [(2, 0, 0, 0, 0)])
        self.q.on_output(report(right=self.strong, flags=4))
        self.q.on_output(report(right="05", flags=4))
        self.q.positions(0, 53)
        self.assertEqual(self.drain(), [])
        self.now += .0002
        self.q.on_output(report(right=self.strong, flags=4))
        self.assertEqual(self.drain(), [(2, 3, 41, 76, 85)])
        self.assertIsNone(self.q.timeout(None, 0))

    def test_return_during_refresh_waits_for_the_latest_strength(self):
        self.start()
        self.q.positions(0, 150)
        self.assertEqual(self.drain(), [(2, 0, 0, 0, 0)])
        self.q.on_output(report(right="05", flags=4))
        self.q.positions(0, 72)
        self.assertEqual(self.drain(), [])
        self.now += .0002
        self.q.on_output(report(right=self.strong, flags=4))
        # A writer computing its timeout now would otherwise sleep forever.
        self.assertTrue(self.q.changed.is_set())
        self.assertEqual(self.drain(), [(2, 3, 41, 76, 85)])
        self.q.positions(0, 53)
        self.assertEqual(self.drain(), [])

    def test_adjusted_geometry_and_release_on_both_sides(self):
        for block, end in (("02 10 40 80", 64), ("12 10 40 05", 64),
                           ("22 22 00 39", 128), ("25 24 00 01", 128)):
            with self.subTest(block=block):
                config = profile(**{block[:2]: dict(release_after_break=True, end_offset=7,
                                                      rearm_gap=10, release_margin=12)})
                self.q = AdjustableInbox(clock=lambda: self.now, tuning=config)
                self.q.on_output(report(block, block))
                self.now += .2
                self.drain()
                self.q.positions(end + 19, end + 18)
                self.assertEqual(self.drain(), [(1, 0, 0, 0, 0)])
                self.q.positions(end - 2, end + 19)
                self.assertEqual(self.drain(), [(2, 0, 0, 0, 0)])
                self.q.positions(end - 3, 0)
                self.assertEqual(sorted(x[:2] for x in self.drain()), [(1, 3), (2, 3)])
                self.q.positions(0, 0)

    def test_reconnect_clears_the_previous_hold(self):
        self.start()
        self.q.positions(0, 255)
        self.assertEqual(self.drain(), [(2, 0, 0, 0, 0)])
        self.q.disconnect()
        self.assertEqual([x.mode for x in self.q.take_due(True)], [1, 3])
        self.q.positions(0, 255)
        self.assertEqual(self.drain(), [(2, 0, 0, 0, 0)])

    def test_writer_gets_held_position_before_replaying_on_reconnect(self):
        link = relay.PadLink(want_motion=False)
        writer = LegacyFeedback(link, self.q)
        source = LegacyInput(link, SimpleNamespace(), writer)
        self.q.on_output(report(right=self.weapon, flags=4))
        writer.step()
        writer.connected(False)
        reader, ctrl = Mock(axes={}), Mock(path="fake")
        reader.axis.return_value = 1.
        link._open_reader = lambda: (reader, "fake", None)
        link._open_ctrl = lambda: (ctrl, None)
        # A writer waiting for pad.lock can run just after open returns,
        # before the rest of poll processes the handle change.
        link._log = lambda _: writer.step()
        source.poll()
        writer.step()
        self.assertEqual(source.state.r2, 255)
        self.assertEqual([call.args[0][7] for call in ctrl.send.call_args_list], [0])
        self.q.positions(0, 72)
        writer.step()
        self.assertEqual([call.args[0][7] for call in ctrl.send.call_args_list], [0, 3])

    def test_refresh_uses_usb_receipt_times_across_a_batched_read(self):
        self.start()
        self.now = .5
        for stamp, value in ((.21, "05"), (.2102, self.weapon)):
            self.q.on_output(report(right=value, flags=4), stamp)
        self.assertFalse(self.drain())
        for stamp, value in ((.25, "05"), (.26, self.weapon)):
            self.q.on_output(report(right=value, flags=4), stamp)
        self.assertEqual(self.drain(), [(2, 0, 0, 0, 0), (2, 3, 41, 76, 1)])


class HeldWeapon(unittest.TestCase):
    aim = "21 ff 03 49 92 24 09"
    weapon = "25 0c 00 02"
    strong = "25 0c 00 06"

    def setUp(self):
        self.now = 0.
        # Exercise only strength filtering, independently of physical withdrawal.
        self.q = AdjustableInbox(clock=lambda: self.now, tuning=profile(**{"25": {"release_after_break": False}}))
        self.q.on_output(report(self.aim, self.weapon))
        self.now = .2
        self.assertEqual(self.drain(), [(1, 1, 0), (2, 3, 1)])
        self.q.positions(255, 255)

    def drain(self):
        return [(c.side, c.mode, c.params[2]) for c in self.q.take_due(False)]

    def pair(self, left, right, gap=.0002):
        self.q.on_output(report("05", "05"))
        self.assertEqual(self.drain(), [])
        self.now += gap
        self.q.on_output(report(left, right))

    def test_both_refreshes_removed_even_if_writer_wakes_between_reports(self):
        self.pair(self.aim, self.weapon)
        self.assertEqual(self.drain(), [])
        self.assertIsNone(self.q.timeout(None, 0))
        self.q.positions(255, 0)
        self.assertEqual(self.drain(), [])
        self.assertEqual((self.q.refreshes, self.q.deferrals, self.q.rearms), (2, 0, 0))

    def test_real_left_off_and_latest_strength_applied_once_at_reset(self):
        self.pair("05", self.strong)
        self.assertEqual(self.drain(), [(1, 0, 0)])
        self.q.on_output(report(right="25 0c 00 04", flags=4))
        self.q.on_output(report(right=self.strong, flags=4))
        self.now = .6
        self.q.positions(0, 74)
        self.q.positions(0, 54)
        self.assertEqual(self.drain(), [])
        self.q.positions(0, 53)
        self.assertTrue(self.q.changed.is_set())
        self.assertEqual(self.drain(), [(2, 3, 85)])
        self.q.positions(0, 0)
        self.assertEqual(self.drain(), [])
        self.assertIsNone(self.q.timeout(None, 0))

    def test_local_strength_waits_for_tentative_off_and_survives_matching_refresh(self):
        self.q.on_output(report(right=self.strong, flags=4))
        self.q.positions(255, 53)
        self.q.on_output(report(right="05", flags=4))
        self.assertEqual(self.drain(), [])
        self.assertAlmostEqual(self.q.timeout(None, 0), .001)
        self.now += .0002
        self.q.on_output(report(right=self.strong, flags=4))
        self.assertTrue(self.q.changed.is_set())
        self.assertEqual(self.drain(), [(2, 3, 85)])
        self.assertIsNone(self.q.timeout(None, 0))

    def test_strength_can_revert_and_true_off_cancels_pending_strength(self):
        self.q.on_output(report(right=self.strong, flags=4))
        self.q.on_output(report(right=self.weapon, flags=4))
        self.q.positions(0, 0)
        self.assertEqual(self.drain(), [])
        self.q.positions(0, 200)
        self.q.on_output(report(right=self.strong, flags=4))
        self.q.on_output(report("05", "05"))
        self.assertAlmostEqual(self.q.timeout(None, 0), .001)
        self.q.positions(0, 0)
        self.assertEqual(self.drain(), [])
        self.now = .2011
        self.assertEqual(self.drain(), [(1, 0, 0), (2, 0, 0)])
        self.assertIsNone(self.q.timeout(None, 0))

    def test_slow_refresh_keeps_its_edges(self):
        self.pair(self.aim, self.weapon, .002)
        self.assertEqual(self.drain(), [(1, 0, 0), (2, 0, 0), (1, 1, 0), (2, 3, 1)])

    def test_exact_refresh_at_partial_travel_or_just_before_repull(self):
        for position in (74, 58, 36, 14, 0):
            with self.subTest(position=position):
                self.q.positions(255, position)
                self.pair(self.aim, self.weapon, .00046)
                self.assertEqual(self.drain(), [])
                if position < 53:
                    self.q.positions(255, 255)
                self.now += .2
                self.assertEqual(self.drain(), [])
                self.assertIsNone(self.q.timeout(None, 0))

    def test_strength_can_revert_during_partial_release_after_break(self):
        self.q.positions(255, 60)
        self.pair(self.aim, self.strong)
        self.now += .2
        self.assertEqual(self.drain(), [])
        self.q.positions(255, 74)
        self.pair(self.aim, self.weapon)
        self.q.positions(255, 53)
        self.now += .2
        self.assertEqual(self.drain(), [])
        self.assertEqual((self.q.deferrals, self.q.rearms), (1, 0))

    def test_partial_release_keeps_aim_change_and_waits_for_reset_on_weapon(self):
        self.q.positions(255, 68)
        self.pair("21 ff 03 db b6 6d 1b", self.strong)
        self.assertEqual(self.drain(), [(1, 0, 0), (1, 1, 0)])
        self.now += .2
        self.q.positions(255, 54)
        self.assertEqual(self.drain(), [])
        self.q.positions(255, 53)
        self.assertEqual(self.drain(), [(2, 3, 85)])
        self.assertIsNone(self.q.timeout(None, 0))

    def test_strength_change_before_break_and_standalone_feedback_are_preserved(self):
        self.q.positions(255, 0)
        self.q.positions(255, 74)
        self.pair(self.aim, self.strong)
        self.now += .2
        self.assertEqual(self.drain(), [(2, 0, 0), (2, 3, 85)])
        self.q.on_output(report(right="00", flags=4))
        self.assertEqual(self.drain(), [(2, 0, 0)])
        self.q.on_output(report(left="05", flags=8))
        self.assertEqual(self.drain(), [(1, 0, 0)])
        self.q.on_output(report(left=self.aim, flags=8))
        self.assertEqual(self.drain(), [(1, 1, 0)])

    def test_new_zones_or_effects_and_disabled_blocks(self):
        self.q.on_output(report(right=self.strong, flags=4))
        self.q.on_output(report(right="05", flags=8, left=self.aim))
        self.pair("21 ff 03 db b6 6d 1b", "25 24 00 06")
        self.q.positions(0, 0)
        self.now = .4
        self.assertEqual(self.drain(), [(1, 0, 0), (2, 0, 0), (1, 1, 0), (2, 3, 154)])
        self.q.positions(0, 255)
        self.q.on_output(report(right="25 24 00 02", flags=4))
        self.q.on_output(report(right="00", flags=4))
        self.q.positions(0, 0)
        self.now = .6
        self.assertEqual(self.drain(), [(2, 0, 0)])

    def test_reconnect_keeps_latest_request_or_tentative_off(self):
        self.pair(self.aim, self.strong)
        self.q.disconnect()
        self.assertEqual(self.q.take_due(True)[1].params[2], 85)
        self.q.positions(255, 255)
        self.q.on_output(report("05", "05"))
        self.q.disconnect()
        self.assertEqual([x.mode for x in self.q.take_due(True)], [0, 0])
        self.assertIsNone(self.q.timeout(None, 0))

    def test_controller_starts_and_reconnects_with_trigger_already_held(self):
        link = relay.PadLink(want_ctrl=False)
        reader = Mock(axes={})
        reader.axis.return_value = 1.
        link.reader = reader
        link._open_reader = lambda: (reader, "fake", None)
        output = Mock(inbox=self.q)
        self.q.positions(0, 0)
        source = LegacyInput(link, SimpleNamespace(), output)
        self.pair(self.aim, self.strong)
        self.now += .2
        self.assertEqual(self.drain(), [])
        link.reader = None
        self.q.disconnect()
        source.poll()
        output.connected.assert_called_once_with(True)
        self.assertEqual([cmd.mode for cmd in self.q.take_due(True)], [1, 3])
        self.pair(self.aim, self.weapon)
        self.now += .2
        self.assertEqual(self.drain(), [])
        self.q.positions(0, 0)
        self.assertEqual(self.drain(), [(2, 3, 1)])
        self.assertEqual(self.q.refreshes, 4)

    def test_each_frame_seen_even_if_repull_in_same_read(self):
        link = relay.PadLink()
        link.reader = Mock()
        link.reader.fileno.return_value = 19
        def batch(on_frame):
            for value in (0., 1.):
                link.reader.axis.return_value = value
                on_frame(link.reader)
            return True
        link.reader.read.side_effect = batch
        with patch.object(relay, "build_state"):
            source = LegacyInput(link, SimpleNamespace(), LegacyFeedback(link, self.q))
            self.q.positions(255, 255)
            self.pair(self.aim, self.strong)
            source.read([19])
        self.assertEqual(self.drain(), [(2, 3, 85)])

    def test_left_weapon_and_other_zone_thresholds(self):
        self.q.positions(0, 0)
        self.q.on_output(report("25 30 00 02", self.aim))
        self.now = .4
        self.drain()
        self.q.positions(175, 0)
        self.pair("25 30 00 06", self.aim)
        self.q.positions(115, 0)
        self.assertEqual(self.drain(), [])
        self.q.positions(102, 0)
        self.assertEqual(self.drain(), [(1, 3, 85)])


class Endpoint(unittest.TestCase):
    def setUp(self):
        self.now = 0.
        self.queue = AdjustableInbox(clock=lambda: self.now)
        self.pad = ds5_usbip.DualSense(on_output=self.queue.on_output)

    def ready(self, now):
        self.now = now
        return [(c.side, c.mode, *c.params) for c in self.queue.take_due(False) if isinstance(c, Trigger)]

    def test_every_program_change_is_due_immediately_on_both_sides(self):
        # Start at rest so every change of preset should make it to the
        # writer. Exercise both USB delivery paths and both directions.
        def expected(side, key):
            return (side, *bytes(ACTIVE[key]).ljust(6, b"\0"))

        for a in ACTIVE:
            for b in ACTIVE:
                with self.subTest(a=a, b=b):
                    self.now = 0.
                    self.queue = AdjustableInbox(clock=lambda: self.now)
                    pad = ds5_usbip.DualSense(on_output=self.queue.on_output)
                    pad.transfer_out(3, report(a, b))
                    self.assertEqual(self.ready(0.), [expected(1, a), expected(2, b)])
                    self.now = .025
                    swap = report(b, a)
                    pad.control(struct.pack("<BBHHH", 0x21, 9, 0x202, 3, len(swap)), swap)
                    pad.transfer_out(3, swap)
                    pad.transfer_out(3, report("05", "05", flags=0))
                    changed = ACTIVE[a] != ACTIVE[b]
                    self.assertEqual(self.ready(.025), [expected(1, b), expected(2, a)] if changed else [])
                    pad.transfer_out(3, report("05", "05"))
                    # Packed Weapon and companion Feedback may wait 1 ms for a refresh.
                    self.assertCountEqual(self.ready(.025 + .001),
                                          [(1, 0, 0, 0, 0, 0, 0), (2, 0, 0, 0, 0, 0, 0)])
                    self.assertIsNone(self.queue.timeout(None, 0))
                    self.assertEqual(self.queue.dropped_edges, 0)

    def test_both_usb_paths_preserve_report_order_before_writer_wakes(self):
        self.pad.transfer_out(3, report("05", "05"))
        self.now = .0002
        data = report("21 ff 03 49 92 24 09", "25 0c 00 02", 0x8d, 63)
        self.pad.control(struct.pack("<BBHHH", 0x21, 9, 0x202, 3, len(data)), data)
        self.pad.transfer_out(3, data)
        self.assertEqual(self.ready(.0002), [
            (1, 0, 0, 0, 0, 0, 0), (2, 0, 0, 0, 0, 0, 0),
            (1, 1, 0, 96, 0, 0, 0), (2, 3, 41, 76, 1, 0, 0)])
        self.assertIsNone(self.queue.timeout(None, 0))

    def test_short_resistance_pulse_with_default_settings(self):
        for queue, immediate in ((Inbox, [1]), (AdjustableInbox, [1, 2])):
            with self.subTest(queue=queue):
                self.now = 0.
                self.queue = queue(clock=lambda: self.now)
                self.queue.on_output(report("01 00 6e", "01 00 6e"))
                self.assertEqual([c[:2] for c in self.ready(0.)], [(s, 1) for s in immediate])
                self.now = .060
                self.queue.on_output(report("05", "05"))
                self.assertEqual([c[:2] for c in self.ready(.060)], [(s, 0) for s in immediate])
                if queue is Inbox:
                    self.assertFalse(self.ready(.099))
                    self.assertEqual([c[:2] for c in self.ready(.100)], [(2, 1)])
                    self.assertEqual([c[:2] for c in self.ready(.160)], [(2, 0)])
                self.assertIsNone(self.queue.timeout(None, 0))

    def test_independent_delays_preserve_short_changes_from_usb_receipt(self):
        for left, right in ((0, 100), (100, 0), (11, 72), (80, 80)):
            with self.subTest(left=left, right=right):
                settings = profile(l2_delay_ms=left, r2_delay_ms=right)
                self.now = 1.005  # The first 5 ms were spent in the socket.
                self.queue = AdjustableInbox(clock=lambda: self.now, tuning=settings)
                events = []
                for stamp, value, mode in ((1., "01 00 6e", 1), (1.002, "06 0f 3f 80", 2), (1.004, "05", 0)):
                    self.queue.on_output(report(value, value), stamp)
                    for side, delay in enumerate((left, right), 1):
                        events.append((stamp + delay / 1000, side, mode))
                pending = sorted(events)
                for now in sorted({max(self.now, due) for due, _, _ in pending}):
                    self.assertAlmostEqual(self.queue.timeout(None, 0), now - self.now)
                    expected = [(s, m) for due, s, m in pending if due <= now]
                    self.assertEqual([c[:2] for c in self.ready(now)], expected)
                    pending = [event for event in pending if event[0] > now]
                self.assertIsNone(self.queue.timeout(None, 0))

    def test_both_trigger_delays_fit_one_change_per_ms_per_side(self):
        self.queue = AdjustableInbox(clock=lambda: self.now, tuning=profile(l2_delay_ms=100, r2_delay_ms=100))
        for ms in range(101):
            self.now = ms / 1000
            block = "01 00 6e" if ms % 2 == 0 else "05"
            self.queue.on_output(report(block, block))
        self.assertEqual(self.queue.dropped_edges, 0)
        self.assertEqual([c[:2] for c in self.ready(.200)],
                         [(s, 1 - ms % 2) for ms in range(101) for s in (1, 2)])

    def test_ignored_blocks_and_explicit_stop(self):
        for bad in (b"", report("01", "01", length=32), report(length=64) + b"x",
                    b"\x31" + report()[1:], report("01", "01", flags=0x40)):
            self.pad.transfer_out(3, bad)
        self.assertFalse(self.ready(.2))
        self.pad.transfer_out(3, report("01 00 6e", "05", 8, 33))
        self.pad.transfer_out(3, report("99", "05", 8, 64))
        self.assertEqual(self.ready(.4), [(1, 1, 0, 110, 0, 0, 0)])
        self.assertEqual([x.type for x in self.queue.take_unmapped()], [0x99])
        self.assertEqual(self.queue.take_due(True)[0].mode, 1)
        self.pad.transfer_out(3, report("00", "01", 8))
        self.assertEqual(self.ready(.6), [(1, 0, 0, 0, 0, 0, 0)])

    def test_strength_change_is_a_new_edge_only_for_adjustable(self):
        for queue, count in ((Inbox, 1), (AdjustableInbox, 2)):
            self.now = 0.
            self.queue = queue(clock=lambda: self.now)
            for block in ("25 0c 00 02", "25 0c 00 06", "25 0c 00 06"):
                self.queue.on_output(report(right=block, flags=4))
            self.assertEqual(len(self.ready(.1)), count)
            self.assertEqual(self.queue.dropped_edges, 0)

    def test_writer_previews_and_reconnect_replays_only_final_presets(self):
        link = relay.PadLink()
        link.ctrl = Mock()
        writer = LegacyFeedback(link, self.queue)
        self.pad.transfer_out(3, report("21 ff 03 49 92 24 09", "25 0c 00 02"))
        writer.step()
        left, right = link.ctrl.send.call_args_list
        self.assertEqual(list(left.args[0][3:13]), [81, 10, 0, 1, 1, 0, 96, 0, 0, 0])
        self.assertEqual(list(right.args[0][3:13]), [81, 10, 0, 2, 3, 41, 76, 1, 0, 0])
        self.pad.transfer_out(3, report(right="05", flags=4))
        self.pad.transfer_out(3, report(right="25 0c 00 06", flags=4))
        link.generation += 1
        link.ctrl = Mock()
        writer.step()
        self.now = .3
        writer.step()
        calls = link.ctrl.send.call_args_list
        self.assertEqual([list(c.args[0][3:13]) for c in calls],
                         [[81, 10, 0, 1, 1, 0, 96, 0, 0, 0], [81, 10, 0, 2, 3, 41, 76, 85, 0, 0]])
        self.assertTrue(all(c.kwargs["wait"] == 0 for c in calls))


if __name__ == "__main__":
    unittest.main()
