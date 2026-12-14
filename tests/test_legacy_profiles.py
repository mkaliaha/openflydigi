#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Effect boundaries on a legacy fake, including a lost reply after dispatch."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from flydigi import factory_config, identity
from flydigi.codecs import legacy
from flydigi.application import legacy_profiles as profiles
from flydigi.application.legacy_import import Backup, MacroChoice
from flydigi.domain import controls
from flydigi.domain.devices import OperationCancelled
from flydigi.drivers.legacy_sessions import LegacyProfiles
from flydigi.mock.pad import FakePad


class ImportTests(unittest.TestCase):
    def setUp(self):
        pad = FakePad(device_type=130)
        self.steps = [{"delay": 0, "key": "a", "event": controls.MACRO_PRESS},
                      {"delay": 80, "key": "a", "event": controls.MACRO_RELEASE}]
        target = legacy.MappingConfig(pad.blobs[0], 0, legacy.MacroStore(pad.macro_blobs[0]))
        target.set_macro("m1", self.steps)
        target.macro_store.blob[-4:] = b"live"
        target.macro_store.version = 0x0100
        target.data_version = 7
        self.target = legacy.pack_config(target)
        source = target.copy()
        source.title = "Backup"
        source.data_version = 44
        source.macro_store = source.macro_store.empty_copy()
        source.set_macro("m2", self.steps)
        source.macro_store.version = 0xffff
        source.macro_store.blob[-4:] = b"file"
        self.source = legacy.pack_config(source)

    def test_raw_separate_store_requires_an_explicit_choice(self):
        source = bytearray(self.source[:840])
        target = bytearray(self.target)
        review = Backup(source).review(target, 5)
        source[:] = target[:] = b"replaced"
        self.assertEqual((review.bank, review.source, review.destination),
                         (5, self.source[:840], self.target))
        self.assertTrue(review.needs_choice)
        for choice in (None, "keep", "clear"):
            with self.assertRaises(ValueError):
                review.resolve(choice)
        kept = legacy.unpack_config(review.resolve(MacroChoice.KEEP))
        cleared = legacy.unpack_config(review.resolve(MacroChoice.CLEAR))
        self.assertEqual(kept.title, "Backup")
        self.assertEqual(kept.data_version, 7)
        self.assertEqual(kept.macro_page, self.target[840:])
        self.assertEqual(cleared.blob, kept.blob)
        self.assertEqual(cleared.macro_page, kept.macro_store.empty_copy().blob)
        self.assertFalse(cleared.macros())

    def test_packed_transfers_preserve_target_metadata_and_all_record_bytes(self):
        for size in (2460, 2500):
            with self.subTest(size=size):
                review = Backup(self.source[:size]).review(self.target, 0)
                self.assertFalse(review.needs_choice)
                with self.assertRaises(ValueError):
                    review.resolve(MacroChoice.CLEAR)
                data = review.resolve()
                self.assertEqual(len(data), 2500)
                end = min(size, 2496)
                self.assertEqual(data[840:842], self.target[840:842])
                self.assertEqual(data[842:end], self.source[842:end])
                self.assertEqual(data[end:-4], b"\xff" * (2496 - end))
                self.assertEqual(data[-4:], b"live")
                self.assertEqual(legacy.unpack_config(data).data_version, 7)
        self.assertEqual(len(Backup(self.source[:2460]).review(self.target[:2460], 0).resolve()), 2460)
        with self.assertRaisesRegex(ValueError, "larger macro store"):
            Backup(self.source).review(self.target[:2460], 0)

    def test_sdk_conversion_obeys_firmware_playback_bounds(self):
        source = legacy.unpack_config(self.source[:2460])
        source.set_macro("m2", self.steps * 33)
        backup = Backup(legacy.pack_config(source))
        with self.assertRaisesRegex(ValueError, "64 steps"):
            backup.review(self.target, 0)

    def test_unsupported_malformed_and_cross_format_transfers_fail_closed(self):
        inline = bytes(FakePad().blobs[0])
        self.assertEqual(Backup(inline).review(inline, 0).resolve(), inline)
        for data in (bytes(840), self.source[:-1], self.source[:841], self.source[:839],
                     inline + self.source[840:], self.source[:842] + b"xx" + self.source[844:]):
            with self.subTest(size=len(data)), self.assertRaises(ValueError):
                Backup(data)
        for data, target in ((inline, self.target), (self.source, inline),
                             (self.source[:840], self.target[:840])):
            with self.assertRaises(ValueError):
                Backup(data).review(target, 0)


