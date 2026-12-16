#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Full-slot Save checks shared by the GPA6 drivers, using synthetic controllers."""
from collections import deque
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import gpa6
from flydigi.codecs.gpa6 import blocks, feedback as effects, layout, profile
from flydigi.codecs.gpa6.lighting import LightingConfig
from flydigi.drivers import apex_profiles, feedback, vader5
from flydigi.mock.apex6 import FakeApex6, FakeVader5


def pro(sku=150):
    pad = FakeApex6(sku, versions=(25, 110, 10))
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


class DispatcherTests(unittest.TestCase):
    """Raw reports also exercised against both images by the local replay."""

    def test_idle_tasks_do_not_persist_apply_even_with_automatic_task_processing(self):
        for factory in (pro, FakeVader5):
            for action in ("idle", "switch", "save"):
                with self.subTest(pad=factory.__name__, action=action):
                    pad = factory()
                    p = gpa6.Protocol(pad)
                    initial = {ram: p.read_ram(ram) for ram in (1, 4, 5, 6)}
                    lighting = blocks.encode_lighting({"base": {"mode": 4, "config": {"brightness": 27, "speed": 36}}})
                    for ram, value in ((4, lighting), (5, profile.timing(initial[5], double_ms=341))):
                        p.write_ram(ram, value, expected=p.ram_info(ram))
                    p.set_global(32, b"\x2a")
                    p.configure_trigger(0, 1, effects.scene_params("machine-gun"))
                    changed = {ram: p.read_ram(ram) for ram in initial}
                    self.assertTrue(all(initial[n] != changed[n] for n in initial))
                    if action == "switch":
                        p.ask(0xa2, 11, b"\1")
                        self.assertEqual(p.slot(), 1)
                    elif action == "save":
                        p.save_slot(0)
                    pad.run_tasks()
                    pad.power_cycle()
                    self.assertEqual({ram: p.read_ram(ram) for ram in initial},
                                     initial if action == "idle" else changed)

    def test_incomplete_commit_consumes_staging_and_an_aborted_transfer_stays_aborted(self):
        for pad in (pro(), FakeVader5()):
            p = gpa6.Protocol(pad)
            initial = p.read_ram(5)
            data = profile.timing(initial, double_ms=341)
            sig = struct.pack("<HI", len(data), zlib.crc32(data))

            def a4(payload):
                return p.ask(0xa4, 10, payload, v21=True)

            for abort in (False, True):
                a4(b"\0\5" + sig)
                a4(b"\1\0\0\x10" + data[:16])
                if abort:
                    self.assertEqual(a4(b"\3"), b"\3" + bytes(9))
                else:
                    self.assertEqual(a4(b"\2" + sig), struct.pack("<4BHI", 2, 4, 5, 0, 16, zlib.crc32(data[:16])))
                self.assertEqual(a4(b"\2" + sig), b"\0\0\2" + bytes(7))
                self.assertEqual(p.read_ram(5), initial)

    def test_sparse_legacy_layers_refused_on_vader_without_mutation_or_successful_retry(self):
        for pad in (pro(), FakeVader5()):
            p = gpa6.Protocol(pad)
            initial = p.read_ram(5)
            data = initial[4:]
            # Insert an empty layer 2, leaving no layer 1.
            sparse = blocks.wrap_blob(data[:24] + b"\2" + data[25:40] + b"\2" + bytes(11) + data[40:])
            if isinstance(pad, FakeVader5):
                with self.assertRaisesRegex(gpa6.ProtocolError, "slot mismatch: 020405"):
                    p.write_ram(5, sparse, expected=p.ram_info(5))
                self.assertEqual(p.read_ram(5), initial)
                self.assertIsNone(pad.transfer)
                self.assertEqual(sum(cmd == 0xa4 and data[0] == 2 for cmd, data in pad.history), 1)
            else:
                p.write_ram(5, sparse, expected=p.ram_info(5))
                self.assertEqual(p.read_ram(5), sparse)

    def test_old_vader_left_stick_gyro_normalization_is_not_an_exact_write(self):
        p = gpa6.Protocol(FakeVader5())
        old = layout.parse(p.read_ram(5))
        record = next(ext for ext in old.extensions if ext.kind == 5)
        data = bytearray(old.data)
        data[record.start + 2 + 12] = 1  # left stick
        wanted = blocks.wrap_blob(data)
        with self.assertRaisesRegex(gpa6.ProtocolError, "RAM fingerprint changed"):
            p.write_ram(5, wanted, expected=p.ram_info(5))
        data[4] = 10
        data[record.start:record.stop] = bytes.fromhex("2112000100000000ffff000000000001000400ff")
        self.assertEqual(p.read_ram(5), blocks.wrap_blob(data))

    def test_trigger_override_and_linear_grip_refusal_on_vader(self):
        p = gpa6.Protocol(FakeVader5())
        initial = p.read_ram(6)
        p.mode(2, 3, b"\0\x40")
        active = p.read_ram(6)
        self.assertEqual(active[33:36], b"\3\0\x40")
        self.assertEqual(active[44:47], b"\3\0\x40")
        with self.assertRaises(gpa6.CommandRejected):
            p.mode(18, 2, b"\x40\0")
        p.ask(0xa2, 11, b"\1")
        self.assertEqual(p.read_ram(6), active)
        p.mode(2, 0)
        self.assertEqual(p.read_ram(6), initial)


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

    def test_staged_reads_require_an_exact_build_match(self):
        staged = ((150, 0x9086), (152, 0x9086), (153, 0x9086), (130, 0x7228))
        for sku, firmware in staged + ((150, 0x9068), (149, 0x9086), (152, 0x9041), (150, 0x9090)):
            with self.subTest(sku=sku, firmware=firmware):
                if sku == 130:
                    pad, driver = FakeVader5(), vader5
                else:
                    pad = pro(sku) if (sku, firmware) in staged else FakeApex6(sku)
                    driver = apex_profiles
                    pad.main_firmware = firmware
                before = driver.read_config(pad, expected_uid=pad.uid)
                wanted = before.copy()
                lights = LightingConfig(pad.ram(4))
                lights.mode = 2
                wanted.lighting = lights.encode()
                pad.history = deque()
                result = driver.write_config(pad, wanted, save=True, expected_config=before,
                                              expected_slot=0, expected_uid=pad.uid,
                                              publish_recovery=lambda config: None)
                self.assertEqual(result.blocks(), wanted.blocks())
                history = list(pad.history)
                begin, commit = [i for i, (cmd, data) in enumerate(history) if cmd == 0xa4 and data[0] != 1]
                self.assertEqual(history[begin][1][:2], bytes((0, 4)))
                self.assertEqual(history[commit][1][0], 2)
                reads = [data for cmd, data in history[begin:commit] if cmd == 0xa3]
                if (sku, firmware) in staged:
                    self.assertEqual({data[1] for data in reads if data[0] == 0}, {1, 4, 5, 6})
                    self.assertEqual(reads[-4:], [bytes((1, ram)) for ram in (4, 6, 1, 5)])
                else:
                    self.assertFalse(reads)
                self.assertFalse([a for a, b in zip(history, history[1:]) if a == b])

    def test_concurrent_lighting_edit_during_staging_is_never_overwritten(self):
        for factory, driver in ((pro, apex_profiles), (FakeVader5, vader5)):
            for when in ("chunk", "after read"):
                with self.subTest(pad=factory.__name__, when=when):
                    pad = factory()
                    before = driver.read_config(pad, expected_uid=pad.uid)
                    wanted = before.copy()
                    lights = LightingConfig(before.lighting)
                    lights.mode = 4
                    wanted.lighting = lights.encode()
                    send = pad.send
                    pad.history = deque()
                    external = []

                    def race(report, **kwargs):
                        result = send(report, **kwargs)
                        # The last RAM 6 reply can leave the staged full
                        # comparison valid even though RAM 4 just changed.
                        after_read = (report[3] == 0xa3 and report[5:7] == b"\x01\x06"
                                      and pad.history[-2][1][:2] == b"\x00\x06")
                        chunk = report[3] == 0xa4 and report[5] == 1
                        if pad.transfer is not None and not external and (chunk if when == "chunk" else after_read):
                            external.append(change(pad, 4))
                        return result

                    with patch.object(pad, "send", race), self.assertRaises(gpa6.ReloadRequired):
                        driver.write_config(pad, wanted, save=True, expected_uid=pad.uid, expected_slot=0,
                                            expected_config=before, publish_recovery=lambda config: None)
                    self.assertEqual(external, [pad.ram(4)])
                    self.assertIsNone(pad.transfer)
                    self.assertEqual([data[0] for cmd, data in pad.history if cmd == 0xa4 and data[0] != 1], [0, 3])
                    self.assertFalse(any(cmd == 0xa7 for cmd, _ in pad.history))

    def test_narrow_apex_apply_rechecks_its_staged_block(self):
        pad = pro()
        send = pad.send
        external = []

        def race(report, **kwargs):
            result = send(report, **kwargs)
            if not external and report[3] == 0xa4 and report[5] == 1:
                external.append(change(pad, 4))
            return result

        def edit(data):
            lights = LightingConfig(data)
            lights.mode = 4
            return lights.encode()

        with patch.object(pad, "send", race), self.assertRaises(gpa6.ReloadRequired):
            apex_profiles.edit_ram(pad, 4, edit, expected_uid=pad.uid)
        self.assertEqual(external, [pad.ram(4)])
        self.assertIsNone(pad.transfer)
        self.assertFalse(any(cmd == 0xa4 and data[0] == 2 for cmd, data in pad.history))

    def test_narrow_apply_cannot_own_identical_external_bytes_before_commit(self):
        pad = pro()
        pad.history = deque()
        lights = LightingConfig(pad.ram(4))
        lights.mode = 2
        wanted = lights.encode()
        self.assertNotEqual(pad.ram(4), wanted)
        send = pad.send

        def shortcut(report, **kwargs):
            result = send(report, **kwargs)
            if report[3] == 0xa4 and report[5] == 1:
                pad.configs[0][4] = wanted
            return result

        with patch.object(pad, "send", shortcut), self.assertRaises(gpa6.ReloadRequired):
            apex_profiles.edit_ram(pad, 4, lambda _: wanted)
        self.assertEqual(pad.ram(4), wanted)
        self.assertIsNone(pad.transfer)
        self.assertEqual([data[0] for cmd, data in pad.history if cmd == 0xa4 and data[0] != 1], [0, 3])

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
