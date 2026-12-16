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
from flydigi.application.gpa6_draft import ProfileSession, checked_mapping, feature_config
from flydigi.application.gpa6_edit import edited
from flydigi.application.gpa6_profiles import BatchWrite, EditorWrite, plan_active
from flydigi.application.settings import SettingChange, rebase_setting, reviewed_settings, set_setting
from flydigi.codecs.gpa6 import blocks, inspection, rules
from flydigi.codecs.gpa6.blocks import global_field
from flydigi.codecs.gpa6.lighting import LightingConfig
from flydigi.codecs.gpa6.profiles import Gpa6Config, ProfileConfig
from flydigi.domain import builds, vader5_profile
from flydigi.domain.devices import Availability, Observation, Operation, Support, support
from flydigi.drivers import apex_profiles, gpa6_capture, targets, vader5
from flydigi.drivers.settings import ProfileSettings
from flydigi.mock.apex6 import build_pad


VARIANTS = (
    dict(code="k6", device_type=149, firmware="9.0.8.6"),
    dict(code="k6", device_type=150, firmware="9.0.8.6"),
    dict(code="f5", dialect="gpa6", firmware="7.2.2.8"),
    dict(code="k6", device_type=152, firmware="9.0.4.1"),
    dict(code="k6", device_type=153, firmware="9.0.8.6"),
)


