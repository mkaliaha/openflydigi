#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""GPA6 profile evidence, byte ownership and ordered journal contracts."""
from collections import deque
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import identity
from flydigi.application.gpa6_profiles import BatchWrite, EditorWrite, plan_profile
from flydigi.codecs.gpa6 import blocks, feedback, profile, wire
from flydigi.drivers import apex_profiles, journal
from flydigi.drivers.gpa6_editor import ApexEditor
from flydigi.domain.devices import OperationCancelled
from flydigi.storage.apex6 import Library, load_backup
from tests.apex6_cli import invoke, set_field
from test_apex6_backup import candidate, captured_pad
from test_apex6_firmware import pad_for
from flydigi.domain.gpa6_profile import Plan, RestoreScope, Snapshot, Step
from flydigi.domain.gpa6_plan import Triggers, plan_blocks


class Draft:
    def __init__(self):
        self.source = {"uid": "11" * 16, "slot": 3, "captured_at": "old",
                       "format_versions": [25, 110, 10], "extra": {"label": ["x"]}}
        self.cfg_id = 1
        self.name = "Draft"
        self.data = {4: bytearray(b"old"), 5: bytearray(b"same")}

    def blocks(self):
        return self.data


class Gpa6Plans(unittest.TestCase):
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

    def test_retained_layout_must_come_from_the_reviewed_mapping(self):
        draft = Draft()
        draft.cfg_id = draft.source["slot"]
        draft.data.update({1: b"global", 6: b"motors"})
        live = Snapshot.capture(draft, captured_mapping=b"same")
        draft.data[5] = b"other"
        after = Snapshot.capture(draft, captured_mapping=b"same")
        EditorWrite(live, after, lighting=False, save=False)
        BatchWrite(live, after, save=False, edit_globals=False)
        # Agreement between drafts cannot establish what was in RAM 5.
        before = replace(live, captured_mapping=b"other")
        other = replace(after, captured_mapping=b"other")
        with self.assertRaises(wire.ProtocolError):
            EditorWrite(before, other, lighting=False, save=False)
        with self.assertRaises(wire.ProtocolError):
            BatchWrite(before, other, save=False, edit_globals=False)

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

    def test_common_plan_is_reversible_and_only_quiesces_changed_haptics(self):
        current = apex_profiles.read_config(captured_pad())
        target = candidate(current)
        current.motors.set_trigger("left", 2, bytes.fromhex("004001"))
        current.motors.set_trigger("right", 1, target.motors.trigger("right")["params"])
        before, wanted = current.freeze(), target.freeze()
        for policy in (Triggers.UNAVAILABLE, Triggers.VIBRATION):
            with self.assertRaises(wire.ProtocolError):
                plan_blocks(before, wanted, save=False, triggers=policy)
        plan = plan_blocks(before, wanted, save=True, triggers=Triggers.HAPTIC)
        self.assertEqual([(s.ram, s.selector) for s in plan.steps],
                         [(6, "left"), (4, None), (5, None), (6, "left")])
        restored = wanted.blocks()
        for step in reversed(plan.steps):
            self.assertEqual(restored[step.ram], step.after)
            restored[step.ram] = step.previous
        self.assertEqual(restored, before.blocks())
        target.motors = current.motors
        for policy in Triggers:
            self.assertEqual(plan_blocks(before, target.freeze(), save=True, triggers=policy).touched, (4, 5))

    def test_scene_changes_only_need_an_off_step_across_a_mapping_change(self):
        current = candidate(apex_profiles.read_config(captured_pad()))
        before = current.freeze()
        for side in ("left", "right"):
            wanted = current.copy()
            wanted.motors.set_trigger(side, 1, feedback.scene_params("sword"))
            after = wanted.freeze()
            plan = plan_blocks(before, after, triggers=Triggers.HAPTIC, save=False)
            self.assertEqual(plan.steps, (Step(6, before.block(6), after.block(6), side),))
            wanted.mapping.blob[:] = profile.timing(wanted.mapping.blob, double_ms=341)
            mixed = plan_blocks(before, wanted.freeze(), triggers=Triggers.HAPTIC, save=False)
            self.assertEqual([(s.ram, s.selector) for s in mixed.steps], [(6, side), (5, None), (6, side)])
            self.assertEqual(mixed.steps[0].after, mixed.steps[-1].previous)

    def test_full_recovery_can_only_change_reversible_globals_on_the_original_slot(self):
        current = apex_profiles.read_config(captured_pad())
        before = current.freeze()
        _, region = blocks.global_field("quick_switch")

        def change(offset, byte):
            other = current.copy()
            data = bytearray(other.observed_global)
            data[offset] = byte
            other.observed_global = bytes(data)
            return other

        def recovery(other, full=True):
            scope = RestoreScope.APEX_FULL if full else RestoreScope.APEX_PROFILE
            return plan_profile(scope, before, other.freeze())

        wanted = change(region.start, 1 - current.observed_global[region.start])
        self.assertEqual(recovery(wanted).steps, (Step(1, current.observed_global,
                                                        wanted.observed_global, "quick_switch"),))
        self.assertEqual(recovery(wanted, full=False).steps, ())
        for invalid in (change(1, 2), change(20, current.observed_global[20] ^ 1), change(region.start, 2)):
            with self.assertRaises(wire.ProtocolError):
                recovery(invalid)
        for key, value in (("slot", 1), ("uid", "ff" * 16), ("mock", not current.source["mock"])):
            invalid = wanted.copy()
            invalid.source[key] = value
            with self.assertRaises(wire.ProtocolError):
                recovery(invalid)
        with self.assertRaisesRegex(ValueError, "reviewed"):
            apex_profiles.write_config(captured_pad(), wanted, full=True, restore=True)

    def test_cli_guards_and_recovers_each_persistent_operation(self):
        for command in (("save",), ("set-setting", "sleep_time", "42"),
                        ("light", "--mode", "solid", "--color", "030507"),
                        ("map", "m4", "b"), ("vibration", "grips", "--level", "2"),
                        ("slot", "2")):
            with self.subTest(command=command), tempfile.TemporaryDirectory() as directory, \
                    redirect_stderr(StringIO()), redirect_stdout(StringIO()):
                pad = captured_pad()
                before = apex_profiles.read_config(pad).freeze()
                path = Path(directory) / "before.json"
                args = (*command, "--yes", "--recovery", str(path))
                with self.assertRaises((ValueError, wire.ProtocolError)):
                    invoke(pad, *args, "--from-slot", "2")
                self.assertFalse(path.exists())
                path.write_bytes(b"occupied")
                with self.assertRaises((ValueError, OSError)):
                    invoke(pad, *args)
                self.assertEqual(path.read_bytes(), b"occupied")
                self.assertFalse(any(c in (0x53, 0xa0, 0xa2, 0xa4, 0xa7) for c, _ in pad.history))
                # Use a new destination. The failed publication never overwrites the first one.
                path = Path(directory) / "second.json"
                invoke(pad, *command, "--yes", "--recovery", str(path), "--from-slot", "1")
                self.assertTrue(load_backup(path).freeze().same_baseline(before))

    def test_cli_restoring_globals_requires_explicit_full_scope(self):
        with tempfile.TemporaryDirectory() as directory, redirect_stderr(StringIO()), redirect_stdout(StringIO()):
            pad = captured_pad()
            backup = str(Path(directory) / "backup.json")
            recovery = str(Path(directory) / "before-restore.json")
            original = pad.ram(1)
            invoke(pad, "backup", backup, "--full")
            pad.global_data[6] ^= 1
            changed = pad.ram(1)
            with self.assertRaises(ValueError):
                invoke(pad, "restore", backup, "--yes")
            invoke(pad, "restore", backup, "--yes", "--profile-only")
            self.assertEqual(pad.ram(1), changed)
            invoke(pad, "restore", backup, "--full", "--yes", "--from-slot", "1", "--recovery", recovery)
            self.assertEqual(pad.ram(1), original)
            self.assertEqual(load_backup(recovery).observed_global, changed)

    def test_every_save_needs_the_entire_slot_and_apply_stays_narrow(self):
        for version in (18, 19, 110):
            for ram in (4, 5):
                for save in (True, False):
                    with self.subTest(version=version, ram=ram, save=save):
                        pad = pad_for(version)
                        pad.history = deque()
                        apex_profiles.edit_ram(pad, ram, bytes, save=save)
                        reads = {data[1] for cmd, data in pad.history if cmd == 0xa3}
                        self.assertEqual(reads, {1, 4, 5, 6} if save else {ram})
                        self.assertEqual(sum(cmd == 0xa7 for cmd, _ in pad.history), int(save))

    def test_saved_layout_and_metadata_match_the_exact_proposal(self):
        for firmware, touched in ((0x9068, (5,)), (0x9086, ())):
            pad = pad_for(110)
            pad.main_firmware = firmware
            before = apex_profiles.read_config(pad).freeze()
            plan = plan_profile(RestoreScope.APEX_PROFILE, before, before, restore=False, save=True)
            self.assertEqual(plan.touched, touched)
            actual = apex_profiles.edit_ram(pad, 4, bytes, save=True, expected_slot=0, expected_uid=pad.uid)
            self.assertTrue(actual.save_acknowledged)
            self.assertTrue(actual.before.same_baseline(before))
            self.assertTrue(actual.after.same_baseline(plan.wanted))
            self.assertEqual(actual.after.blocks(), {ram: pad.ram(ram) for ram in (1, 4, 5, 6)})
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

    def test_publication_and_transforms_cannot_bypass_build_checks(self):
        for key, replacement in (("features", 0), ("device_type", 130),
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

    def test_invalid_build_during_staging_or_lost_commit_blocks_abort_or_rollback(self):
        for phase in (0, 1, 2):
            for name, value in (("features", 0), ("main_firmware", 0x7228)):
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
                    set_field(pad, "sleep_time", 23)
                else:
                    apex_profiles.write_config(pad, wanted, expected_config=before)
            self.assertFalse(first)
            self.assertFalse(any(c in (0x53, 0xa0, 0xa4, 0xa7) for c, _ in pad.history))


class ApexSwitchTests(unittest.TestCase):
    def setUp(self):
        self.reset_pad()
        self.review = apex_profiles.read_config(self.pad).freeze()
        self.copies = []

    def reset_pad(self):
        self.pad = pad_for(110)
        self.pad.main_firmware = 0x9086
        self.pad.history = deque()
        return self.pad

    def switch(self, slot=1, **options):
        return apex_profiles.Apex6(self.pad, self.review.uid).switch(
            slot, expected_config=self.review, publish_recovery=options.pop("publish", self.copies.append), **options)

    def mutations(self):
        return [cmd for cmd, _ in self.pad.history if cmd not in (1, 4, 7, 0xa1, 0xa3)]

    def test_already_selected_still_requires_the_reviewed_outgoing_profile(self):
        self.assertTrue(self.switch(0).freeze().same_baseline(self.review))
        with self.assertRaises(wire.ReloadRequired):
            self.switch(0, expected_slot=1)
        self.pad.change_profile(1)
        with self.assertRaises(wire.ReloadRequired):
            self.switch(1)
        self.pad.change_profile(0)
        self.pad.maps[0][24] += 1
        with self.assertRaises(wire.ReloadRequired):
            self.switch(0)
        self.assertFalse(self.copies or self.mutations())

    def test_invalid_or_unreviewed_target_never_creates_a_copy_or_selects(self):
        for invalid in (False, 1.0, -1, 4):
            with self.assertRaises(ValueError):
                self.switch(invalid)
            with self.assertRaises(ValueError):
                self.switch(expected_slot=invalid)
        with patch.object(self.pad, "uid", "ff" * 16), self.assertRaises(identity.WrongDevice):
            self.switch()
        with patch.object(self.pad, "main_firmware", 0x9068), self.assertRaises(wire.ReloadRequired):
            self.switch()
        self.assertFalse(self.copies or self.mutations())

    def test_publish_before_one_switch_and_return_verified_destination(self):
        def publish(before):
            self.assertFalse(self.mutations())
            self.assertTrue(before.freeze().same_baseline(self.review))
            self.copies.append(before)

        selected = self.switch(publish=publish)
        self.assertEqual(len(self.copies), 1)
        self.assertEqual(selected.cfg_id, 1)
        self.assertEqual(selected.blocks(), {ram: self.pad.ram(ram) for ram in (4, 5, 6)})
        self.assertEqual(self.mutations(), [0xa2])

    def test_publication_failure_or_cancelled_selection_does_not_dispatch(self):
        def failed(_):
            raise OSError("no space")

        def cancelled():
            raise OperationCancelled()

        with self.assertRaises(OSError):
            self.switch(publish=failed)
        with self.assertRaises(OperationCancelled):
            self.switch(check_cancelled=cancelled)
        self.assertFalse(self.mutations())

    def test_publication_cannot_authorize_concurrent_changes(self):
        for field in ("lighting", "motors", "mapping", "settings", "slot", "firmware", "versions"):
            with self.subTest(field=field):
                pad = self.reset_pad()

                def changed(_):
                    if field == "lighting":
                        pad.configs[0][4] = candidate(apex_profiles.read_config(pad)).lighting
                    elif field == "motors":
                        pad.maps[0][24] += 1
                    elif field == "mapping":
                        pad.configs[0][5] = profile.timing(pad.ram(5), long_ms=710)
                    elif field == "settings":
                        pad.global_data[5] += 1
                    elif field == "slot":
                        pad.change_profile(1)
                    elif field == "firmware":
                        pad.main_firmware = 0x9068
                    else:
                        pad.versions = (22, 19, 10)

                with self.assertRaises((identity.WrongDevice, wire.ReloadRequired)):
                    self.switch(publish=changed)
                self.assertFalse(self.mutations())

    def test_local_remap_at_dispatch_or_changed_destination_is_uncertain(self):
        for change in ("remap", "remap_after_ack", "firmware", "settings", "read_failure"):
            with self.subTest(change=change):
                pad = self.reset_pad()
                if change == "remap_after_ack":
                    pad.auto_advance = False
                send = pad.send

                def during_switch(packet, **kwargs):
                    if packet[3] == 0xa2 and change == "remap":
                        pad.configs[0][5] = profile.timing(pad.ram(5), long_ms=710)
                    response = send(packet, **kwargs)
                    if packet[3] == 0xa2:
                        if change == "remap_after_ack":
                            pad.configs[0][5] = profile.timing(pad.ram(5), long_ms=710)
                            pad.run_tasks()
                        elif change == "firmware":
                            pad.main_firmware = 0x9068
                        elif change == "settings":
                            pad.global_data[5] += 1
                        elif change == "read_failure":
                            pad.faults[0xa3] = deque(["packet_error"])
                    return response

                with patch.object(pad, "send", during_switch), self.assertRaises(wire.ReloadRequired):
                    self.switch()
                self.assertEqual(self.mutations(), [0xa2])
                self.assertEqual(pad.slot, 1)

    def test_slot_refusal_and_missing_ack_are_distinct_and_never_replayed(self):
        for fault, error in (("packet_error", wire.CommandRejected), ("drop", wire.ReloadRequired)):
            pad = self.reset_pad()
            pad.faults[0xa2] = deque([fault])
            with self.assertRaises(error):
                self.switch(expected_slot=0)
            self.assertEqual(sum(cmd == 0xa2 for cmd, _ in pad.history), 1)
            self.assertEqual(pad.slot, int(fault == "drop"))

    def test_positive_ack_without_verified_activation_never_retries_or_reverses(self):
        self.pad.auto_advance = False
        with self.assertRaisesRegex(wire.ReloadRequired, "switch unconfirmed"):
            self.switch()
        self.assertEqual(self.pad.slot, 0)
        self.pad.run_tasks()
        self.assertEqual(self.pad.slot, 1)
        self.assertEqual(self.mutations(), [0xa2])

    def test_cli_optional_guard_and_verified_recovery_preserve_slot_numbering(self):
        out, err = StringIO(), StringIO()
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(out), redirect_stderr(err):
            args = ("--experimental", "slot", "2", "--directory", directory)
            with self.assertRaises(wire.ReloadRequired):
                invoke(self.pad, *args, "--from-slot", "2")
            library = Library(directory)
            self.assertFalse(library.list() or self.mutations())
            self.assertEqual(invoke(self.pad, *args, "--from-slot", "1"), 0)
            entry, = library.list()
            backup = library.get(entry["id"])
            self.assertEqual(backup.blocks(), {ram: self.review.block(ram) for ram in (4, 5, 6)})
            self.assertNotIn(1, backup.freeze().blocks())
            self.assertEqual(entry["source"]["slot"], 0)
            self.assertIn("switch", entry["name"])
            self.assertIn(str(library.path(entry["id"])), err.getvalue())
        self.assertEqual(out.getvalue(), "Selected profile 2\n")
        self.assertEqual(self.mutations(), [0xa2])


if __name__ == "__main__":
    unittest.main()