class SwitchTests(unittest.TestCase):
    def setUp(self):
        self.pad = FakePad(slots=8)
        self.port = LegacyProfiles(self.pad, self.pad.uid)
        config = legacy.MappingConfig(self.pad.blobs[1], 1)
        for key in ("a", "m1"):
            config.set_mapping(key, "keyboard")
        self.before = bytes(config.blob)
        self.pad.blobs[1][:] = self.before
        config.normalise_for_switch()
        self.normalized = bytes(config.blob)
        self.trace = []
        self.after = lambda cmd, replies: replies
        send = self.pad.send

        def observe(packet, **kwargs):
            cmd = packet[3]
            self.trace.append(cmd)
            return self.after(cmd, send(packet, **kwargs))

        self.pad.send = observe
        delay = patch("flydigi.effects.time.sleep")
        delay.start()
        self.addCleanup(delay.stop)

    def tearDown(self):
        self.assertNotIn(166, self.trace, "cleanup must never commit to the source")
        self.assertLessEqual(self.trace.count(171), 1)
        self.assertFalse(self.pad.saved)

    def copy(self, select=True, reviewed=None):
        return profiles.copy_to_switch(self.port, 1, select_source=select, reviewed=reviewed)

    def test_selects_for_cli_and_restores_exact_running_bytes(self):
        result = self.copy()
        self.assertEqual(self.pad.active, 1)
        self.assertEqual(self.pad.switch_saved[5], (self.normalized, result.version))
        self.assertEqual(self.pad.blobs[1], self.before)
        self.assertEqual(result.destination, profiles.Destination.ACKNOWLEDGED)
        self.assertTrue(result.source_verified)
        self.assertEqual(len(result.stripped), 2)
        self.assertEqual([cmd for cmd in self.trace if cmd in (81, 82)], [81, 81])

    def test_replay_confirms_the_same_pad_and_exact_bank_after_the_settling_delay(self):
        for field, value in (("uid", "ff" * 13), ("active", 5)):
            with self.subTest(field=field):
                self.pad.uid = self.port.uid
                self.trace.clear()
                with patch("flydigi.effects.time.sleep", side_effect=lambda _: setattr(self.pad, field, value)):
                    result = self.copy()
                self.assertEqual(result.destination, profiles.Destination.ACKNOWLEDGED)
                self.assertFalse(result.source_verified)
                self.assertTrue(result.issues)
                self.assertFalse(set(self.trace) & {81, 82})

    def test_replacement_after_one_trigger_never_gets_the_other_side(self):
        def replace(cmd, reply):
            if cmd == 81:
                self.pad.uid = "ff" * 13
            return reply

        self.after = replace
        result = self.copy()
        self.assertEqual(result.destination, profiles.Destination.ACKNOWLEDGED)
        self.assertFalse(result.source_verified)
        self.assertEqual(self.trace.count(81), 1)

    def test_partial_trigger_reply_loss_leaves_source_bytes_verified(self):
        self.after = lambda cmd, replies: [] if cmd == 81 and self.trace.count(81) == 1 else replies
        result = self.copy()
        self.assertEqual(result.destination, profiles.Destination.ACKNOWLEDGED)
        self.assertTrue(result.source_verified)
        self.assertEqual(self.pad.blobs[1], self.before)
        self.assertEqual(self.trace.count(81), 2)
        self.assertIn("left", " ".join(result.issues))

    def test_gui_requires_the_reviewed_active_source(self):
        with self.assertRaises(profiles.ProfileWriteRefused):
            self.copy(False, self.before)
        self.assertNotIn(163, self.trace)
        self.assertEqual(self.pad.active, 0)
        self.pad.active = 1
        self.pad.blobs[1][-1] ^= 1
        with self.assertRaises(profiles.ProfileWriteRefused):
            self.copy(False, self.before)
        self.assertNotIn(164, self.trace)
        self.assertNotIn(171, self.trace)

    def test_ack_loss_during_normalization_recovers_only_our_edits(self):
        for command in (164, 165):
            with self.subTest(command=command):
                self.trace.clear()
                self.after = lambda cmd, reply: [] if cmd == command and self.trace.count(cmd) == 1 else reply
                result = self.copy()
                self.assertEqual(result.destination, profiles.Destination.UNSENT)
                self.assertTrue(result.source_verified)
                self.assertEqual(self.pad.blobs[1], self.before)
                self.assertNotIn(171, self.trace)

    def test_missing_copy_reply_never_reissues_171_and_still_restores(self):
        self.after = lambda cmd, reply: [] if cmd == 171 else reply
        result = self.copy()
        self.assertEqual(self.trace.count(171), 1)
        self.assertEqual(result.destination, profiles.Destination.UNCONFIRMED)
        self.assertTrue(result.source_verified)
        self.assertEqual(self.pad.blobs[1], self.before)
        self.assertEqual(self.pad.switch_saved[5][0], self.normalized)

    def test_interruption_after_dispatch_still_restores(self):
        def interrupt(cmd, reply):
            if cmd == 171:
                raise KeyboardInterrupt
            return reply
        self.after = interrupt
        with self.assertRaises(KeyboardInterrupt):
            self.copy()
        self.assertEqual(self.pad.blobs[1], self.before)
        self.assertIn(5, self.pad.switch_saved)

    def test_no_cleanup_on_replacement_or_other_bank_or_external_edit(self):
        for change in ("uid", "bank", "bytes"):
            def replace(cmd, reply):
                if cmd == 171:
                    if change == "uid":
                        self.pad.uid = "ff" * 13
                    elif change == "bank":
                        self.pad.active = 5
                    else:
                        self.pad.blobs[1][-1] ^= 1
                return reply
            with self.subTest(change=change):
                self.pad.uid = self.port.uid
                self.pad.blobs[1][:] = self.before
                self.trace.clear()
                self.after = replace
                result = self.copy()
                self.assertEqual(result.destination, profiles.Destination.ACKNOWLEDGED)
                self.assertFalse(result.source_verified)
                after = self.trace[self.trace.index(171) + 1:]
                self.assertFalse(set(after) & {164, 165, 81}, after)
                if change != "bytes":
                    self.assertNotIn(163, after, "even an inspection might switch back")

    def test_cleanup_stops_between_packets_on_replacement_bank_change_or_external_edit(self):
        changed = [i for i, pair in enumerate(zip(self.before, self.normalized)) if pair[0] != pair[1]]
        self.assertNotEqual(changed[0] // legacy.PKG_SIZE, changed[-1] // legacy.PKG_SIZE)
        for change in ("uid", "bank", "bytes"):
            def interrupt(cmd, reply):
                if cmd == 165 and 171 in self.trace and self.trace[self.trace.index(171):].count(165) == 1:
                    if change == "uid":
                        self.pad.uid = "ff" * 13
                    elif change == "bank":
                        self.pad.active = 5
                    else:
                        # An onboard edit in the packet cleanup would touch next.
                        self.pad.blobs[1][changed[-1]] = 11
                return reply

            with self.subTest(change=change):
                self.pad.uid = self.port.uid
                self.pad.blobs[1][:] = self.before
                self.trace.clear()
                self.after = interrupt
                result = self.copy()
                self.assertEqual(self.trace.count(171), 1)
                self.assertNotIn(166, self.trace)
                self.assertEqual(result.destination, profiles.Destination.ACKNOWLEDGED)
                self.assertFalse(result.source_verified)
                cleanup = self.trace[self.trace.index(171) + 1:]
                self.assertEqual(cleanup.count(164), 1)
                self.assertEqual(cleanup.count(165), 1)
                self.assertFalse(set(cleanup) & {81, 82})
                if change == "bytes":
                    self.assertEqual(self.pad.blobs[1][changed[-1]], 11)
                else:
                    self.assertNotIn(163, cleanup[cleanup.index(165) + 1:])

    def test_cleanup_lost_ack_verifies_each_packet_without_repeating_it(self):
        self.after = lambda cmd, replies: [] if cmd == 165 and 171 in self.trace else replies
        result = self.copy()
        self.assertEqual(self.trace.count(171), 1)
        self.assertEqual(self.trace[self.trace.index(171):].count(165), 2)
        self.assertEqual(self.pad.blobs[1], self.before)
        self.assertTrue(result.source_verified)
        self.assertTrue(result.issues)

    def test_cleanup_lost_packet_does_not_repeat_the_destination(self):
        def fail_restore(cmd, reply):
            if cmd == 164 and 171 in self.trace:
                return []
            return reply
        self.after = fail_restore
        result = self.copy()
        self.assertEqual(result.destination, profiles.Destination.ACKNOWLEDGED)
        self.assertFalse(result.source_verified)
        self.assertEqual(self.pad.blobs[1], self.normalized)


class ProfileTests(unittest.TestCase):
    def setUp(self):
        delay = patch("flydigi.effects.time.sleep")
        delay.start()
        self.addCleanup(delay.stop)
        self.pad = FakePad(slots=8)
        self.port = LegacyProfiles(self.pad, self.pad.uid)

    def test_legacy_draft_keeps_later_edits_and_rejects_an_aliased_confirmation(self):
        editor = profiles.LegacyDraft()
        editor.session.select(self.pad.uid)
        editor.session.browse(0)
        before = profiles.read_editor(self.port, select=4).baseline
        packed = before.packed
        self.assertEqual(editor.received_slot(4, packed), 0)
        self.assertIsNone(editor.received_slot(4, object()))
        editor.open(packed, 4)
        editor.current.title = "Submitted"
        candidate = editor.snapshot()
        editor.current.title = "Later"
        result = profiles.save_editor(self.port, before, profile=candidate)
        with self.assertRaises(profiles.ProfileWriteRefused):
            editor.confirm(0, result)
        self.assertEqual(editor.session.baseline, packed)
        saved, title = editor.confirm(4, result)
        self.assertEqual(editor.session.draft, editor.snapshot())
        self.assertEqual(title, "Submitted")
        self.assertEqual(editor.current.title, "Later")
        self.assertEqual(editor.current.data_version, result.data_version)
        self.assertEqual(editor.session.baseline, saved)
        self.assertTrue(editor.profile_dirty)
        editor.confirm(4, profiles.save_editor(self.port, result.committed, profile=editor.snapshot()))
        self.assertFalse(editor.profile_dirty)
        self.assertEqual(editor.session.draft, editor.session.baseline)

    def test_retirement_blocks_takeover_and_rechecks_before_each_binding_side(self):
        for operation, expected in (("takeover", [1, 4]), ("binding", [1, 4, 82, 1, 4])):
            with self.subTest(operation=operation), patch.object(self.pad, "send", wraps=self.pad.send) as send:
                def check():
                    if len(send.call_args_list) == len(expected):
                        raise OperationCancelled("retired")

                port = LegacyProfiles(self.pad, self.pad.uid, check_cancelled=check)
                with self.assertRaises(OperationCancelled):
                    if operation == "takeover":
                        port.change_takeover(True)
                    else:
                        port.apply_binding({"vibParams": "16,16,16,16"})
                self.assertEqual([call.args[0][3] for call in send.call_args_list], expected)

    def test_takeover_checks_firmware_and_reads_back_under_one_claim(self):
        for firmware, supported in (("7.0.2.9", False), ("7.0.3.0", True)):
            pad = FakePad(firmware=firmware)
            port = LegacyProfiles(pad, pad.uid)
            with self.subTest(firmware=firmware), patch.object(pad, "send", wraps=pad.send) as send:
                if supported:
                    port.change_takeover(True)
                else:
                    with self.assertRaisesRegex(identity.WrongDevice, "third-party control"):
                        port.change_takeover(True)
                self.assertEqual([call.args[0][3] for call in send.call_args_list],
                                 [1, 4, 17, 16] if supported else [1, 4])
                self.assertEqual(pad.claims, 1)

    def test_passive_status_selecting_inspection_and_browsing_are_different(self):
        self.pad.active = 6
        with patch.object(self.pad, "send", wraps=self.pad.send) as send:
            status = profiles.read_status(self.port)
            self.assertEqual((status.active, status.raw), (2, 6))
            self.assertEqual([call.args[0][3] for call in send.call_args_list], [1, 4, 161])
            rows = profiles.browse_restoring(self.port, 4)
            self.assertEqual([row.cfg_id for row in rows], list(range(4)))
            self.assertEqual(self.pad.active, 6)
            self.assertEqual([call.args[0][3] for call in send.call_args_list[-2:]], [4, 161])
            self.assertEqual(len(self.pad.live_effects), 2)
        profiles.select_and_read(self.port, 3)
        self.assertEqual(self.pad.active, 3)

    def test_browse_restores_even_if_a_selecting_read_fails(self):
        original = self.pad._read

        def fail_first(payload):
            replies = original(payload)
            return [] if payload[0] == 0 else replies

        self.pad.active = 6
        with patch.object(self.pad, "_read", side_effect=fail_first):
            rows = profiles.browse_restoring(self.port, 2)
        self.assertIsInstance(rows[0], profiles.Unreadable)
        self.assertEqual(rows[1].cfg_id, 1)
        self.assertEqual(self.pad.active, 6)

    def test_reload_keeps_both_editors_on_the_exact_active_bank(self):
        self.pad.active = 6
        self.pad.led_slots[6][6] = 11
        editor = profiles.read_editor(self.port)
        self.assertEqual((editor.slot, editor.profile.raw, editor.lighting.slot), (2, 6, 6))
        self.assertEqual(editor.lighting.data, self.pad.led_slots[6])
        self.assertEqual(self.pad.active, 6)

    def test_desktop_reset_and_lighting_refuse_an_alias_before_selection(self):
        self.pad.active = 6
        with patch.object(self.pad, "send", wraps=self.pad.send) as send:
            with self.assertRaisesRegex(legacy.ProtocolError, "Active profile changed"):
                profiles.reset_profile(self.port, 2, factory_config, require_active=True)
            with self.assertRaisesRegex(profiles.ProfileWriteRefused, "Reload"):
                profiles.read_lighting(self.port, 2, expected_raw=2)
            self.assertLessEqual({call.args[0][3] for call in send.call_args_list}, {1, 4, 161})
        self.assertEqual(self.pad.active, 6)
        self.assertFalse(self.pad.saved)

    def test_inactive_apply_refuses_to_select_and_empty_diff_can_save(self):
        previous = bytes(self.pad.blobs[1])
        request = profiles.ProfileEdit(1, 1, previous, previous, True)
        with self.assertRaises(profiles.ProfileWriteRefused):
            profiles.apply_profile(self.port, request)
        self.assertEqual(self.pad.reads_answered, 0)
        self.assertFalse(self.pad.saved)
        self.pad.active = 1
        result = profiles.apply_profile(self.port, request)
        self.assertEqual((result.saved, result.packets), (True, 0))
        self.assertEqual(self.pad.saved[1], result.verified)
        self.assertNotEqual(result.verified, previous)
        self.assertEqual(self.pad.packets_received, 0)

    def test_replacement_during_apply_never_gets_a_save_or_live_effects(self):
        before = bytes(self.pad.blobs[0])
        changed = legacy.MappingConfig(before, 0)
        changed.title = "Work"
        change = profiles.ProfileEdit(0, 0, before, legacy.pack_config(changed), True)
        send = self.pad.send

        def replace(packet, **kwargs):
            result = send(packet, **kwargs)
            if packet[3] == 165:
                self.pad.uid = "ff" * 13
            return result

        with patch.object(self.pad, "send", side_effect=replace), self.assertRaises(profiles.ProfileWriteRefused):
            profiles.apply_profile(self.port, change)
        self.assertFalse(self.pad.saved or self.pad.live_effects)

    def test_apply_and_rejected_drafts_guard_the_replay_delay(self):
        for stale in (False, True):
            with self.subTest(stale=stale):
                self.pad.active = 0
                before = bytes(self.pad.blobs[0])
                edit = profiles.ProfileEdit(0, 0, before, before, False)
                if stale:
                    self.pad.blobs[0][-1] ^= 1
                with patch("flydigi.effects.time.sleep", side_effect=lambda _: setattr(self.pad, "active", 4)):
                    with self.assertRaises(profiles.ProfileWriteRefused):
                        profiles.apply_profile(self.port, edit)
                self.assertFalse(self.pad.saved or self.pad.live_effects)

    def test_reset_requires_injected_model_data_and_rechecks_before_save(self):
        send = self.pad.send

        def replace(packet, **kwargs):
            reply = send(packet, **kwargs)
            if packet[3] == 165:
                self.pad.uid = "ff" * 13
            return reply

        with patch.object(self.pad, "send", side_effect=replace), self.assertRaises(legacy.ProtocolError):
            profiles.reset_profile(self.port, 1, factory_config)
        self.assertFalse(self.pad.saved)
        self.assertEqual(self.pad.reset_slots, [])

    def test_reset_models_are_not_interchangeable(self):
        result = profiles.reset_profile(self.port, 1, factory_config)
        self.assertEqual(self.pad.reset_slots, [])
        self.assertEqual(result.profile, self.pad.saved[1])
        self.assertEqual(self.pad.active, 1)
        reset = profiles.reset_all_profiles(self.port)
        self.assertEqual(self.pad.reset_slots, [0])
        self.assertEqual(reset.profile, self.pad.saved[1])
        self.assertEqual(len(self.pad.saved), 8)

    def test_lighting_rejects_another_bank_and_keeps_the_live_switch_tag(self):
        pad = FakePad(device_type=130, slots=8)
        port = LegacyProfiles(pad, pad.uid)
        pad.active = 6
        config = legacy.MappingConfig(pad.blobs[6], 6)
        config.data_version = 0x1357
        pad.blobs[6][:] = config.blob
        before = profiles.read_lighting(port, 2)
        changed = bytearray(before.data)
        changed[6] = 11
        pad.active = 2
        with self.assertRaises(profiles.ProfileWriteRefused):
            profiles.apply_lighting(port, before, bytes(changed), save=True)
        self.assertFalse(pad.saved)
        self.assertEqual(pad.active, 2)
        pad.active = 6
        result = profiles.apply_lighting(port, before, bytes(changed), save=True)
        self.assertTrue(result.saved)
        self.assertEqual(result.observed.slot, 6)
        self.assertEqual(result.observed.data, changed)
        self.assertEqual(pad.saved_version, 0x1357)
        self.assertEqual(pad.led_slots[2][6], 20)


if __name__ == "__main__":
    unittest.main()