class Gpa6FamilyTests(unittest.TestCase):
    def prepare(self, spec):
        self.pad = build_pad("mock:pad0", 0, spec)
        self.driver = vader5 if spec["code"] == "f5" else apex_profiles
        self.family = vader5.Gpa6Vader5 if self.driver is vader5 else apex_profiles.Apex6
        self.uid = self.pad.uid
        self.pad.history = deque()
        self.copies = []
        self.before = self.driver.read_config(self.pad, expected_uid=self.uid)

    def test_draft_copy_and_freeze_preserve_review_and_package_scope(self):
        for spec in VARIANTS:
            with self.subTest(spec=spec):
                self.prepare(spec)
                original = self.before
                self.assertIsInstance(original, Gpa6Config)
                review = original.freeze()
                self.assertEqual(original.active_slot(), review.slot)
                self.assertEqual(set(review.blocks()), {1, 4, 5, 6})
                self.assertEqual(set(original.profile_blocks()), {4, 5, 6})
                self.assertEqual(1 in original.blocks(), not isinstance(original, ProfileConfig))
                copy = original.copy()
                self.assertIs(type(copy), type(original))
                self.assertTrue(copy.matches_snapshot(original))
                copy.require_global()[-1] ^= 1
                copy.source["firmware"][1] ^= 1
                copy.mapping.blob[-1] ^= 1
                copy.motors.blob[-1] ^= 1
                self.assertEqual(original.freeze(), review)
                self.assertEqual(type(original).thaw(review).freeze(), review)
                self.assertEqual(copy.freeze().captured_mapping, review.captured_mapping)
                self.assertNotEqual(copy.freeze().global_data, review.global_data)
                copy.cfg_id = None
                with self.assertRaises(ValueError):
                    copy.active_slot()

    def test_older_factory_layout_is_an_exception_only_on_its_qualified_build(self):
        self.prepare(VARIANTS[2])
        original = self.before.freeze()
        raw = original.block(5)
        build = rules.from_info(original.source())
        self.assertEqual(inspection.describe(raw, protocol_version=110, rules=build)["version"], "1.8")
        for other in (rules.APEX, rules.APEX_9086):
            with self.assertRaises(gpa6.ProtocolError):
                inspection.describe(raw, protocol_version=110, rules=other)
        self.assertEqual(blocks.mapping_header(feature_config(self.before).blob)["version"], "1.10")
        self.assertEqual(self.before.freeze(), original)
        self.assertFalse(self.mutations())

    def test_a_portable_profile_cannot_stand_in_for_a_live_review(self):
        self.prepare(VARIANTS[2])
        with self.assertRaisesRegex(ValueError, "portable"):
            vader5_profile.Profile.from_active(self.before.blocks(), self.before.source)
        self.assertFalse(self.mutations())

    def test_an_incomplete_loader_cannot_authorize_an_edit(self):
        self.prepare(VARIANTS[2])
        original = self.before.freeze()
        request = BatchWrite(original, original, save=True, edit_globals=False)
        for layout in (None, "1.9", "1.11"):
            revision = replace(rules.VADER_7228, edit_layout=layout)
            table = {**rules.VADER_BUILDS, (130, 0x7228): revision}
            with self.subTest(layout=layout), patch.object(rules, "VADER_BUILDS", table):
                self.assertIsNone(builds.vader_for(130, 0x7228, 0x27))
                with self.assertRaises(ValueError):
                    plan_active(vader5.Gpa6Vader5.driver, request)
        self.assertFalse(self.mutations())

    def test_button_draft_matches_writable_layout_and_undo_restores_the_original_bytes(self):
        for spec in (VARIANTS[1], VARIANTS[2]):
            with self.subTest(spec=spec):
                self.prepare(spec)
                original = self.before.freeze()
                self.assertNotEqual(blocks.mapping_header(original.block(5))["version"], "1.10")
                mapping = self.before.mapping.copy()
                prior = mapping.activators("m1")
                mapping.set_activators("m1", [{"type": "simple", "target": "b"}])
                draft, repair = checked_mapping(self.before, mapping, self.before)
                self.assertIsNone(repair)
                self.assertEqual(blocks.mapping_header(draft.mapping.blob)["version"], "1.10")
                request = EditorWrite.for_profile(original, draft.freeze(), save=True)
                self.assertEqual(plan_active(self.family.driver, request).wanted.block(5), draft.mapping.blob)
                reverted = draft.mapping.copy()
                reverted.set_activators("m1", prior)
                restored, repair = checked_mapping(draft, reverted, self.before)
                self.assertIsNone(repair)
                self.assertEqual(original, restored.freeze())
                self.assertFalse(self.mutations())

    def test_same_document_sets_feedback_without_implicit_motor_or_global_edits(self):
        for spec in VARIANTS:
            with self.subTest(spec=spec):
                self.prepare(spec)
                original = self.before.freeze()
                draft = edited(self.before, {"vibration": {"grips": {"level": 3}}})
                self.assertEqual(draft.vibration("grips")["level"], 3)
                self.assertTrue(draft.vibration("grips")["enabled"])
                for ram in (1, 4, 6):
                    self.assertEqual(original.block(ram), draft.freeze().block(ram))
                self.assertEqual(original, self.before.freeze())
                self.assertFalse(self.mutations())

    def test_binding_only_edits_retain_custom_curves_and_never_grant_scenes(self):
        self.prepare(VARIANTS[2])
        draft = self.before.copy()
        draft.upgrade_mapping()
        draft.mapping._set_vibration_curve("grip", "left", points=[(80, 30), (170, 190)])
        draft.motors.set_trigger("left", 2, bytes((0, 64, 1)))
        before = draft.freeze()
        view = draft.feedback()
        with self.assertRaises(gpa6.ProtocolError):
            view.set_trigger_scene("left", "sword")
        self.assertFalse(view.steps)
        self.assertFalse(view.copy().trigger_haptic)
        draft.set_vibration("left", enabled=True)
        self.assertEqual(before, draft.freeze())
        draft.set_vibration("grips", enabled=False)
        self.assertEqual(draft.vibration("grips")["sides"]["left"]["curve"]["points"], [(80, 30), (170, 190)])
        self.assertFalse(self.mutations())

    def test_live_capture_rejects_mislabeled_or_partial_blocks(self):
        for spec in VARIANTS:
            with self.subTest(spec=spec):
                self.prepare(spec)
                raw = self.driver.snapshot(self.pad, expected_uid=self.uid)
                self.assertEqual(gpa6_capture.ram(raw), self.before.freeze().blocks())
                self.assertIn("layers", raw["blocks"]["mapping"]["decoded"])
                motors = raw["blocks"]["motors"]["decoded"]
                for side in ("left", "right"):
                    trigger = self.before.motors.trigger(side)
                    self.assertEqual(motors["triggers"][side],
                                     {"mode": trigger["mode"], "params_hex": trigger["params"].hex()})
                self.assertFalse(self.mutations())
                self.assertEqual(gpa6_capture.source(raw)["uid"], self.uid)
                record = raw["blocks"]["lighting"]
                for key, invalid in (("ram_id", 5), ("length", record["length"] - 1)):
                    with patch.dict(record, {key: invalid}), self.assertRaises(gpa6.ProtocolError):
                        gpa6_capture.ram(raw)
                del raw["blocks"]["global"]
                with self.assertRaises(gpa6.ProtocolError):
                    gpa6_capture.ram(raw)

    def switch(self, slot=1, publish=None):
        return self.family(self.pad, self.uid).switch(
            slot, expected_config=self.before.freeze(), publish_recovery=publish or self.copies.append)

    def mutations(self):
        return [cmd for cmd, _ in self.pad.history if cmd not in (1, 4, 7, 0xa1, 0xa3)]

    def test_switch_qualifies_the_same_reader_before_ram_without_an_extra_probe(self):
        for spec in VARIANTS:
            with self.subTest(spec=spec):
                self.prepare(spec)
                original = list(self.pad.history)
                self.pad.history.clear()
                with patch.object(targets, "support", wraps=support) as check:
                    self.switch(self.before.cfg_id)
                    check.assert_called_once()
                    observation, operation = check.call_args.args
                    self.assertIs(operation, Operation.SWITCH)
                    self.assertEqual(observation.uid, self.uid)
                    self.assertEqual(observation.versions, tuple(self.before.source["format_versions"]))
                self.assertEqual(list(self.pad.history), original)
                self.pad.history.clear()
                refused = Support(Availability.UNAVAILABLE, "unsupported switch")
                with patch.object(targets, "support", return_value=refused), self.assertRaisesRegex(
                        identity.WrongDevice, "unsupported switch"):
                    self.switch()
                self.assertNotIn(0xa3, [cmd for cmd, _ in self.pad.history])
                self.assertFalse(self.copies or self.mutations())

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
            driver = self.family(self.pad, self.uid)
            sent = Event()
            with self.subTest(spec=spec), self.pad.claim():
                writer = driver.write_protocol(driver.snapshot(), check_cancelled=None, dispatched=sent)
                blocks = self.before.freeze().blocks()
                self.pad.history.clear()
                with self.assertRaises(gpa6.ProtocolError):
                    writer.write_ram(4, blocks[4], expected=writer.ram_info(4))
                with self.assertRaises(gpa6.ProtocolError):
                    writer.save_slot(0)
                with self.assertRaises(gpa6.ProtocolError):
                    writer.arm_step_guard({1: blocks[1]}, None)
                    writer.save_slot(0)
                self.assertFalse(sent.is_set())
                self.assertFalse(self.mutations())

                writer.arm_step_guard(blocks, None)
                writer.save_slot(0)
                self.assertTrue(sent.is_set())
                with self.assertRaises(gpa6.ProtocolError):
                    writer.save_slot(0)
                self.assertEqual(self.mutations(), [0xa7])

    def test_bound_editor_cannot_skip_a_failed_fingerprint_check(self):
        for spec in VARIANTS:
            self.prepare(spec)
            driver = self.family(self.pad, self.uid)
            sent = Event()
            with self.subTest(spec=spec), self.pad.claim():
                writer = driver.write_protocol(driver.snapshot(), check_cancelled=None, dispatched=sent)
                blocks = self.before.freeze().blocks()
                # A1 alone cannot detect an intervening change in lighting.
                blocks[4] = bytes([blocks[4][0] ^ 1]) + blocks[4][1:]
                writer.arm_step_guard(blocks, None)
                for _ in range(2):
                    with self.assertRaises(gpa6.ReloadRequired):
                        writer.save_slot(0)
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
                            self.family(self.pad, self.pad.uid).status()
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
                                self.family(self.pad, self.pad.uid).write_settings(
                                    (SettingChange(self.pad.uid, "sleep_time", 23),), baseline=None,
                                    expected_slot=0, publish_recovery=self.copies.append,
                                    save=False, cancelled=None, dispatched=None)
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

    def test_cancellation_during_publication_stops_writes_across_the_family(self):
        for spec in VARIANTS:
            for reason in ("event", "callback"):
                with self.subTest(spec=spec, reason=reason):
                    self.prepare(spec)
                    retired, dispatched = Event(), Event()

                    def publish(before):
                        self.copies.append(before)
                        if reason == "event":
                            retired.set()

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

    def test_lost_setting_reply_keeps_the_full_backup_without_rewriting(self):
        for spec in VARIANTS:
            with self.subTest(spec=spec):
                self.prepare(spec)
                original = self.before.freeze()
                port = ProfileSettings(self.family(self.pad, self.uid), baseline=original,
                                       publish_recovery=self.copies.append)
                enabled = self.before.settings()["quick_switch"]
                self.pad.faults[0xa0] = deque(["drop"])
                with self.assertRaises(gpa6.ReplyTimeout):
                    set_setting(SettingChange(self.uid, "quick_switch", not enabled), port)
                backup, = self.copies
                self.assertTrue(backup.freeze().same_baseline(original))
                self.assertEqual(self.pad.ram(1)[6], int(not enabled))
                self.assertEqual(self.mutations(), [0xa0])

    def test_external_setting_invalidates_review_before_recovery_or_mutation(self):
        for spec in VARIANTS:
            for operation in ("profile save", "lighting save", "switch", "same slot"):
                with self.subTest(spec=spec, operation=operation):
                    self.prepare(spec)
                    pad = self.family(self.pad, self.uid)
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
                save = EditorWrite(base, base, lighting=False, save=True)
                self.pad.history.clear()
                with self.assertRaises(identity.WrongDevice):
                    self.family(self.pad, "ff" * 16).write_editor(save, publish_recovery=self.copies.append)
                with self.assertRaises(ValueError):
                    self.family(self.pad, self.uid).write_editor(save, publish_recovery=None)
                self.assertFalse(self.copies or self.pad.history)

    def test_batch_and_editor_bind_the_same_controller_and_retained_mapping(self):
        for spec in VARIANTS:
            with self.subTest(spec=spec):
                self.prepare(spec)
                base = self.before.freeze()
                batch = BatchWrite(base, base, save=True, edit_globals=False)
                editor = EditorWrite(base, base, lighting=False, save=True)
                self.assertEqual(plan_active(self.family.driver, batch), plan_active(self.family.driver, editor))
                for other in (replace(base, captured_mapping=b"foreign"), replace(base, slot=2),
                              replace(base, uid="ff" * 16)):
                    with self.assertRaises(gpa6.ProtocolError):
                        BatchWrite(base, other, save=True, edit_globals=True)
                    with self.assertRaises(gpa6.ProtocolError):
                        EditorWrite(base, other, lighting=False, save=True)
                updated = self.before.copy()
                updated.set_setting("sleep_time", 21)
                with self.assertRaises(gpa6.ProtocolError):
                    BatchWrite(base, updated.freeze(), save=True, edit_globals=False)
                changed = BatchWrite(base, updated.freeze(), save=False, edit_globals=True)
                self.assertEqual(plan_active(self.family.driver, changed).touched, (1,))
                self.assertFalse(self.mutations())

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
                    self.family(self.pad, self.uid).switch(
                        1, expected_config=None, publish_recovery=self.copies.append)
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

    def test_shortcut_during_recovery_stops_switch(self):
        for spec in VARIANTS:
            with self.subTest(spec=spec):
                self.prepare(spec)
                with self.assertRaises(gpa6.ReloadRequired):
                    self.switch(publish=lambda _: self.pad.change_profile(2))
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

    def test_connected_lighting_only_uses_queries_while_staging_on_verified_builds(self):
        for spec in (*VARIANTS, dict(VARIANTS[1], firmware="9.0.6.8")):
            with self.subTest(spec=spec):
                self.prepare(spec)
                connection = gpa6_capture.Connection(self.pad, self.family.driver, self.uid)
                selected = self.family(self.pad, self.uid, connection=connection)
                before = selected.read().freeze()
                lights = LightingConfig(before.block(4))
                lights.mode = 2
                self.pad.history.clear()
                selected.write_editor(EditorWrite.for_lighting(before, lights.encode(), save=False))
                history = list(self.pad.history)
                last = max(i for i, (cmd, payload) in enumerate(history) if cmd == 0xa4 and payload[0] == 1)
                commit = next(i for i, (cmd, payload) in enumerate(history) if cmd == 0xa4 and payload[0] == 2)
                checks = history[last + 1:commit]
                if spec["code"] == "f5" or spec.get("firmware") == "9.0.8.6":
                    self.assertEqual(checks, [(0xa3, bytes((1, ram))) for ram in (4, 1, 5)])
                else:
                    self.assertEqual(checks, [(0xa1, b"")])

    def test_desktop_switch_queries_only_the_destination_and_reads_only_changed_blocks(self):
        for spec in VARIANTS:
            with self.subTest(spec=spec):
                self.prepare(spec)
                connection = gpa6_capture.Connection(self.pad, self.family.driver, self.uid)
                selected = self.family(self.pad, self.uid, connection=connection)
                before = selected.read().freeze()
                self.pad.history.clear()
                result = selected.switch(1, expected_config=before).freeze()
                domains = [4, 5, 6] if rules.from_info(before.source()).verify_global_crc else [1, 4, 5, 6]
                checks = [(0xa3, bytes((1, ram))) for ram in domains]
                self.assertEqual(list(self.pad.history), [(0xa2, b"\x01"), *checks])
                self.assertEqual(result.blocks(), {ram: self.pad.ram(ram) for ram in before.blocks()})

                # Changed Device settings need fresh bytes, even if the outgoing
                # editor hasn't seen the change. The motors also differ on slot 0.
                protocol = gpa6.Protocol(self.pad)
                protocol.set_global(20, bytes([result.block(1)[6] ^ 1]))
                self.pad.change_profile(0)
                protocol.configure_trigger(0, 2, bytes((4, 5, 6)))
                self.pad.change_profile(1)
                self.pad.history.clear()
                result = selected.switch(0, expected_config=result).freeze()
                history = list(self.pad.history)
                self.assertEqual(history[0], (0xa2, b"\x00"))
                self.assertEqual([body[1] for cmd, body in history[1:] if body[0] == 1], [1, 4, 5, 6])
                self.assertEqual([body[1] for cmd, body in history[1:] if body[0] == 0], [1] * 6 + [6] * 4)
                self.assertEqual(result.blocks(), {ram: self.pad.ram(ram) for ram in before.blocks()})

    def test_quick_switch_waits_for_the_pushed_a1_before_reading_any_blocks(self):
        for spec in VARIANTS[:3]:
            with self.subTest(spec=spec):
                self.prepare(spec)
                connection = gpa6_capture.Connection(self.pad, self.family.driver, self.uid)
                selected = self.family(self.pad, self.uid, connection=connection)
                before = selected.switch(1, expected_config=self.before.freeze()).freeze()
                send = self.pad.send
                self.pad.history.clear()

                def receive(report, *, wait, until):
                    replies = send(report, wait=wait, until=until)
                    if report[3] == 0xa2:
                        ack, status = replies
                        # Receiver order on Pro 9.0.8.6: A2, 36, A1.
                        self.assertFalse(until([ack]))
                        seen = [ack, self.pad._reply(0x36, b"\x10\x00\x02")]
                        self.assertFalse(until(seen))
                        seen.append(status)
                        self.assertTrue(until(seen))
                        return seen
                    return replies

                with patch.object(self.pad, "send", receive):
                    result = selected.switch(2, expected_config=before).freeze()
                self.assertEqual(result.slot, 2)
                self.assertEqual(result.blocks(), {ram: self.pad.ram(ram) for ram in before.blocks()})
                self.assertEqual(list(self.pad.history), [(0xa2, b"\x02")] +
                                 [(0xa3, bytes((1, ram))) for ram in (4, 5, 6)])

    def test_confirmed_switch_with_failed_editor_read_distinguishes_the_two(self):
        self.prepare(VARIANTS[1])
        connection = gpa6_capture.Connection(self.pad, self.family.driver, self.uid)
        selected = self.family(self.pad, self.uid, connection=connection)
        self.pad.history.clear()
        self.pad.faults[0xa3] = deque(["drop"] * 3)
        with self.assertRaisesRegex(gpa6.ReloadRequired, "Profile 2 selected"):
            selected.switch(1, expected_config=self.before.freeze())
        self.assertEqual(list(self.pad.history), [(0xa2, b"\x01")] + [(0xa3, b"\x01\x04")] * 3)

    def test_explicit_source_slot_guard_is_still_honored_on_a_bound_connection(self):
        self.prepare(VARIANTS[1])
        connection = gpa6_capture.Connection(self.pad, self.family.driver, self.uid)
        selected = self.family(self.pad, self.uid, connection=connection)
        self.pad.change_profile(2)
        with self.assertRaises(gpa6.ReloadRequired):
            selected.switch(1, expected_config=self.before.freeze(), expected_slot=0)
        self.assertFalse(self.mutations())

    def test_desktop_switch_refuses_corrupt_or_wrong_slot_chunks_without_replaying_a2(self):
        for spec in (VARIANTS[1], VARIANTS[2]):
            for fault in ("slot", "crc"):
                with self.subTest(spec=spec, fault=fault):
                    self.prepare(spec)
                    connection = gpa6_capture.Connection(self.pad, self.family.driver, self.uid)
                    selected = self.family(self.pad, self.uid, connection=connection)
                    self.pad.change_profile(1)
                    gpa6.Protocol(self.pad).configure_trigger(0, 2, bytes((4, 5, 6)))
                    self.pad.change_profile(0)
                    self.pad.history.clear()
                    reply = self.pad._reply

                    def interfere(command, payload, v21=False):
                        if command == 0xa3 and payload[:3] == b"\x00\x00\x06" and payload[6] == 0:
                            if fault == "slot":
                                self.pad.change_profile(2)
                            else:
                                # Corrupt the data before generating a valid packet checksum.
                                payload = payload[:8] + bytes([payload[8] ^ 1]) + payload[9:]
                        return reply(command, payload, v21)

                    with patch.object(self.pad, "_reply", interfere), self.assertRaisesRegex(
                            gpa6.ReloadRequired, "slot or length" if fault == "slot" else "CRC32"):
                        selected.switch(1, expected_config=self.before.freeze())
                    self.assertEqual(self.mutations(), [0xa2])

    def test_connected_switch_with_explicit_backup_verifies_outgoing_bytes_and_reads_the_destination(self):
        for spec in VARIANTS:
            with self.subTest(spec=spec):
                self.prepare(spec)
                driver = self.family.driver
                connection = gpa6_capture.Connection(self.pad, driver, self.uid)
                selected = self.family(self.pad, self.uid, connection=connection)
                before = selected.read().freeze()
                self.pad.history.clear()

                def backup(config):
                    self.copies.append(config)
                    self.assertTrue(config.freeze().same_baseline(before))
                    self.assertEqual(len(self.pad.history), 5)
                    self.assertEqual({body[1] for cmd, body in self.pad.history
                                      if cmd == 0xa3 and body[0] == 1}, {1, 4, 5, 6})
                    self.assertEqual(self.pad.history[-1][0], 0xa1)

                result = selected.switch(1, expected_config=before, publish_recovery=backup)
                self.assertEqual(len(self.copies), 1)
                self.assertEqual(self.mutations(), [0xa2])
                history = list(self.pad.history)
                switch = next(index for index, (cmd, _) in enumerate(history) if cmd == 0xa2)
                self.assertEqual(switch, 10)
                domains = [4, 5, 6] if rules.from_info(before.source()).verify_global_crc else [1, 4, 5, 6]
                self.assertEqual(history[switch + 1:], [(0xa3, bytes((1, ram))) for ram in domains])
                self.assertEqual(result.freeze().blocks(), {ram: self.pad.ram(ram) for ram in before.blocks()})

    def test_connected_switch_catches_changes_on_either_side_of_backup(self):
        for spec in VARIANTS:
            for when in ("before", "during"):
                with self.subTest(spec=spec, when=when):
                    self.prepare(spec)
                    connection = gpa6_capture.Connection(self.pad, self.family.driver, self.uid)
                    selected = self.family(self.pad, self.uid, connection=connection)
                    before = selected.read().freeze()

                    def change():
                        other = LightingConfig(self.pad.ram(4))
                        other.mode = 2
                        self.pad.configs[0][4] = other.encode()

                    def backup(config):
                        self.copies.append(config)
                        change()

                    if when == "before":
                        change()
                    with self.assertRaises(gpa6.ReloadRequired):
                        selected.switch(1, expected_config=before, publish_recovery=backup)
                    self.assertEqual(len(self.copies), int(when == "during"))
                    self.assertFalse(self.mutations())

    def test_post_backup_profile_or_lighting_change_cannot_authorize_switch(self):
        for spec in VARIANTS:
            for field in ("profile", "lighting"):
                with self.subTest(spec=spec, field=field):
                    self.prepare(spec)

                    def changed(_):
                        if field == "profile":
                            self.pad.change_profile(2)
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
