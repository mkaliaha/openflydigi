#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""The same active profile and manual switch contract on every GPA6 pad."""
from collections import deque
from dataclasses import replace
from pathlib import Path
import sys
from threading import Event
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import gpa6, identity
from flydigi.application.gpa6_draft import ProfileSession
from flydigi.application.gpa6_profiles import EditorWrite
from flydigi.application.settings import SettingChange, rebase_setting, reviewed_settings
from flydigi.codecs.gpa6.blocks import global_field
from flydigi.codecs.gpa6.lighting import LightingConfig
from flydigi.domain.devices import Availability, Observation, Operation, support
from flydigi.drivers import apex_profiles, vader5
from flydigi.mock.apex6 import build_pad


VARIANTS = (
    dict(code="k6", device_type=149, features=0x1f),
    dict(code="k6", device_type=150, firmware="9.0.8.6"),
    dict(code="f5", dialect="gpa6", firmware="7.2.2.8"),
    dict(code="k6", device_type=152, firmware="9.0.4.1"),
)


class Gpa6FamilyTests(unittest.TestCase):
    def prepare(self, spec):
        self.pad = build_pad("mock:pad0", 0, spec)
        self.driver = vader5 if spec["code"] == "f5" else apex_profiles
        self.uid = self.pad.uid
        self.pad.history = deque()
        self.copies = []
        self.before = self.driver.read_config(self.pad, expected_uid=self.uid)

    def switch(self, slot=1, publish=None):
        expected = self.before if self.driver is vader5 else self.before.freeze()
        return self.driver.switch_slot(self.pad, slot, expected_uid=self.uid, expected_config=expected,
                                       publish_recovery=publish or self.copies.append)

    def mutations(self):
        return [cmd for cmd, _ in self.pad.history if cmd not in (1, 4, 7, 0xa1, 0xa3)]

    def test_profile_session_rejects_foreign_or_misaddressed_replies(self):
        for spec in VARIANTS:
            with self.subTest(spec=spec):
                self.prepare(spec)
                session = ProfileSession()
                session.select(self.uid)
                source = self.before.freeze()
                self.assertEqual(session.received_slot(source.slot, source), source.slot)
                self.assertIsNone(session.received_slot(source.slot + 1, source))
                self.assertIsNone(session.received_slot(source.slot, b"legacy"))
                session.select("cc" * 16)
                self.assertIsNone(session.received_slot(source.slot, source))
                session.failed(dispatched=True)
                self.assertFalse(session.can_commit)

    def test_bound_editor_requires_complete_one_shot_guard_even_before_begin(self):
        for spec in VARIANTS:
            self.prepare(spec)
            family = vader5.Gpa6Vader5 if self.driver is vader5 else apex_profiles.Apex6
            driver = family(self.pad, self.uid)
            sent = Event()
            with self.subTest(spec=spec), self.pad.claim():
                port = driver.write_protocol(driver.snapshot(), check_cancelled=None, dispatched=sent)
                writer = port.writer
                blocks = self.before.freeze().blocks()
                self.pad.history.clear()
                with self.assertRaises(gpa6.ProtocolError):
                    writer.write_ram(4, blocks[4], expected=writer.ram_info(4))
                with self.assertRaises(gpa6.ProtocolError):
                    writer.save_slot(0)
                with self.assertRaises(gpa6.ProtocolError):
                    port.arm_step_guard({1: blocks[1]}, None)
                    writer.save_slot(0)
                self.assertFalse(sent.is_set())
                self.assertFalse(self.mutations())

                port.arm_step_guard(blocks, None)
                writer.save_slot(0)
                self.assertTrue(sent.is_set())
                with self.assertRaises(gpa6.ProtocolError):
                    writer.save_slot(0)
                self.assertEqual(self.mutations(), [0xa7])

    def test_bound_editor_cannot_skip_a_failed_fingerprint_check(self):
        for spec in VARIANTS:
            self.prepare(spec)
            family = vader5.Gpa6Vader5 if self.driver is vader5 else apex_profiles.Apex6
            driver = family(self.pad, self.uid)
            sent = Event()
            with self.subTest(spec=spec), self.pad.claim():
                port = driver.write_protocol(driver.snapshot(), check_cancelled=None, dispatched=sent)
                blocks = self.before.freeze().blocks()
                # A1 alone cannot detect an intervening change in lighting.
                blocks[4] = bytes([blocks[4][0] ^ 1]) + blocks[4][1:]
                port.arm_step_guard(blocks, None)
                for _ in range(2):
                    with self.assertRaises(gpa6.ReloadRequired):
                        port.writer.save_slot(0)
                self.assertFalse(sent.is_set())
                self.assertFalse(self.mutations())

    def test_all_zero_uid_is_not_a_valid_baseline_or_mutation_target(self):
        for spec in VARIANTS:
            self.prepare(spec)
            self.pad.uid = "00" * 16
            for operation in ("read", "status"):
                with self.subTest(spec=spec, operation=operation):
                    self.pad.history.clear()
                    with self.assertRaises(identity.WrongDevice):
                        if operation == "read":
                            self.driver.read_config(self.pad, expected_uid=self.pad.uid)
                        else:
                            family = vader5.Gpa6Vader5 if self.driver is vader5 else apex_profiles.Apex6
                            family(self.pad, self.pad.uid).status()
                    self.assertFalse(self.copies)
                    self.assertFalse(self.mutations())
            if self.driver is apex_profiles:
                # Direct calls without a discovery record must reject this too.
                # Even an earlier read with the same invalid UUID cannot
                # serve as identity evidence for a direct Save.
                self.before.source["uid"] = self.pad.uid
                for operation in ("snapshot", "save", "setting"):
                    with self.subTest(spec=spec, operation=operation):
                        self.pad.history.clear()
                        with self.assertRaises(identity.WrongDevice):
                            if operation == "snapshot":
                                apex_profiles.snapshot(self.pad)
                            elif operation == "save":
                                apex_profiles.write_config(self.pad, self.before, expected_uid=self.pad.uid,
                                                           expected_slot=0, expected_config=self.before,
                                                           publish_recovery=self.copies.append, save=True)
                            else:
                                apex_profiles.set_setting(self.pad, "sleep_time", 23,
                                                          publish_recovery=self.copies.append)
                        self.assertFalse(self.copies)
                        self.assertFalse(self.mutations())

    def external_setting_change(self):
        """A different client edits only RAM 1, on this pad and this slot."""
        expected = bytearray(self.pad.ram(1))
        field, region = global_field("quick_switch")
        expected[region.start] ^= 1
        with self.pad.claim():
            gpa6.Protocol(self.pad).set_global(field, expected[region])
        self.assertEqual(self.pad.ram(1), expected)
        self.assertEqual((self.pad.uid, self.pad.slot), (self.uid, self.before.cfg_id))
        self.pad.history.clear()  # Count only commands sent by the reviewed operation.

    def test_guard_lifetime_and_inactive_slot_checks_match_across_the_family(self):
        for spec in VARIANTS:
            for reason in ("inactive", "event", "callback"):
                with self.subTest(spec=spec, reason=reason):
                    self.prepare(spec)
                    retired, dispatched = Event(), Event()
                    state = self.pad.config_state

                    def publish(before):
                        self.copies.append(before)
                        if reason == "event":
                            retired.set()
                        elif reason == "inactive":
                            changed = bytearray(state())
                            changed[3] ^= 1  # slot 2, outside this transaction
                            self.pad.config_state = lambda: bytes(changed)

                    def check():
                        if reason == "callback" and self.copies:
                            raise gpa6.ProtocolError("selection cancelled")

                    with self.assertRaisesRegex(gpa6.ProtocolError, "changed|cancelled"):
                        self.driver.write_config(self.pad, self.before, expected_uid=self.uid,
                                                 expected_slot=0, expected_config=self.before,
                                                 publish_recovery=publish, save=True,
                                                 cancelled=retired, check_cancelled=check, dispatched=dispatched)
                    self.assertEqual(len(self.copies), 1)
                    self.assertFalse(dispatched.is_set())
                    self.assertEqual(self.mutations(), [])

    def test_snapshot_retries_only_missing_read_replies(self):
        for spec in VARIANTS:
            with self.subTest(spec=spec):
                self.prepare(spec)
                self.pad.faults[0xa1] = deque(["drop", "drop"])
                result = self.driver.read_config(self.pad, expected_uid=self.uid)
                self.assertTrue(result.freeze().same_baseline(self.before.freeze()))
                self.pad.faults[0xa1] = deque(["drop"] * 3)
                with self.assertRaises(gpa6.ReplyTimeout):
                    self.driver.read_config(self.pad, expected_uid=self.uid)
                self.assertEqual(self.mutations(), [])

    def test_live_review_retains_immutable_global_bytes(self):
        for spec in VARIANTS:
            with self.subTest(spec=spec):
                self.prepare(spec)
                before = self.before.freeze()
                original = self.pad.ram(1)
                captured = before.blocks()
                self.assertIn(1, captured.keys())
                self.assertIsInstance(captured[1], bytes)
                self.assertEqual(captured[1], original)
                self.external_setting_change()
                captured[1] = self.pad.ram(1)
                self.assertEqual(before.block(1), original)
                current = self.driver.read_config(self.pad, expected_uid=self.uid).freeze()
                self.assertEqual(current.block(1), self.pad.ram(1))
                self.assertFalse(before.same_baseline(current))

    def test_external_setting_invalidates_review_before_recovery_or_mutation(self):
        for spec in VARIANTS:
            for operation in ("profile save", "lighting save", "switch", "same slot"):
                with self.subTest(spec=spec, operation=operation):
                    self.prepare(spec)
                    pad_type = vader5.Gpa6Vader5 if self.driver is vader5 else apex_profiles.Apex6
                    pad = pad_type(self.pad, self.uid)
                    before = self.before.freeze()
                    edit = None
                    if operation == "profile save":
                        edit = EditorWrite(before, before, lighting=False, save=True)
                    elif operation == "lighting save":
                        lights = LightingConfig(before.block(4))
                        lights.mode = 2
                        edit = EditorWrite.for_lighting(before, lights.encode(), save=True)
                        self.assertNotEqual(edit.candidate.block(4), before.block(4))
                    self.external_setting_change()
                    with self.assertRaises(gpa6.ReloadRequired):
                        if edit is None:
                            pad.switch(1 if operation == "switch" else before.slot, expected_config=before,
                                       publish_recovery=self.copies.append)
                        else:
                            pad.write_editor(edit, publish_recovery=self.copies.append)
                    self.assertFalse(self.copies)
                    self.assertFalse(self.mutations())

    def test_passive_poll_rejects_replaced_peer_after_a1(self):
        state = gpa6.Protocol.config_state
        for spec in VARIANTS:
            with self.subTest(spec=spec):
                self.prepare(spec)
                pad_type = vader5.Gpa6Vader5 if self.driver is vader5 else apex_profiles.Apex6
                pad = pad_type(self.pad, self.uid)
                self.pad.history.clear()
                self.assertEqual(pad.status()[0], 0)

                def replace_peer(protocol):
                    result = state(protocol)
                    self.pad.uid = "ab" * 13 + "000000"
                    return result

                with patch.object(gpa6.Protocol, "config_state", replace_peer), self.assertRaises(identity.WrongDevice):
                    pad.status()
                self.assertEqual([cmd for cmd, _ in self.pad.history if cmd >= 0xa0], [0xa1, 0xa1])
                self.assertEqual(self.pad.history[-1][0], 4)
                self.assertFalse(self.mutations())

    def test_editor_authority_excludes_other_pages_and_other_devices(self):
        for spec in VARIANTS:
            with self.subTest(spec=spec):
                self.prepare(spec)
                base = self.before.freeze()
                for ram in base.blocks():
                    changed = tuple((key, data + b"x" if key == ram else data) for key, data in base.values)
                    with self.assertRaises(gpa6.ProtocolError):
                        EditorWrite(base, replace(base, values=changed), lighting=ram != 4, save=True)
                with self.assertRaises(gpa6.ProtocolError):
                    EditorWrite(base, replace(base, slot=2), lighting=True, save=False)
                pad_type = vader5.Gpa6Vader5 if self.driver is vader5 else apex_profiles.Apex6
                save = EditorWrite(base, base, lighting=False, save=True)
                self.pad.history.clear()
                with self.assertRaises(identity.WrongDevice):
                    pad_type(self.pad, "ff" * 16).write_editor(save, publish_recovery=self.copies.append)
                with self.assertRaises(ValueError):
                    pad_type(self.pad, self.uid).write_editor(save, publish_recovery=None)
                self.assertFalse(self.copies or self.pad.history)

    def test_setting_rebase_only_accepts_the_requested_field_and_bank(self):
        for spec in VARIANTS:
            with self.subTest(spec=spec):
                self.prepare(spec)
                before = self.before.freeze()
                original = reviewed_settings(before)["sleep_time"]
                value = 30 if original != 30 else 15
                edit = SettingChange(before.uid, "sleep_time", value)
                data = bytearray(before.global_data)
                _, field = global_field(edit.name)
                data[field] = bytes([value])
                updated = rebase_setting(before, edit, bytes(data))
                self.assertEqual(reviewed_settings(updated)["sleep_time"], value)
                self.assertEqual(reviewed_settings(before)["sleep_time"], original)
                data[-1] ^= 1
                self.assertIsNone(rebase_setting(before, edit, bytes(data)))
                self.assertEqual(reviewed_settings(replace(before, slot=(before.slot + 1) % 4)), {})

    def test_profile_submission_uses_the_reviewed_palette(self):
        for spec in VARIANTS:
            with self.subTest(spec=spec):
                self.prepare(spec)
                base = self.before.freeze()
                pending = EditorWrite.for_lighting(base, b"unsubmitted", save=False).candidate
                edit = EditorWrite.for_profile(base, pending, save=True)
                self.assertEqual(edit.candidate, base)
                self.assertEqual(edit.written, (5, 6))

    def test_require_known_global_format_for_switch_but_keep_raw_inspection(self):
        for versions, state in ((None, Availability.VERIFY), ((99, 19, 10), Availability.UNAVAILABLE),
                                ((22, 19, 10), Availability.AVAILABLE)):
            with self.subTest(versions=versions):
                obs = Observation("pad", "mock:pad0", uid="aa" * 16, code="k6",
                                  device_type=152, dialect="gpa6", versions=versions)
                self.assertEqual(support(obs, Operation.SWITCH).state, state)
                self.assertTrue(support(obs, Operation.INSPECT).available)

    def test_unknown_format_stops_before_backup_or_selection(self):
        for versions in ((99, 19, 10), (0, 19, 0)):
            with self.subTest(versions=versions):
                self.prepare(VARIANTS[0])
                self.pad.versions = versions
                self.assertIn("decode_error", self.driver.snapshot(
                    self.pad, expected_uid=self.uid)["blocks"]["global"])
                with self.assertRaises((identity.WrongDevice, gpa6.ProtocolError)):
                    self.driver.switch_slot(self.pad, 1, expected_uid=self.uid,
                                            expected_config=None, publish_recovery=self.copies.append)
                self.assertFalse(self.copies or self.mutations())

    def test_unreadable_or_wrong_bank_globals_stop_before_dispatch(self):
        for spec in VARIANTS:
            for reason in ("short", "wrong bank"):
                with self.subTest(spec=spec, reason=reason):
                    self.prepare(spec)
                    read = self.pad.ram

                    def malformed(ram):
                        data = read(ram)
                        if ram == 1:
                            return data[:-1] if reason == "short" else b"\x01\x03" + data[2:]
                        return data

                    with patch.object(self.pad, "ram", malformed), self.assertRaises(gpa6.ProtocolError):
                        self.switch()
                    self.assertFalse(self.copies or self.mutations())

    def test_malformed_global_prefix_denies_even_an_unchanged_save(self):
        for spec in VARIANTS:
            with self.subTest(spec=spec):
                self.prepare(spec)
                original = self.pad.ram

                def wrong_slot(ram):
                    raw = original(ram)
                    return b"\x01\x03" + raw[2:] if ram == 1 else raw

                with patch.object(self.pad, "ram", wrong_slot), self.assertRaises(gpa6.ProtocolError):
                    self.driver.write_config(self.pad, self.before, expected_uid=self.uid, expected_slot=0,
                                             expected_config=self.before, save=True,
                                             publish_recovery=self.copies.append)
                self.assertFalse(self.copies or self.mutations())

    def test_shortcut_during_final_build_query_prevents_switch(self):
        from flydigi.drivers.gpa6_pad import _Selection
        info = _Selection.info
        for spec in VARIANTS:
            with self.subTest(spec=spec):
                self.prepare(spec)

                def shortcut(protocol):
                    result = info(protocol)
                    self.pad.change_profile(2)
                    return result

                with patch.object(_Selection, "info", shortcut), self.assertRaises(gpa6.ReloadRequired):
                    self.switch()
                self.assertEqual(self.pad.slot, 2)
                self.assertFalse(self.mutations())

    def test_only_one_mutation_with_a_detached_backup_and_verified_destination(self):
        for spec in VARIANTS:
            with self.subTest(spec=spec):
                self.prepare(spec)
                self.assertTrue(self.switch(0).freeze().same_baseline(self.before.freeze()))
                self.assertFalse(self.copies or self.mutations())
                result = self.switch()
                self.assertEqual(self.mutations(), [0xa2])
                copy, = self.copies
                self.assertTrue(copy.freeze().same_baseline(self.before.freeze()))
                self.assertEqual(result.cfg_id, 1)
                self.assertEqual(result.blocks(), {key: self.pad.ram(key) for key in result.blocks()})

    def test_post_backup_replacement_or_lighting_change_cannot_authorize_switch(self):
        for spec in VARIANTS:
            for field in ("uid", "lighting"):
                with self.subTest(spec=spec, field=field):
                    self.prepare(spec)

                    def changed(_):
                        if field == "uid":
                            self.pad.uid = "bb" * 13 + "000000"
                        else:
                            other = LightingConfig(self.pad.ram(4))
                            other.mode = 2
                            self.pad.configs[0][4] = other.encode()

                    with self.assertRaises((identity.WrongDevice, gpa6.ReloadRequired)):
                        self.switch(publish=changed)
                    self.assertFalse(self.mutations())

    def test_post_dispatch_failure_requires_reload_without_a_second_switch(self):
        for spec in VARIANTS:
            with self.subTest(spec=spec):
                self.prepare(spec)
                self.pad.faults[0xa2] = deque(["drop"])
                with self.assertRaises(gpa6.ReloadRequired):
                    self.switch()
                self.assertEqual(self.mutations(), [0xa2])
                self.assertEqual(len(self.copies), 1)


if __name__ == "__main__":
    unittest.main()
