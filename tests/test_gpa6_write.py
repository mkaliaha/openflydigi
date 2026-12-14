#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Full-slot Save checks shared by the GPA6 drivers, using synthetic controllers."""
from collections import deque
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import gpa6
from flydigi.codecs.gpa6 import profile
from flydigi.codecs.gpa6.lighting import LightingConfig
from flydigi.drivers import apex_profiles, feedback, vader5
from flydigi.mock.apex6 import FakeApex6, FakeVader5


def pro():
    pad = FakeApex6(versions=(25, 110, 10))
    pad.main_firmware = 0x9086
    return pad


def change(pad, ram):
    if ram == 1:
        pad.global_data[5] += 1
    elif ram == 4:
        lights = LightingConfig(pad.ram(4))
        lights.mode = 2
        pad.configs[0][4] = lights.encode()
    elif ram == 5:
        pad.configs[0][5] = profile.timing(pad.ram(5), double_ms=277)
    else:
        pad.maps[0][24] -= 1
    return pad.ram(ram)


class SaveTests(unittest.TestCase):
    def assert_detected(self, pad, save, ram, *, after):
        # A concurrent edit can land after the journal's final verification.
        # Also cover a change after both of the wire-level A1 checks.
        original = gpa6.Protocol.save_slot
        initial = pad.ram(ram)
        pad.history = deque()
        external = []

        def race(protocol, *args, **kwargs):
            if not after:
                external.append(change(pad, ram))
            original(protocol, *args, **kwargs)
            if after:
                external.append(change(pad, ram))

        with patch.object(gpa6.Protocol, "save_slot", race), self.assertRaises(gpa6.ReloadRequired):
            save()
        self.assertEqual(len(external), 1)
        self.assertNotEqual(initial, external[0])
        self.assertEqual(pad.ram(ram), external[0])
        self.assertEqual(sum(cmd == 0xa7 for cmd, _ in pad.history), int(after))
        self.assertFalse(any(cmd in (0x53, 0xa0, 0xa2, 0xa4) for cmd, _ in pad.history))

    def test_external_edits_before_dispatch_and_after_ack(self):
        for factory, driver in ((pro, apex_profiles), (FakeApex6, apex_profiles), (FakeVader5, vader5)):
            for ram in (1, 4, 5, 6):
                for after in (False, True):
                    with self.subTest(pad=factory.__name__, ram=ram, after=after):
                        pad = factory()
                        baseline = driver.read_config(pad, expected_uid=pad.uid)
                        copies = []

                        def save():
                            return driver.write_config(pad, baseline, save=True, expected_uid=pad.uid,
                                                       expected_slot=0, expected_config=baseline,
                                                       publish_recovery=copies.append)

                        self.assert_detected(pad, save, ram, after=after)
                        self.assertEqual([x.blocks() for x in copies], [baseline.blocks()])

    def test_narrow_apex_edits_also_save_the_whole_slot(self):
        for domain, operation in (
                (4, lambda pad: apex_profiles.edit_ram(pad, 4, bytes, save=True)),
                (5, lambda pad: apex_profiles.edit_ram(pad, 5, bytes, save=True)),
                (6, lambda pad: feedback.edit(pad, lambda config: None, save=True))):
            for after in (False, True):
                with self.subTest(domain=domain, after=after):
                    pad = FakeApex6()
                    self.assert_detected(pad, lambda: operation(pad), 6 if domain == 4 else 4, after=after)

    def test_edit_cannot_adopt_an_unreviewed_domain_during_transform(self):
        for ram in (4, 5, 6):
            with self.subTest(ram=ram):
                pad = FakeApex6()

                def transform(data):
                    change(pad, 6 if ram == 4 else 4)
                    return data

                with self.assertRaises(gpa6.ReloadRequired):
                    if ram == 6:
                        feedback.edit(pad, transform, save=True)
                    else:
                        apex_profiles.edit_ram(pad, ram, transform, save=True)
                self.assertFalse(any(cmd in (0x53, 0xa0, 0xa2, 0xa4, 0xa7) for cmd, _ in pad.history))

    def test_unrelated_malformed_blocks_do_not_prevent_narrow_apply(self):
        for ram in (4, 5, 6):
            with self.subTest(ram=ram):
                pad = FakeApex6()
                if ram == 4:
                    pad.maps[0][0] = 0
                    lights = LightingConfig(pad.ram(4))
                    lights.mode = 2
                    apex_profiles.edit_ram(pad, 4, lambda _: lights.encode())
                    self.assertEqual(pad.ram(4), lights.encode())
                else:
                    pad.configs[0][4] = bytes(len(pad.ram(4)))
                    old = pad.ram(5)
                    if ram == 5:
                        apex_profiles.edit_ram(pad, 5, lambda data: profile.timing(data, double_ms=264))
                    else:
                        feedback.edit(pad, lambda config: config.set_vibration("grips", level=2))
                    self.assertNotEqual(pad.ram(5), old)
                reads = {data[1] for cmd, data in pad.history if cmd == 0xa3}
                self.assertEqual(reads, {5, 6} if ram == 6 else {ram})
                self.assertFalse(any(cmd == 0xa7 for cmd, _ in pad.history))

    def test_vader_write_requires_recovery_even_with_no_ram_steps(self):
        pad = FakeVader5()
        before = vader5.read_config(pad, expected_uid=pad.uid)
        with self.assertRaisesRegex(ValueError, "recovery"):
            vader5.write_config(pad, before, save=True, expected_uid=pad.uid, expected_slot=0,
                                expected_config=before, publish_recovery=None)
        self.assertFalse(any(cmd == 0xa7 for cmd, _ in pad.history))

    def test_apex_rechecks_all_domains_at_dispatch_before_any_mutation(self):
        for operation, ram in (("write_ram", 6), ("configure_trigger", 4)):
            with self.subTest(operation=operation):
                pad = pro()
                before = apex_profiles.read_config(pad)
                wanted = before.copy()
                if ram == 6:
                    lights = LightingConfig(pad.ram(4))
                    lights.mode = 2
                    wanted.lighting = lights.encode()
                else:
                    wanted.motors.set_trigger("left", 2, bytes((4, 5, 6)))
                self.assertNotEqual(wanted.blocks(), before.blocks())
                original = getattr(gpa6.Protocol, operation)
                seen = []

                def race(protocol, *args, **kwargs):
                    if not seen:
                        seen.append(change(pad, ram))
                    return original(protocol, *args, **kwargs)

                pad.history = deque()
                with patch.object(gpa6.Protocol, operation, race), self.assertRaises(gpa6.ReloadRequired):
                    apex_profiles.write_config(pad, wanted, save=True, expected_config=before)
                self.assertEqual([pad.ram(ram)], seen)
                self.assertFalse(any(cmd in (0x53, 0xa0, 0xa4, 0xa7) for cmd, _ in pad.history))

    def test_apex_full_guards_do_not_query_staged_ram_or_repeat_control_requests(self):
        for factory in (pro, FakeApex6):
            with self.subTest(pad=factory.__name__):
                pad = factory()
                before = apex_profiles.read_config(pad)
                wanted = before.copy()
                lights = LightingConfig(pad.ram(4))
                lights.mode = 2
                wanted.lighting = lights.encode()
                pad.history = deque()
                result = apex_profiles.write_config(pad, wanted, save=True, expected_config=before)
                self.assertEqual(result.blocks(), wanted.blocks())
                staged = False
                commits = []
                for command, data in pad.history:
                    if command == 0xa4:
                        if data[0] == 0:
                            staged = True
                            commits.append(data[1])
                        elif data[0] == 2:
                            staged = False
                    if staged:
                        self.assertNotEqual(command, 0xa3)
                self.assertEqual(commits, [4])
                self.assertFalse(staged)
                history = list(pad.history)
                self.assertFalse([a for a, b in zip(history, history[1:]) if a == b])

    def test_late_shortcut_during_build_query_cannot_authorize_save(self):
        for factory, driver in ((pro, apex_profiles), (FakeVader5, vader5)):
            for ram in (1, 5):
                with self.subTest(pad=factory.__name__, ram=ram):
                    pad = factory()
                    baseline = driver.read_config(pad, expected_uid=pad.uid)
                    pad.history = deque()
                    send = pad.send
                    seen = []

                    def race(report, **kwargs):
                        result = send(report, **kwargs)
                        # The last complete fingerprint sweep ends with
                        # globals and mapping. A1 must still guard both.
                        if (not seen and report[3] == 1
                                and list(pad.history)[-3:-1] == [(0xa3, bytes((1, 1))), (0xa3, bytes((1, 5)))]):
                            seen.append(change(pad, ram))
                        return result

                    with patch.object(pad, "send", race), self.assertRaises(gpa6.ReloadRequired):
                        driver.write_config(pad, baseline, save=True, expected_uid=pad.uid, expected_slot=0,
                                            expected_config=baseline, publish_recovery=lambda config: None)
                    self.assertEqual(seen, [pad.ram(ram)])
                    self.assertFalse(any(cmd == 0xa7 for cmd, _ in pad.history))

    def test_apex_staged_transfer_reuses_a1_for_late_global_edits_and_still_aborts(self):
        pad = pro()
        before = apex_profiles.read_config(pad)
        wanted = before.copy()
        lights = LightingConfig(pad.ram(4))
        lights.mode = 2
        wanted.lighting = lights.encode()
        send = pad.send
        other = []

        def change_during_transfer(report, **kwargs):
            result = send(report, **kwargs)
            if not other and report[3] == 0xa4 and report[5] == 1:
                other.append(change(pad, 1))
            return result

        pad.history = deque()
        with patch.object(pad, "send", change_during_transfer), self.assertRaises(gpa6.ReloadRequired):
            apex_profiles.write_config(pad, wanted, save=True, expected_config=before)
        self.assertEqual(other, [pad.ram(1)])
        self.assertEqual(pad.ram(4), before.lighting)
        self.assertIsNone(pad.transfer)
        commands = [(cmd, data[0]) for cmd, data in pad.history if cmd in (0xa4, 0xa7)]
        self.assertEqual([pair for pair in commands if pair != (0xa4, 1)], [(0xa4, 0), (0xa4, 3)])

    def test_global_checksum_is_only_assumed_on_qualified_builds(self):
        for factory, driver in ((pro, apex_profiles), (FakeVader5, vader5), (FakeApex6, apex_profiles)):
            with self.subTest(pad=factory.__name__):
                pad = factory()
                baseline = driver.read_config(pad, expected_uid=pad.uid)
                state = bytearray(pad.config_state())
                state[-1] ^= 0x80

                def save():
                    driver.write_config(pad, baseline, save=True, expected_uid=pad.uid, expected_slot=0,
                                        expected_config=baseline, publish_recovery=lambda config: None)

                with patch.object(pad, "config_state", return_value=bytes(state)):
                    if factory is FakeApex6:
                        save()
                    else:
                        with self.assertRaises(gpa6.ReloadRequired):
                            save()
                self.assertEqual(sum(cmd == 0xa7 for cmd, _ in pad.history), int(factory is FakeApex6))

    def test_failed_post_save_verification_never_reverses_applied_steps(self):
        for factory, driver in ((pro, apex_profiles), (FakeVader5, vader5)):
            with self.subTest(pad=factory.__name__):
                pad = factory()
                baseline = driver.read_config(pad, expected_uid=pad.uid)
                wanted = baseline.copy()
                lights = LightingConfig(pad.ram(4))
                lights.mode = 2
                wanted.lighting = lights.encode()
                pad.history = deque()
                original = gpa6.Protocol.save_slot

                def after_ack(protocol, *args, **kwargs):
                    original(protocol, *args, **kwargs)
                    pad.faults[0xa3] = deque(["packet_error"])

                with patch.object(gpa6.Protocol, "save_slot", after_ack), self.assertRaises(gpa6.ReloadRequired):
                    driver.write_config(pad, wanted, save=True, expected_uid=pad.uid, expected_slot=0,
                                        expected_config=baseline, publish_recovery=lambda config: None)
                self.assertEqual(pad.ram(4), wanted.lighting)
                self.assertEqual(sum(c == 0xa4 and p[0] == 2 for c, p in pad.history), 1)
                self.assertEqual(sum(c == 0xa7 for c, p in pad.history), 1)


if __name__ == "__main__":
    unittest.main()
