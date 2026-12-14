#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Native profile evidence, byte ownership and ordered journal contracts."""
from collections import deque
from dataclasses import replace
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import identity
from flydigi.application.apex_profiles import plan_edit, plan_profile
from flydigi.codecs.gpa6 import blocks, profile, wire
from flydigi.drivers import apex_profiles, journal
from flydigi.drivers.native import ApexEditor
from test_apex6_backup import candidate, captured_pad
from test_apex6_firmware import pad_for
from flydigi.domain.native import Plan, Snapshot, Step


class Draft:
    def __init__(self):
        self.source = {"uid": "11" * 16, "slot": 3, "captured_at": "old",
                       "format_versions": [25, 110, 10], "extra": {"label": ["x"]}}
        self.cfg_id = 1
        self.name = "Draft"
        self.data = {4: bytearray(b"old"), 5: bytearray(b"same")}

    def blocks(self):
        return self.data


class NativePlans(unittest.TestCase):
    def test_metadata_and_bytes_are_detached_in_both_directions(self):
        draft = Draft()
        value = Snapshot.capture(draft, captured_mapping=draft.data[5])
        draft.data[5][0] = 0xff
        draft.source["extra"]["label"].clear()
        value.source()["extra"]["label"].clear()
        value.blocks().clear()
        self.assertEqual(value.captured_mapping, b"same")
        self.assertEqual(value.block(5), b"same")
        self.assertEqual(value.source()["extra"], {"label": ["x"]})
        self.assertEqual(value.slot, 1)
        self.assertEqual(value.source()["slot"], 3)
        self.assertEqual(value, Snapshot.capture(Draft(), captured_mapping=b"same"))
        self.assertTrue(value.same_baseline(replace(value, name="renamed")))
        self.assertFalse(value.same_baseline(replace(value, slot=2)))

    def test_reject_stale_out_of_order_or_incomplete_sequences(self):
        draft = Draft()
        before = Snapshot.capture(draft)
        draft.data[4] = b"new"
        wanted = Snapshot.capture(draft)
        first = Step(4, b"old", b"intermediate")
        second = Step(4, b"intermediate", b"new")
        valid = Plan(before, wanted, (first, second), False, (4,))
        self.assertEqual(valid.touched, (4,))
        for steps in ((second, first), (first,), (second,), ()):
            with self.assertRaises(ValueError):
                replace(valid, steps=steps)
        with self.assertRaises(ValueError):
            replace(valid, required_reads=(5,))
        self.assertEqual(Plan(before, before, (), True, (4, 5)).touched, ())
        for changed in (replace(wanted, slot=2), replace(wanted, uid="ff" * 16)):
            with self.assertRaises(ValueError):
                replace(valid, wanted=changed)

    def test_only_migration_capable_lighting_save_needs_the_entire_slot(self):
        for version in (18, 19, 110):
            pad = pad_for(version)
            old = pad.ram(4)
            for save in (True, False):
                edit = plan_edit(4, old, version, bytes, save=save)
                self.assertEqual(edit.data, old)
                self.assertEqual(edit.required_reads, (1, 4, 5, 6) if save and version == 110 else (4,))

    def test_saved_layout_and_metadata_match_the_exact_proposal(self):
        for firmware, touched in ((0x9068, (5,)), (0x9086, ())):
            pad = pad_for(110)
            pad.main_firmware = firmware
            before = apex_profiles.read_config(pad).freeze()
            plan = plan_profile(before, before, trigger_haptic=True, restore=False, save=True)
            self.assertEqual(plan.touched, touched)
            actual = apex_profiles.edit_ram(pad, 4, bytes, save=True, expected_slot=0, expected_uid=pad.uid)
            self.assertTrue(actual.save_acknowledged)
            self.assertTrue(actual.before.same_baseline(before))
            self.assertTrue(actual.after.same_baseline(plan.wanted))
            self.assertEqual(actual.after.blocks(), {ram: pad.ram(ram) for ram in (4, 5, 6)})
            self.assertEqual(actual.after.source()["firmware"][0], firmware)
            self.assertEqual(blocks.mapping_header(actual.after.block(5))["version"],
                             "1.10" if touched else "1.9")

    def test_never_edit_an_identical_unreviewed_slot_or_firmware(self):
        pad = pad_for(110)
        before = apex_profiles.read_config(pad)
        with self.assertRaises(wire.ReloadRequired):
            apex_profiles.edit_ram(pad, 4, lambda _: self.fail("unexpected edit"), expected_slot=1, save=True)
        changed = before.copy()
        changed.source["firmware"][0] ^= 1
        with self.assertRaisesRegex(wire.ProtocolError, "changed before restore"):
            apex_profiles.write_config(pad, before, expected_config=changed, save=True)
        self.assertFalse(any(command in (0x53, 0xa2, 0xa4, 0xa7) for command, _ in pad.history))

    def test_lost_commit_distinguishes_verified_rollback_from_external_edit(self):
        for external in (False, True):
            pad = pad_for(19)
            before = pad.ram(5)
            third = profile.timing(before, double_ms=280)
            send = pad.send
            commits = []

            def lose_first_commit(report, **kwargs):
                replies = send(report, **kwargs)
                if report[3] == 0xa4 and report[5] == 2:
                    commits.append(pad.ram(5))
                    if len(commits) == 1:
                        if external:
                            pad.configs[0][5] = third
                        return []
                return replies

            error = journal.RollbackIncomplete if external else journal.RolledBack
            with patch.object(pad, "send", lose_first_commit), self.assertRaises(error) as failure:
                apex_profiles.edit_ram(pad, 5, lambda data: profile.timing(data, double_ms=170), save=True)
            self.assertIsInstance(failure.exception, wire.ReplyTimeout)
            self.assertEqual(len(commits), 1 if external else 2)
            self.assertEqual(pad.ram(5), third if external else before)
            self.assertFalse(any(command == 0xa7 for command, _ in pad.history))

    def test_publication_and_transforms_can_outlive_the_original_controller(self):
        for key, replacement in (("uid", "ff" * 16), ("features", 0), ("device_type", 130),
                                 ("main_firmware", 0x7228), ("versions", (22, 18, 10))):
            for operation in ("restore", "edit", "save"):
                with self.subTest(key=key, operation=operation):
                    pad = pad_for(19)
                    uid = pad.uid

                    def swap(old):
                        setattr(pad, key, replacement)
                        return old if operation != "edit" else profile.timing(old, double_ms=170)

                    with self.assertRaises((identity.WrongDevice, wire.ProtocolError)):
                        if operation == "restore":
                            before = apex_profiles.read_config(pad)
                            wanted = before.copy()
                            wanted.mapping.blob[:] = profile.timing(pad.ram(5), double_ms=170)
                            apex_profiles.write_config(pad, wanted, save=True, publish_recovery=swap,
                                                       expected_uid=uid, expected_config=before)
                        else:
                            apex_profiles.edit_ram(pad, 5, swap, save=True, expected_uid=uid)
                    self.assertFalse(any(c in (0x53, 0xa0, 0xa2, 0xa4, 0xa7) for c, _ in pad.history))

    def test_replacement_during_staging_or_lost_commit_cannot_receive_abort_or_rollback(self):
        for phase in (0, 1, 2):
            for name, value in (("uid", "ff" * 16), ("main_firmware", 0x7228)):
                with self.subTest(phase=phase, changed=name):
                    pad = pad_for(19)
                    send = pad.send
                    after_swap = []
                    replaced = False

                    def disconnect(report, **kwargs):
                        nonlocal replaced
                        if replaced and report[3] in (0x53, 0xa0, 0xa2, 0xa4, 0xa7):
                            after_swap.append(report[3])
                        replies = send(report, **kwargs)
                        if report[3] == 0xa4 and report[5] == phase and not replaced:
                            replaced = True
                            setattr(pad, name, value)
                            if phase == 2:
                                return []
                        return replies

                    with patch.object(pad, "send", disconnect), self.assertRaises(wire.ReloadRequired):
                        apex_profiles.edit_ram(pad, 5, lambda data: profile.timing(data, double_ms=170),
                                               expected_uid=pad.uid, save=True)
                    self.assertTrue(replaced)
                    self.assertFalse(after_swap)

    def test_a_failed_final_guard_cannot_own_an_identical_external_edit(self):
        for setting in (False, True):
            pad = captured_pad()
            before = apex_profiles.read_config(pad)
            wanted = candidate(before)
            original = ApexEditor.check_destination
            first = True

            def guard(editor, *args, **kwargs):
                nonlocal first
                if first:
                    first = False
                    if setting:
                        pad.global_data[blocks.global_field("sleep_time")[1].start] = 23
                    else:
                        pad.maps[0][1:12] = bytes(11)
                    raise wire.ReplyTimeout("lost final identity read")
                return original(editor, *args, **kwargs)

            with patch.object(ApexEditor, "check_destination", guard), self.assertRaises(wire.ReplyTimeout):
                if setting:
                    apex_profiles.set_setting(pad, "sleep_time", 23)
                else:
                    apex_profiles.write_config(pad, wanted, expected_config=before)
            self.assertFalse(first)
            self.assertFalse(any(c in (0x53, 0xa0, 0xa4, 0xa7) for c, _ in pad.history))

    def test_slot_refusal_and_missing_ack_are_distinct_and_never_replayed(self):
        for fault, error in (("packet_error", wire.CommandRejected), ("drop", wire.ReloadRequired)):
            pad = pad_for(110)
            pad.faults[0xa2] = deque([fault])
            with self.assertRaises(error):
                apex_profiles.select_slot(pad, 1, expected_uid=pad.uid, expected_slot=0)
            self.assertEqual(sum(cmd == 0xa2 for cmd, _ in pad.history), 1)
            self.assertEqual(pad.slot, int(fault == "drop"))


if __name__ == "__main__":
    unittest.main()
