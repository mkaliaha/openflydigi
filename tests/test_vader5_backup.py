#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Lossless Vader GPA6 backups and failures on either side of an ACK."""
from collections import deque
from functools import partial
from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi.application.gpa6_profiles import plan_profile
from flydigi.domain.gpa6_profile import RestoreScope
from flydigi import gpa6, identity
from flydigi.codecs.gpa6 import blocks, inspection, migration, profile as xmul, rules
from flydigi.domain import vader5 as drafts
from flydigi.drivers import apex_profiles, gpa6_write, vader5
from flydigi.storage import apex6, packages, vader5 as backup
from flydigi.mock.apex6 import FakeApex6, FakeVader5

READS = {1, 4, 7, 0xa1, 0xa3}


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.pad = FakeVader5()
        self.pad.history = deque()
        self.current = vader5.read_config(self.pad, expected_uid=self.pad.uid)
        self.pad.history.clear()

    def tearDown(self):
        self.assertEqual(list(self.pad.history), [])

    def test_plans_cover_all_active_ram_even_for_standalone_save(self):
        for save in (False, True):
            with self.subTest(save=save):
                proposal = plan_profile(RestoreScope.VADER_FULL, self.current.freeze(), self.current.freeze(), save=save)
                self.assertEqual(proposal.required_reads, (1, 4, 5, 6))
                self.assertEqual(proposal.steps, ())
                self.assertEqual(proposal.save, save)
                self.assertEqual(proposal.before, proposal.wanted)
        lighting = self.current.copy()
        lighting.lighting = blocks.encode_lighting(
            {"base": {"mode": 5, "config": {"brightness": 30, "speed": 42}}})
        for save in (False, True):
            proposal = plan_profile(RestoreScope.VADER_FULL, self.current.freeze(), lighting.freeze(), save=save)
            self.assertEqual(proposal.touched, (4,))
            self.assertEqual(proposal.steps[0].previous, self.current.lighting)
            self.assertEqual(proposal.steps[0].after, lighting.lighting)
            self.assertEqual(proposal.save, save)

    def test_multidomain_steps_are_reversible_and_do_not_alias_either_draft(self):
        wanted = self.current.copy()
        wanted.set_setting("usb_report_rate_hz", 500)
        wanted.set_setting("sleep_time", 23)
        wanted.lighting = blocks.encode_lighting(
            {"base": {"mode": 5, "config": {"brightness": 30, "speed": 50}}})
        wanted.upgrade_mapping()
        wanted.mapping.set_activators("m6", [{"type": "simple", "target": "a"}])
        wanted.set_vibration("left", enabled=False)
        proposal = plan_profile(RestoreScope.VADER_FULL, self.current.freeze(), wanted.freeze())
        self.assertEqual(proposal.touched, (1, 4, 5, 6))
        self.assertEqual([step.ram for step in proposal.steps], [1, 1, 4, 5, 6])
        self.assertEqual(proposal.steps[-1].selector, "left")
        self.assertEqual(proposal.wanted.blocks(), wanted.blocks())
        state = proposal.wanted.blocks()
        for step in reversed(proposal.steps):
            self.assertEqual(state[step.ram], step.after)
            state[step.ram] = step.previous
        self.assertEqual(state, self.current.blocks())
        wanted.mapping.blob[10] ^= 1
        self.current.source["firmware"][0] += 1
        self.assertNotEqual(proposal.wanted.block(5), wanted.blocks()[5])
        self.assertNotEqual(proposal.before.source(), self.current.source)

    def test_freezing_a_partial_draft_does_not_authorize_mutating_old_xmul(self):
        draft = self.current.copy()
        draft.mapping.set_activators("m1", [{"type": "simple", "target": "a"}])
        frozen = draft.freeze()
        self.assertNotEqual(frozen.block(5), frozen.captured_mapping)
        restored = drafts.Config.thaw(frozen)
        self.assertEqual(restored.freeze(), frozen)
        with self.assertRaisesRegex(ValueError, "require XMUL"):
            plan_profile(RestoreScope.VADER_FULL, self.current.freeze(), restored.freeze())
        restored.cfg_id = 1
        with self.assertRaisesRegex(ValueError, "active slot mismatch"):
            restored.freeze()

    def test_partial_repairs_compare_issues_independently_of_display_text(self):
        broken = self.current.copy()
        broken.upgrade_mapping()
        for key in ("m1", "m2"):
            broken.mapping.set_activators(key, [{"type": "simple", "target": key}])
        partial = broken.copy()
        partial.mapping.set_activators("m2", [{"type": "simple", "target": "a"}])
        with self.assertRaises(drafts.MappingRefused) as failure:
            drafts.validate(partial)
        issue, = failure.exception.issues
        previous = inspection.activation_issues(broken.mapping.blob, rules=rules.VADER_7228)
        altered = tuple(replace(item, message="translated") for item in previous)
        with patch.object(inspection, "activation_issues", return_value=altered):
            self.assertTrue(failure.exception.is_partial_repair(broken.mapping))
        # Equal labels do not turn a different remaining error into a repair.
        other = next(item for item in previous if item.identity != issue.identity)
        with patch.object(inspection, "activation_issues", return_value=(replace(other, message=issue.message),)):
            self.assertFalse(failure.exception.is_partial_repair(broken.mapping))


class BackupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.recovery = Path(tmp.name) / "recovery.json"
        self.prepare_pad()

    def prepare_pad(self):
        self.pad = FakeVader5()
        self.pad.history = deque()
        self.pad.change_profile(2)
        self.pad.global_data[-3:] = b"abc"
        self.pad.maps[2][-4:] = b"tail"
        # An unknown TLV and a profile title retained through migration.
        body = self.pad.ram(5)[4:-2] + b"\x71\x03xyz\x20\x06\x04Name\0\xff\0"
        self.pad.configs[2][5] = blocks.wrap_blob(body)
        self.current = vader5.read_config(self.pad, expected_uid=self.pad.uid)
        self.wanted = self.current.copy()
        self.wanted.set_setting("usb_report_rate_hz", 500)
        self.wanted.set_setting("sleep_time", 23)
        self.wanted.lighting = blocks.encode_lighting(
            {"base": {"mode": 5, "config": {"brightness": 30, "speed": 50}}})
        self.wanted.upgrade_mapping()
        self.wanted.mapping.set_activators("m6", [{"type": "simple", "target": "a"}])
        self.wanted.set_vibration("left", enabled=False)
        self.pad.history.clear()

    def write(self, wanted=None, *, save=False, before=None, path=None):
        return vader5.write_config(self.pad, wanted or self.wanted, expected_uid=self.current.source["uid"],
                                   expected_slot=2, expected_config=before or self.current, save=save,
                                   publish_recovery=partial(backup.publish_recovery, path or self.recovery))

    def mutations(self):
        return [(cmd, payload) for cmd, payload in self.pad.history if cmd not in READS]

    def live(self):
        return {ram: self.pad.ram(ram) for ram in blocks.RAM_BLOCKS}

    def switch(self, slot=1, **kwargs):
        return vader5.Gpa6Vader5(self.pad, self.current.source["uid"]).switch(
            slot, expected_config=self.current.freeze(),
            publish_recovery=partial(backup.publish_recovery, self.recovery), **kwargs)

    def test_only_live_local_self_bindings_suggest_a_shortcut(self):
        self.wanted.set_setting("local_mapping", True)
        for key in ("m1", "z"):
            self.wanted.mapping.set_activators(key, [{"type": "simple", "target": key}])
        with self.assertRaises(drafts.MappingRefused) as refused:
            self.write()
        self.assertNotIn("Turbo", str(refused.exception))
        self.pad.configs[2][5] = bytes(self.wanted.mapping.blob)
        for enabled in (False, True):
            self.pad.global_data[42] = int(enabled)
            with self.assertRaises(gpa6.ReloadRequired) as error:
                self.write(self.current, save=True)
            for key in ("M1", "Z"):
                self.assertEqual(f"Turbo + {key} + A" in str(error.exception), enabled)
        # A separate activation error would survive those gestures.
        self.wanted.mapping.set_activators("m2", [{"type": "simple", "target": "none"}])
        self.pad.configs[2][5] = bytes(self.wanted.mapping.blob)
        with self.assertRaises(gpa6.ReloadRequired) as error:
            self.switch()
        self.assertNotIn("Turbo", str(error.exception))
        self.assertIn("unsupported onboard output", str(error.exception))
        self.assertFalse(self.recovery.exists())
        self.assertEqual(self.mutations(), [])

    def test_switch_backs_up_outgoing_profile_and_verifies_new_active_slot(self):
        self.assertEqual(self.switch(2).blocks(), self.current.blocks())
        self.assertFalse(self.recovery.exists())
        self.assertEqual([], self.mutations())
        selected = self.switch()
        self.assertEqual(selected.blocks(), self.live())
        self.assertEqual(selected.cfg_id, 1)
        self.assertEqual(selected.global_data[2:], self.current.global_data[2:])
        self.assertEqual(backup.load_config(self.recovery).blocks(), self.current.blocks())
        self.assertEqual(self.mutations(), [(0xa2, bytes([1]))])

    def test_switch_round_trip_with_factory_and_stored_zero_crc(self):
        factory = self.pad.stored_configs[2][5]
        # A normal trigger curve and double-press window yield CRC16 zero.
        edited = xmul.MappingConfig(migration.upgrade_to_110(factory))
        edited.set_response_curve("trigger", "left", points=[(138, 189)])
        zero = xmul.timing(edited.blob, double_ms=329)
        self.assertEqual(zero[2:4], b"\0\0")
        for case, blob in (("factory", factory), ("zero", zero)):
            with self.subTest(case=case):
                self.prepare_pad()
                self.pad.configs[2][5] = blob
                self.current = vader5.read_config(self.pad, expected_uid=self.pad.uid)
                self.recovery = self.recovery.with_name(case + ".json")
                selected = self.switch()
                self.assertEqual(gpa6.Protocol(self.pad).config_state()[3], 0)
                self.assertEqual(backup.load_config(self.recovery).blocks(), self.current.blocks())
                original = self.current
                self.current = selected
                self.recovery = self.recovery.with_name(case + "-back.json")
                self.assertTrue(self.switch(2).matches_snapshot(original))
                self.assertEqual(self.mutations(), [(0xa2, bytes([1])), (0xa2, bytes([2]))])

    def test_switch_rechecks_after_backup_and_refuses_a_stale_or_cancelled_selection(self):
        for slot in (True, -1, 4):
            with self.assertRaises(ValueError):
                self.switch(slot)
        for field, value in (("slot", 0), ("uid", "03" * 13 + "000000"), ("main_firmware", 0x7229)):
            with patch.object(self.pad, field, value), self.assertRaises((ValueError, identity.WrongDevice)):
                self.switch()
        self.assertFalse(self.recovery.exists())
        stop = Event()
        stop.set()
        with self.assertRaisesRegex(gpa6.ProtocolError, "cancelled"):
            self.switch(check_cancelled=gpa6_write.cancellation(None, stop))
        with self.assertRaises(FileExistsError):
            self.switch()
        self.recovery = self.recovery.with_name("second.json")
        publish = packages.publish_bytes
        def change(path, content):
            publish(path, content)
            self.pad.configs[2][4] = self.wanted.lighting
        with patch.object(packages, "publish_bytes", change), self.assertRaisesRegex(gpa6.ProtocolError, "changed"):
            self.switch()
        self.assertEqual([], self.mutations())

    def test_selection_change_while_preparing_a_write_prevents_transmission(self):
        stop = Event()
        publish = packages.publish_bytes
        def change(path, content):
            publish(path, content)
            stop.set()
        with patch.object(packages, "publish_bytes", change), self.assertRaisesRegex(gpa6.ProtocolError, "cancelled"):
            vader5.write_config(self.pad, self.wanted, expected_uid=self.pad.uid,
                                expected_config=self.current, expected_slot=2, publish_recovery=partial(backup.publish_recovery, self.recovery),
                                save=True, cancelled=stop)
        self.assertEqual(self.mutations(), [])
        self.assertEqual(backup.load_config(self.recovery).blocks(), self.live())

    def test_lost_switch_ack_is_never_replayed_or_reversed(self):
        self.pad.faults[0xa2] = deque(["drop"])
        with self.assertRaisesRegex(gpa6.ProtocolError, "switch unconfirmed"):
            self.switch()
        self.assertEqual(self.pad.slot, 1)
        self.assertEqual(self.mutations(), [(0xa2, bytes([1]))])
        self.assertEqual(backup.load_config(self.recovery).blocks(), self.current.blocks())

    def test_switch_detects_a_late_local_remap_before_dispatch_in_ack_or_while_queued(self):
        self.pad.auto_advance = False
        send = self.pad.send
        original, remap = self.current.blocks()[5], self.wanted.blocks()[5]
        for stage in ("before", "ack", "queued"):
            with self.subTest(stage=stage):
                self.pad.change_profile(2)
                self.pad.configs[2][5] = original
                self.pad.history.clear()
                self.recovery = self.recovery.with_name(stage + ".json")
                states = 0

                def shortcut(report, **kwargs):
                    nonlocal states
                    command = report[3]
                    if command == 0xa1 and self.recovery.exists():
                        states += 1
                    if stage == "before" and states == 2 and command == 7:
                        self.pad.configs[2][5] = remap
                    if command == 0xa2 and stage == "ack":
                        self.pad.configs[2][5] = remap
                    replies = send(report, **kwargs)
                    if command == 0xa2:
                        # Isolate the ACK check from the post-switch A1 check.
                        self.pad.configs[2][5] = remap if stage == "queued" else original
                        self.pad.run_tasks()
                    return replies

                with patch.object(self.pad, "send", shortcut), self.assertRaisesRegex(
                        gpa6.ReloadRequired, "mapping .*changed"):
                    self.switch()
                self.assertEqual(self.mutations(), [] if stage == "before" else [(0xa2, b"\x01")])
                self.assertEqual(self.pad.slot, 2 if stage == "before" else 1)
                self.assertEqual(backup.load_config(self.recovery).blocks(), self.current.blocks())

    def test_gpa6_slot_readback_waits_only_for_previous_slot_or_missed_read(self):
        for pad in (self.pad, FakeApex6()):
            protocol = gpa6.Protocol(pad)
            with patch.object(protocol, "slot", side_effect=[2, gpa6.ReplyTimeout("late"), 1]) as read:
                protocol.select_slot(1, previous=2)
                self.assertEqual(read.call_count, 3)
            with patch.object(protocol, "slot", return_value=3) as read, self.assertRaises(gpa6.ProtocolError):
                protocol.select_slot(2, previous=1)
            read.assert_called_once_with()
            self.assertEqual([cmd for cmd, _ in pad.history if cmd == 0xa2], [0xa2, 0xa2])

    def test_roundtrip_preserves_identity_title_unknown_bytes_and_other_slots(self):
        original = self.current.blocks()
        others = [(dict(self.pad.configs[i]), bytes(self.pad.maps[i])) for i in (0, 1, 3)]
        packed = backup.pack_config(self.current)
        self.assertEqual(backup.pack_config(backup.unpack_config(packed)), packed)
        self.assertEqual([], self.mutations())
        with self.assertRaises(ValueError):
            apex6.unpack_config(packed)
        result = self.write()
        self.assertNotIn(0xa7, [command for command, _ in self.mutations()])
        self.assertEqual(self.live(), result.blocks())
        self.assertIn(b"xyz\x20\x06\x04Name", result.mapping.blob)
        self.assertEqual(result.global_data[-3:], b"abc")
        self.assertEqual(result.motors.blob[12:], original[6][12:])
        self.assertEqual(self.recovery.stat().st_mode & 0o077, 0)
        restored = self.write(backup.load_config(self.recovery), before=result,
                              path=self.recovery.with_name("undo.json"), save=True)
        self.assertEqual(restored.blocks(), original)
        self.assertEqual(self.live(), original)
        self.assertEqual(others, [(dict(self.pad.configs[i]), bytes(self.pad.maps[i])) for i in (0, 1, 3)])
        self.assertEqual(self.mutations()[-1], (0xa7, b"\x01\x02"))
        self.assertNotIn(0xa2, [cmd for cmd, _ in self.mutations()])

    def test_stored_nonzero_stick_release_roundtrips_without_a_redundant_centre(self):
        moved = dict(type="simulate_joystick_left", axis_x=127, axis_y=0)
        press = dict(target=moved, event=1, delay=0)
        release = dict(target=dict(moved, axis_x=0), event=0, delay=20)
        self.wanted.mapping.set_macro(1, [press, release])
        body = bytearray(self.wanted.mapping.blob[4:])
        offset = body.index(bytes.fromhex("01 2a 00 00 00 14 00"))
        for x in (127, -40):
            with self.subTest(x=x):
                body[offset + 2] = x & 255
                blob = blocks.wrap_blob(body)
                self.pad.configs[2][5] = blob
                config = vader5.read_config(self.pad, expected_uid=self.pad.uid)
                copy = backup.unpack_config(backup.pack_config(config))
                self.assertEqual(copy.blocks()[5], blob)
                steps = copy.mapping.macro(1)["steps"]
                self.assertEqual(steps, [press, dict(release, target=dict(moved, axis_x=x))])
                copy.mapping.set_macro(1, steps, rules=rules.VADER_7228)
                self.assertEqual(bytes(copy.mapping.blob), blob)
                with self.assertRaisesRegex(ValueError, "Release centres"):
                    changed = dict(release, target=dict(moved, axis_x=42))
                    copy.mapping.set_macro(1, [press, changed], rules=rules.VADER_7228)
                self.pad.configs[2][5] = self.current.blocks()[5]
                restored = self.write(copy, path=self.recovery.with_name(f"stick-{x}.json"))
                self.assertEqual(restored.blocks()[5], blob)
        # Pairing is enforced on authored timelines, including edits to a stored one.
        body[offset] = 0
        self.pad.configs[2][5] = blocks.wrap_blob(body)
        saved = vader5.read_config(self.pad, expected_uid=self.pad.uid)
        steps = saved.mapping.macro(1)["steps"]
        steps[0]["delay"] = 1
        with self.assertRaisesRegex(ValueError, "missing a release"):
            saved.mapping.set_macro(1, steps, rules=rules.VADER_7228)
        self.assertEqual(saved.blocks()[5], self.pad.ram(5))

    def test_schema_metadata_integrity_and_block_validation(self):
        packed = backup.pack_config(self.current)
        for bad in (packed[:50], b" " * 65537, b'{"a":1,"a":2}', b'[]', bytes(2500),
                    json.dumps(vader5.snapshot(self.pad, expected_uid=self.pad.uid)),
                    apex6.pack_config(apex_profiles.read_config(FakeApex6()))):
            with self.assertRaises(ValueError):
                backup.unpack_config(bad)
        doc = json.loads(packed)
        doc["source"]["uid"] = "02" * 13 + "000000"
        with self.assertRaisesRegex(ValueError, "checksum"):
            backup.unpack_config(json.dumps(doc))
        for section, key, value in (
            ("source", "slot", True), ("source", "slot", 1), ("source", "mock", 1),
            ("source", "uid", "0" * 32), ("source", "uid", "1" * 32),
            ("source", "device_type", 144), ("source", "device_type", 150),
            ("source", "format_versions", [22, 19, 10]), ("source", "features_raw", 0xf7),
            ("source", "firmware", [0x7229] + [0] * 6), ("source", "unknown", 1),
            ("blocks", "unexpected", "00"), ("blocks", "global", "00"),
            ("blocks", "mapping", self.pad.ram(5)[4:].hex()), ("blocks", "motors", "02"),
            ("blocks", "lighting", self.pad.ram(4)[:-1].hex() + "ff")):
            with self.subTest(section=section, key=key), self.assertRaises(ValueError):
                doc = json.loads(packed)
                doc.pop("sha256")
                doc[section][key] = value
                doc["sha256"] = packages.digest(doc)
                backup.unpack_config(json.dumps(doc))

    def test_preflight_guards_the_entire_change(self):
        for change in (
            lambda c: c.source.update(uid="02" * 13 + "000000"),
            lambda c: c.source.update(mock=False),
            lambda c: c.source["firmware"].__setitem__(1, 7),
            lambda c: c.global_data.__setitem__(9, ord("X")),
            lambda c: c.global_data.__setitem__(41, 2),
            lambda c: c.motors.blob.__setitem__(42, 0xff),
            lambda c: c.motors.blob.__setitem__(15, 0x55),
            lambda c: c.motors.blob.__setitem__(20, 1),
            lambda c: c.motors.set_trigger("right", 1, bytes(10)),
            lambda c: c.mapping.set_activators("m1", []),
            lambda c: c.mapping.set_activators("z", [{"type": "simple", "target": "none"}]),
            lambda c: c.mapping.set_stick_zones("left", [{"start": 5, "stop": 80, "dir": "up", "target": "m2"}]),
        ):
            candidate = self.wanted.copy()
            change(candidate)
            with self.assertRaises(ValueError):
                self.write(candidate, save=True)
        self.assertEqual([], self.mutations())
        self.assertFalse(self.recovery.exists())

    def test_legacy_xmul_must_be_restorable_and_edits_must_upgrade(self):
        before = self.current.copy()
        before.mapping.set_activators("m1", [{"type": "simple", "target": "b"}])
        with self.assertRaisesRegex(ValueError, "1.10"):
            self.write(before)
        self.current.mapping.set_motion("left stick")
        self.pad.configs[2][5] = bytes(self.current.mapping.blob)
        with self.assertRaisesRegex(ValueError, "restored exactly"):
            vader5.read_config(self.pad, expected_uid=self.pad.uid)
        self.assertEqual([], self.mutations())

    def test_legacy_110_extensions_refused_before_global_or_lighting_writes(self):
        for kind, value in ((33, xmul._DEFAULT_TILT), (34, xmul._DEFAULT_MOUSE),
                            (35, bytes((0, 1, 1)))):
            for version in (8, 9, 10):
                with self.subTest(version=version, kind=kind):
                    body = bytearray(self.current.blocks()[5][4:-2])
                    body[4] = version
                    body += bytes((kind, len(value))) + value + b"\xff\0"
                    blob = blocks.wrap_blob(body)
                    candidate = drafts.Config({**self.wanted.blocks(), 5: blob}, self.current.source)
                    decoded = candidate.describe_mapping()
                    if version == 10:
                        self.assertNotIn("activation_warnings", decoded)
                        restored = backup.unpack_config(backup.pack_config(candidate))
                        plan_profile(RestoreScope.VADER_FULL, self.current.freeze(), restored.freeze())
                        continue
                    self.assertIn("extensions", decoded["activation_warnings"][0])
                    with self.assertRaisesRegex(drafts.MappingRefused, "extensions"):
                        backup.pack_config(candidate)
                    with self.assertRaisesRegex(drafts.MappingRefused, "extensions"):
                        self.write(candidate, save=True)
        self.assertEqual(self.mutations(), [])
        self.assertFalse(self.recovery.exists())

    def test_noop_save_recovery_and_failing_publication(self):
        self.write(self.current)
        self.assertFalse(self.recovery.exists())
        with patch.object(packages, "read", return_value=backup.pack_config(self.wanted)):
            with self.assertRaisesRegex(ValueError, "did not verify"):
                self.write()
        with self.assertRaises(FileExistsError):
            self.write()
        self.assertEqual([], self.mutations())
        self.write(self.current, path=self.recovery.with_name("save.json"), save=True)
        self.assertEqual([(0xa7, b"\x01\x02")], self.mutations())

    def test_stale_data_and_replacement_before_first_mutation(self):
        for field, value in (("slot", 3), ("uid", "03" * 13 + "000000"), ("main_firmware", 0x7229),
                             ("features", 0xf7), ("versions", (25, 110, 10)), ("device_type", 145)):
            with self.subTest(field=field), patch.object(self.pad, field, value), \
                    self.assertRaises((ValueError, identity.WrongDevice)):
                self.write(save=True)
        with patch.dict(self.pad.configs[2], {4: self.wanted.lighting}), self.assertRaisesRegex(ValueError, "changed"):
            self.write()
        self.assertFalse(self.recovery.exists())
        publish = packages.publish_bytes
        def replace(path, content):
            publish(path, content)
            self.pad.uid = "02" * 13 + "000000"
        with patch.object(packages, "publish_bytes", replace), self.assertRaises(identity.WrongDevice):
            self.write()
        self.assertEqual([], self.mutations())

    def test_lost_acks_reverse_only_completed_steps(self):
        for command, sequence in ((0xa0, ["drop"]), (0x53, ["drop"]), (0xa4, [None, None, None, "drop"])):
            with self.subTest(command=command):
                self.pad.faults[command] = deque(sequence)
                with self.assertRaises(gpa6.ReplyTimeout):
                    self.write(path=self.recovery.with_name(f"{command}.json"), save=True)
                self.assertEqual(self.live(), self.current.blocks())
                self.assertNotIn(0xa7, [cmd for cmd, _ in self.mutations()])

    def test_lost_save_does_not_retry_or_undo_verified_ram(self):
        self.pad.faults[0xa7] = deque(["drop"])
        with self.assertRaisesRegex(ValueError, "Save unconfirmed"):
            self.write(save=True)
        self.assertEqual(self.live(), self.wanted.blocks())
        self.assertEqual(backup.load_config(self.recovery).blocks(), self.current.blocks())
        self.assertEqual([cmd for cmd, _ in self.mutations()].count(0xa7), 1)
        self.assertEqual(self.mutations()[-1][0], 0xa7)

    def test_adjacent_writes_share_one_full_readback_and_recheck_before_dispatch(self):
        wanted = self.current.copy()
        wanted.set_setting("sleep_time", 17)
        wanted.set_setting("usb_report_rate_hz", 500)
        self.assertEqual(self.write(wanted).blocks(), wanted.blocks())
        history = list(self.pad.history)
        first, second = [i for i, (cmd, _) in enumerate(history) if cmd == 0xa0]
        queries = [data for cmd, data in history[first + 1:second] if cmd == 0xa3]
        # Each block's first data chunk occurs once. The second A0 still
        # checks every fingerprint at dispatch, with the local remap last.
        self.assertCountEqual([data[1] for data in queries if data[0] == 0 and data[2] == 0],
                              blocks.RAM_BLOCKS)
        self.assertEqual([data[:2] for data in queries[-4:]], [bytes([1, i]) for i in (4, 6, 1, 5)])

    def test_global_edit_after_ram1_read_stops_apply_and_rollback(self):
        wanted = self.current.copy()
        wanted.set_setting("sleep_time", 17)
        send = self.pad.send
        for rollback in (False, True):
            with self.subTest(rollback=rollback):
                self.pad.global_data[5] = 15
                self.pad.history.clear()
                path = self.recovery.with_name(f"sleep-{rollback}.json")
                if rollback:
                    self.pad.faults[0xa0] = deque(["drop"])

                def change(report, **kwargs):
                    if (path.exists() and report[3] == 0xa3 and report[5:7] == b"\x01\x06"
                            and bool(self.mutations()) == rollback):
                        self.pad.global_data[5] = 28
                    return send(report, **kwargs)

                with patch.object(self.pad, "send", change), self.assertRaises(gpa6.ReloadRequired):
                    self.write(wanted, path=path, save=True)
                self.assertEqual(self.mutations(), [(0xa0, bytes([32, 17]))] if rollback else [])
                self.assertEqual(self.pad.global_data[5], 28)
                self.assertEqual(backup.load_config(path).blocks(), self.current.blocks())

    def test_abort_only_if_our_a4_begin_may_have_reached_the_pad(self):
        wanted = self.current.copy()
        wanted.lighting = self.wanted.lighting
        send = self.pad.send

        def change(report, **kwargs):
            if self.recovery.exists() and report[3] == 0xa3 and report[5:7] == b"\x01\x06":
                self.pad.global_data[5] = 28
            return send(report, **kwargs)

        with patch.object(self.pad, "send", change), self.assertRaises(gpa6.ReloadRequired):
            self.write(wanted)
        self.assertEqual(self.mutations(), [])
        self.pad.global_data[5] = 15
        self.pad.faults[0xa4] = deque(["drop"])
        with self.assertRaises(gpa6.ReplyTimeout):
            self.write(wanted, path=self.recovery.with_name("lost-begin.json"))
        self.assertEqual([(cmd, data[0]) for cmd, data in self.mutations()], [(0xa4, 0), (0xa4, 3)])
        self.assertIsNone(self.pad.transfer)

    def test_late_changes_before_trigger_write_save_or_switch(self):
        for action in ("trigger", "save", "switch"):
            for ram in ((6,) if action == "trigger" else blocks.RAM_BLOCKS):
                with self.subTest(action=action, ram=ram):
                    self.prepare_pad()
                    self.recovery = self.recovery.with_name(f"{action}-{ram}.json")
                    send = self.pad.send
                    other = self.wanted.blocks()[ram]
                    armed = changed = False

                    def change(report, **kwargs):
                        nonlocal armed, changed
                        if self.recovery.exists() and report[3] == 0xa3 and report[5:7] == b"\x01\x06":
                            armed = True
                        # The last identity read follows the full RAM scan.
                        if armed and not changed and report[3] == 1:
                            changed = True
                            if ram == 1:
                                self.pad.global_data[2:] = other[2:]
                            elif ram == 6:
                                self.pad.maps[2][:] = other
                            else:
                                self.pad.configs[2][ram] = other
                        return send(report, **kwargs)

                    with patch.object(self.pad, "send", change), self.assertRaises(gpa6.ReloadRequired):
                        if action == "switch":
                            self.switch()
                        elif action == "trigger":
                            # The external writer just made our exact edit.
                            wanted = self.current.copy()
                            wanted.set_vibration("left", enabled=False)
                            self.write(wanted)
                        else:
                            self.write(self.current, save=True)
                    self.assertTrue(changed)
                    self.assertEqual(self.mutations(), [])
                    self.assertEqual(self.pad.ram(ram), other)
                    self.assertEqual(backup.load_config(self.recovery).blocks(), self.current.blocks())

    def test_replacement_during_final_ram_checks_blocks_effects_and_rollback(self):
        for action in ("global", "trigger", "save", "switch", "begin", "commit", "rollback"):
            for field, value in (("uid", "aa" * 13 + "000000"), ("main_firmware", 0x7229),
                                 ("features", 0x20)):
                with self.subTest(action=action, field=field):
                    self.prepare_pad()
                    self.recovery = self.recovery.with_name(f"{action}-{field}.json")
                    send = self.pad.send
                    if action == "rollback":
                        self.pad.faults[0xa0] = deque(["drop"])
                    before_swap = None

                    def replace_during_check(report, **kwargs):
                        nonlocal before_swap
                        result = send(report, **kwargs)
                        # Only the last fingerprint pass reads RAM 6 immediately
                        # after RAM 4. A replacement can expose identical data.
                        history = self.pad.history
                        if (before_swap is None and len(history) > 1
                                and history[-2] == (0xa3, b"\x01\x04")
                                and history[-1] == (0xa3, b"\x01\x06")
                                and bool(self.mutations()) == (action in ("commit", "rollback"))):
                            before_swap = self.mutations()
                            setattr(self.pad, field, value)
                        return result

                    with patch.object(self.pad, "send", replace_during_check), self.assertRaises(
                            (gpa6.ProtocolError, identity.WrongDevice)):
                        if action == "switch":
                            self.switch()
                        elif action == "save":
                            self.write(self.current, save=True)
                        elif action == "trigger":
                            wanted = self.current.copy()
                            wanted.set_vibration("left", enabled=False)
                            self.write(wanted)
                        elif action in ("begin", "commit"):
                            wanted = self.current.copy()
                            wanted.lighting = self.wanted.lighting
                            self.write(wanted)
                        else:
                            self.write()
                    self.assertIsNotNone(before_swap)
                    self.assertEqual(self.mutations(), before_swap)

    def test_replacement_during_staging_blocks_later_chunks_and_abort(self):
        for when in ("chunk", "abort"):
            with self.subTest(when=when):
                self.prepare_pad()
                self.recovery = self.recovery.with_name(f"{when}.json")
                send = self.pad.send
                if when == "abort":
                    self.pad.faults[0xa4] = deque(["drop"])
                before_swap = None

                def replace_during_transfer(report, **kwargs):
                    nonlocal before_swap
                    result = send(report, **kwargs)
                    if before_swap is None and (
                            (when == "chunk" and report[3] == 0xa4 and report[5] == 1)
                            or (when == "abort" and report[3] == 7 and self.mutations())):
                        before_swap = self.mutations()
                        self.pad.uid = "aa" * 13 + "000000"
                    return result

                wanted = self.current.copy()
                wanted.lighting = self.wanted.lighting
                with patch.object(self.pad, "send", replace_during_transfer), self.assertRaises(
                        (gpa6.ProtocolError, identity.WrongDevice)):
                    self.write(wanted)
                self.assertIsNotNone(before_swap)
                self.assertEqual(self.mutations(), before_swap)

    def test_writes_avoid_consecutive_identical_control_queries(self):
        # GPA6 handles wait 100 ms before repeating an identical request.
        for action in ("apply", "save", "switch"):
            with self.subTest(action=action):
                self.prepare_pad()
                self.recovery = self.recovery.with_name(action + ".json")
                if action == "switch":
                    self.switch()
                elif action == "save":
                    self.write(self.current, save=True)
                else:
                    self.write()
                    commits = [data for cmd, data in self.mutations() if cmd == 0xa4 and data[0] == 2]
                    self.assertEqual(len(commits), 2)
                history = list(self.pad.history)
                self.assertEqual([a for a, b in zip(history, history[1:]) if a == b], [])
                for index, (command, payload) in enumerate(history):
                    if command not in READS:
                        # Chunks and abort only touch staging. Actual changes
                        # and A4 Begin must also reject late slot/remap drift.
                        commands = [1, 4] if command == 0xa4 and payload[0] in (1, 3) else [1, 0xa1, 4]
                        self.assertEqual(history[index - len(commands):index], [(cmd, b"") for cmd in commands])

    def test_third_party_edit_during_staging_is_never_overwritten(self):
        send = self.pad.send
        other = blocks.encode_lighting({"base": {"mode": 4, "config": {"brightness": 70, "speed": 5}}})
        def change(report, **kwargs):
            result = send(report, **kwargs)
            if report[3] == 0xa4 and report[5] == 1:
                self.pad.configs[2][4] = other
            return result
        with patch.object(self.pad, "send", change), self.assertRaisesRegex(gpa6.ProtocolError, "rollback incomplete"):
            self.write(save=True)
        self.assertEqual(self.pad.ram(4), other)
        self.assertIsNone(self.pad.transfer)
        self.assertFalse(any(cmd == 0xa7 or (cmd == 0xa4 and data[0] == 2) for cmd, data in self.mutations()))

    def test_local_shortcut_after_mapping_read_stops_commit_rollback_or_save(self):
        wanted = self.current.copy()
        wanted.mapping = self.wanted.mapping
        external = wanted.copy()
        external.mapping.set_activators("m2", [{"type": "simple", "target": "a"}])
        remap = bytes(external.mapping.blob)
        send = self.pad.send
        for stage in ("staging", "applied", "rollback", "save-only"):
            with self.subTest(stage=stage):
                self.pad.configs[2][5] = self.current.blocks()[5]
                self.pad.history.clear()
                phase = "before"
                commits = 0

                def shortcut(report, **kwargs):
                    nonlocal phase, commits
                    if report[3] == 0xa4:
                        if report[5] == 0:
                            phase = "rollback" if commits else "staging"
                        elif report[5] == 2:
                            phase = "applied"
                            commits += 1
                            if stage == "rollback" and commits == 1:
                                self.pad.faults[0xa4] = deque(["drop"])
                    # The whole-profile check has already read RAM 5.
                    if (phase == stage or (stage == "save-only" and path.exists())) and (
                            report[3] == 0xa3 and report[5:7] == b"\x01\x06"):
                        self.pad.configs[2][5] = remap
                        phase = "changed"
                    return send(report, **kwargs)

                path = self.recovery.with_name(stage + ".json")
                with patch.object(self.pad, "send", shortcut), self.assertRaises(gpa6.ReloadRequired):
                    self.write(self.current if stage == "save-only" else wanted, path=path, save=True)
                self.assertEqual(self.pad.ram(5), remap)
                self.assertEqual(commits, int(stage in ("applied", "rollback")))
                self.assertIsNone(self.pad.transfer)
                self.assertNotIn(0xa7, [command for command, _ in self.mutations()])

    def test_matching_local_remap_is_not_rolled_back_before_our_commit(self):
        self.current.upgrade_mapping()
        wanted = self.current.copy()
        wanted.mapping.set_activators("m1", [{"type": "simple", "target": "a"}])
        send = self.pad.send
        expected_ops = {"before": [], "chunk": [0, 3], "guard": [0, 3], "lost-ack": [0, 2, 3, 0, 2]}
        for stage, operations in expected_ops.items():
            with self.subTest(stage=stage):
                self.pad.configs[2][5] = self.current.blocks()[5]
                self.pad.history.clear()
                path = self.recovery.with_name(stage + ".json")
                staging = False

                def shortcut(report, **kwargs):
                    nonlocal staging
                    command, op = report[3], report[5]
                    if command == 0xa4 and op == 0:
                        staging = True
                    checking_motors = command == 0xa3 and report[5:7] == b"\x01\x06"
                    if ((stage == "before" and checking_motors and path.exists()) or
                            (stage == "chunk" and staging and command == 0xa4 and op == 1) or
                            (stage == "guard" and staging and checking_motors)):
                        self.pad.configs[2][5] = wanted.blocks()[5]
                        staging = False
                    return send(report, **kwargs)

                lost = stage == "lost-ack"
                if lost:
                    chunks = (len(wanted.mapping.blob) + 15) // 16
                    self.pad.faults[0xa4] = deque([None] * (1 + chunks) + ["drop"])
                with patch.object(self.pad, "send", shortcut), self.assertRaises(
                        gpa6.ReplyTimeout if lost else gpa6.ReloadRequired):
                    self.write(wanted, path=path, save=True)
                self.assertEqual(self.live(), (self.current if lost else wanted).blocks())
                self.assertIsNone(self.pad.transfer)
                self.assertEqual([data[0] for cmd, data in self.mutations() if cmd == 0xa4 and data[0] != 1],
                                 operations)
                self.assertNotIn(0xa7, [cmd for cmd, _ in self.mutations()])

    def test_identity_change_after_write_prevents_further_mutations_including_rollback(self):
        send = self.pad.send
        def replace(report, **kwargs):
            result = send(report, **kwargs)
            if report[3] == 0xa0:
                self.pad.main_firmware = 0x7229
            return result
        with patch.object(self.pad, "send", replace), self.assertRaisesRegex(gpa6.ProtocolError, "rollback incomplete"):
            self.write(save=True)
        self.assertEqual(len(self.mutations()), 1)
        self.assertEqual(backup.load_config(self.recovery).blocks(), self.current.blocks())


if __name__ == "__main__":
    unittest.main()
